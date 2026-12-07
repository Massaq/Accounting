from __future__ import annotations
import base64
import hashlib
import hmac
import json
import time
from typing import Any, Dict, Optional
from werkzeug.security import generate_password_hash, check_password_hash


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


class AuthManager:
    """Хешування паролів (PBKDF2-SHA256 із сіллю), токени JWT HS256 та RBAC."""

    def __init__(self, secret_key: str, token_ttl_seconds: int = 86400) -> None:
        self._secret = secret_key.encode("utf-8")
        self._ttl = token_ttl_seconds

    def hash_password(self, raw_password: str) -> str:
        if len(raw_password) < 6:
            raise ValueError("Пароль має містити щонайменше 6 символів.")
        return generate_password_hash(raw_password, method="pbkdf2:sha256", salt_length=16)

    def verify_password(self, password_hash: str, raw_password: str) -> bool:
        return check_password_hash(password_hash, raw_password)

    def issue_token(self, user_id: int, username: str, role: str, family_id: Optional[int]) -> str:
        header = {"alg": "HS256", "typ": "JWT"}
        now = int(time.time())
        payload = {
            "sub": user_id,
            "username": username,
            "role": role,
            "family_id": family_id,
            "iat": now,
            "exp": now + self._ttl,
        }
        h_enc = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
        p_enc = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        signing_input = f"{h_enc}.{p_enc}".encode("ascii")
        sig = hmac.new(self._secret, signing_input, hashlib.sha256).digest()
        return f"{h_enc}.{p_enc}.{_b64url_encode(sig)}"

    def verify_token(self, token: str) -> Dict[str, Any]:
        parts = token.split(".")
        if len(parts) != 3:
            raise PermissionError("Некоректний формат токена JWT.")
        h_enc, p_enc, s_enc = parts
        expected_sig = hmac.new(
            self._secret, f"{h_enc}.{p_enc}".encode("ascii"), hashlib.sha256
        ).digest()
        if not hmac.compare_digest(_b64url_encode(expected_sig), s_enc):
            raise PermissionError("Недійсний підпис токена JWT.")
        payload = json.loads(_b64url_decode(p_enc).decode("utf-8"))
        if int(time.time()) > int(payload.get("exp", 0)):
            raise PermissionError("Термін дії токена JWT вичерпано.")
        return payload

    def require_role(self, payload: Dict[str, Any], allowed_roles: tuple[str, ...]) -> None:
        if payload.get("role") not in allowed_roles:
            raise PermissionError("Недостатньо прав доступу для виконання операції.")

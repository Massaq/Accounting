from __future__ import annotations
import os
import re
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional

from sqlalchemy import select

from shared.db.connection import DatabaseManager
from shared.db.orm_models import ReceiptScanORM
from shared.domain.models import ReceiptScan


class ReceiptParserWorker:
    """OCR-розпізнавання чеків (JPG/PNG через Tesseract, PDF через pypdf) та розбір позицій."""

    CATEGORY_RULES: Dict[str, List[str]] = {
        "Продукти": ["сільпо", "атб", "фора", "novus", "молоко", "хліб", "курка", "рис", "сир"],
        "Транспорт": ["wog", "okko", "укрнафта", "uber", "bolt", "метро", "пальне", "азс"],
        "Комунальні послуги": ["ясна", "yasno", "водоканал", "київтеплоенерго", "газ", "електроенерг"],
        "Здоров'я": ["аптека", "подорожник", "вітаміни", "мед"],
    }

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def extract_text_from_file(self, file_path: str) -> str:
        """Витягує текст із JPG/PNG (Tesseract OCR), PDF (pypdf) або TXT."""
        if not os.path.exists(file_path):
            raise FileNotFoundError(f"Файл чека не знайдено: {file_path}")
        lower = file_path.lower()
        if lower.endswith(".txt"):
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                return f.read()
        if lower.endswith(".pdf"):
            from pypdf import PdfReader

            reader = PdfReader(file_path)
            text = "\n".join((page.extract_text() or "") for page in reader.pages).strip()
            if text:
                return text
            raise RuntimeError("PDF-чек не містить текстового шару — завантажте зображення JPG/PNG для Tesseract OCR.")
        try:
            from PIL import Image
            import pytesseract

            img = Image.open(file_path)
            return pytesseract.image_to_string(img, lang="ukr+eng")
        except Exception as exc:
            raise RuntimeError(
                f"Не вдалося виконати Tesseract OCR для '{os.path.basename(file_path)}': {exc}"
            ) from exc

    def parse_receipt_text(self, raw_text: str) -> Dict[str, Any]:
        lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
        merchant = lines[0] if lines else "Невідомий продавець"

        date_match = re.search(r"(\d{2}\.\d{2}\.\d{4}|\d{4}-\d{2}-\d{2})", raw_text)
        receipt_date = date_match.group(1) if date_match else ""

        total_match = re.search(
            r"(?:СУМА|РАЗОМ|ДО\s+СПЛАТИ|TOTAL)[:\s]*(\d+(?:[.,]\d{1,2})?)",
            raw_text,
            re.IGNORECASE,
        )
        total_sum = (
            Decimal(total_match.group(1).replace(",", ".")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if total_match
            else Decimal("0.00")
        )

        items: List[Dict[str, str]] = []
        for ln in lines[1:]:
            m = re.match(r"^(.+?)\s+(\d+(?:[.,]\d{2}))\s*(?:грн|UAH)?$", ln, re.IGNORECASE)
            if m and not re.search(r"(СУМА|РАЗОМ|ДО\s+СПЛАТИ|ПДВ|TOTAL)", m.group(1), re.IGNORECASE):
                items.append({"name": m.group(1).strip(), "price": m.group(2).replace(",", ".")})

        if total_sum == Decimal("0.00") and items:
            total_sum = sum((Decimal(it["price"]) for it in items), Decimal("0.00")).quantize(Decimal("0.01"))

        lower_text = raw_text.lower()
        suggested_category = "Інші витрати"
        for cat_name, keywords in self.CATEGORY_RULES.items():
            if any(kw in lower_text for kw in keywords):
                suggested_category = cat_name
                break

        return {
            "merchant": merchant,
            "date": receipt_date,
            "total_sum": str(total_sum),
            "items": items,
            "suggested_category": suggested_category,
        }

    def save_scan(
        self, file_path: str, raw_text: str, transaction_id: Optional[int] = None
    ) -> ReceiptScan:
        parsed = self.parse_receipt_text(raw_text)
        total = Decimal(parsed["total_sum"])
        with self.db.session() as session:
            obj = ReceiptScanORM(
                transaction_id=transaction_id,
                file_path=file_path,
                merchant=parsed["merchant"],
                total_sum=total,
                raw_text=raw_text,
                parsed_data=parsed,
            )
            session.add(obj)
            session.flush()
            return ReceiptScan(obj.id, transaction_id, file_path, obj.merchant, total, raw_text, parsed)

    def get_scan(self, scan_id: int) -> Optional[ReceiptScan]:
        with self.db.session() as session:
            r = session.get(ReceiptScanORM, scan_id)
            if not r:
                return None
            return ReceiptScan(
                r.id, r.transaction_id, r.file_path, r.merchant,
                Decimal(str(r.total_sum)).quantize(Decimal("0.01")),
                r.raw_text, dict(r.parsed_data or {}),
            )

    def link_scan_to_transaction(self, scan_id: int, transaction_id: int) -> None:
        with self.db.session() as session:
            r = session.get(ReceiptScanORM, scan_id)
            if r:
                r.transaction_id = transaction_id

    def list_scans(self, limit: int = 10) -> List[ReceiptScan]:
        with self.db.session() as session:
            rows = session.scalars(select(ReceiptScanORM).order_by(ReceiptScanORM.id.desc()).limit(limit)).all()
            return [
                ReceiptScan(
                    r.id, r.transaction_id, r.file_path, r.merchant,
                    Decimal(str(r.total_sum)).quantize(Decimal("0.01")),
                    r.raw_text, dict(r.parsed_data or {}),
                )
                for r in rows
            ]

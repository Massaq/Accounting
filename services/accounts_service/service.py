from __future__ import annotations
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, List, Optional

from sqlalchemy import select

from shared.db.connection import DatabaseManager
from shared.db.orm_models import AccountORM, ExchangeRateORM, FamilyORM, InterestAccrualORM, UserORM
from shared.domain.models import Account, InterestAccrual, User
from shared.domain.states import resolve_account_state
from shared.security.auth import AuthManager


class AccountsService:
    """Сервіс сімей, користувачів, рахунків, вкладів, кредитів, валют і звірки відсотків (SQLAlchemy 2.x)."""

    DEFAULT_RATES_TO_UAH: Dict[str, Decimal] = {
        "UAH": Decimal("1.00"),
        "USD": Decimal("41.50"),
        "EUR": Decimal("44.20"),
    }

    def __init__(self, db: DatabaseManager, auth: AuthManager) -> None:
        self.db = db
        self.auth = auth

    def get_exchange_rates(self) -> Dict[str, Decimal]:
        rates = dict(self.DEFAULT_RATES_TO_UAH)
        with self.db.session() as session:
            for r in session.scalars(select(ExchangeRateORM)).all():
                rates[r.currency.upper()] = Decimal(str(r.rate_to_uah)).quantize(Decimal("0.01"))
        return rates

    def set_exchange_rate(self, currency: str, rate_to_uah: Decimal) -> None:
        if rate_to_uah <= 0:
            raise ValueError("Курс валюти повинен бути додатним.")
        code = currency.upper()
        val = rate_to_uah.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        with self.db.session() as session:
            row = session.get(ExchangeRateORM, code)
            if row is None:
                session.add(ExchangeRateORM(currency=code, rate_to_uah=val, updated_at=datetime.now()))
            else:
                row.rate_to_uah = val
                row.updated_at = datetime.now()

    def convert_to_uah(self, amount: Decimal, currency: str) -> Decimal:
        rates = self.get_exchange_rates()
        rate = rates.get(currency.upper(), Decimal("1.00"))
        return (amount * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    def create_family(self, name: str) -> int:
        with self.db.session() as session:
            fam = FamilyORM(name=name.strip(), created_at=datetime.now())
            session.add(fam)
            session.flush()
            return int(fam.id)

    def register_user(
        self, full_name: str, username: str, password: str,
        role: str = "family_member", family_id: Optional[int] = None,
    ) -> User:
        pw_hash = self.auth.hash_password(password)
        with self.db.session() as session:
            existing = session.scalar(select(UserORM).where(UserORM.username == username.strip()))
            if existing is not None:
                raise ValueError(f"Користувач із логіном '{username.strip()}' уже існує.")
            obj = UserORM(
                family_id=family_id,
                full_name=full_name.strip(),
                username=username.strip(),
                password_hash=pw_hash,
                role=role,
                created_at=datetime.now(),
            )
            session.add(obj)
            session.flush()
            return User(obj.id, obj.family_id, obj.full_name, obj.username, obj.role)

    def get_user(self, user_id: int) -> Optional[User]:
        with self.db.session() as session:
            obj = session.get(UserORM, user_id)
            if not obj:
                return None
            return User(obj.id, obj.family_id, obj.full_name, obj.username, obj.role)

    def list_users(self, family_id: Optional[int] = None) -> List[User]:
        with self.db.session() as session:
            stmt = select(UserORM).order_by(UserORM.id)
            if family_id is not None:
                stmt = stmt.where(UserORM.family_id == family_id)
            return [User(u.id, u.family_id, u.full_name, u.username, u.role) for u in session.scalars(stmt).all()]

    def verify_credentials(self, username: str, password: str) -> User:
        with self.db.session() as session:
            obj = session.scalar(select(UserORM).where(UserORM.username == username.strip()))
            if not obj or not self.auth.verify_password(obj.password_hash, password):
                raise PermissionError("Невірний логін або пароль.")
            return User(obj.id, obj.family_id, obj.full_name, obj.username, obj.role)

    def authenticate(self, username: str, password: str) -> str:
        user = self.verify_credentials(username, password)
        return self.auth.issue_token(user.id, user.username, user.role, user.family_id)

    def add_family_member(self, admin_role: str, user_id: int, family_id: int) -> None:
        if admin_role != "family_admin":
            raise PermissionError("Керувати складом сім'ї може лише адміністратор (family_admin).")
        with self.db.session() as session:
            obj = session.get(UserORM, user_id)
            if not obj:
                raise ValueError(f"Користувача #{user_id} не знайдено.")
            obj.family_id = family_id

    @staticmethod
    def _to_domain(obj: AccountORM) -> Account:
        return Account(
            id=obj.id,
            user_id=obj.user_id,
            name=obj.name,
            account_type=obj.account_type,
            currency=obj.currency,
            balance=Decimal(str(obj.balance)).quantize(Decimal("0.01")),
            state=obj.state,
            interest_rate=Decimal(str(obj.interest_rate)).quantize(Decimal("0.01")),
            term_months=obj.term_months,
            capitalization=bool(obj.capitalization),
        )

    def create_account(
        self, user_id: int, name: str, account_type: str,
        currency: str = "UAH", initial_balance: Decimal = Decimal("0.00"),
        interest_rate: Decimal = Decimal("0.00"), term_months: int = 0,
        capitalization: bool = False,
    ) -> Account:
        bal = initial_balance.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        rate = interest_rate.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        with self.db.session() as session:
            obj = AccountORM(
                user_id=user_id,
                name=name.strip(),
                account_type=account_type,
                balance=bal,
                currency=currency.upper(),
                state="active",
                interest_rate=rate,
                term_months=term_months,
                capitalization=bool(capitalization),
            )
            session.add(obj)
            session.flush()
            return self._to_domain(obj)

    def rename_account(self, account_id: int, new_name: str) -> Account:
        if not new_name.strip():
            raise ValueError("Назва рахунку не може бути порожньою.")
        with self.db.session() as session:
            obj = session.get(AccountORM, account_id)
            if not obj:
                raise ValueError(f"Рахунок #{account_id} не знайдено.")
            obj.name = new_name.strip()
            session.flush()
            return self._to_domain(obj)

    def get_account(self, account_id: int) -> Account:
        with self.db.session() as session:
            obj = session.get(AccountORM, account_id)
            if not obj:
                raise ValueError(f"Рахунок #{account_id} не знайдено.")
            return self._to_domain(obj)

    def list_accounts(self, user_id: Optional[int] = None) -> List[Account]:
        with self.db.session() as session:
            stmt = select(AccountORM).order_by(AccountORM.id)
            if user_id is not None:
                stmt = stmt.where(AccountORM.user_id == user_id)
            return [self._to_domain(a) for a in session.scalars(stmt).all()]

    def change_account_state(self, account_id: int, action: str) -> Account:
        with self.db.session() as session:
            obj = session.get(AccountORM, account_id)
            if not obj:
                raise ValueError(f"Рахунок #{account_id} не знайдено.")
            acc = self._to_domain(obj)
            st = resolve_account_state(acc.state)
            if action == "freeze":
                st.freeze(acc)
            elif action == "unfreeze":
                st.unfreeze(acc)
            elif action == "close":
                st.close(acc)
            else:
                raise ValueError(f"Невідома дія стану: {action}")
            obj.state = acc.state
            session.flush()
            return acc

    def calculate_deposit_simple_interest(self, account_id: int, days: int = 30) -> Decimal:
        acc = self.get_account(account_id)
        rate_frac = acc.interest_rate / Decimal("100")
        val = abs(acc.balance) * rate_frac * (Decimal(days) / Decimal("365"))
        return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    def forecast_deposit_maturity(self, account_id: int, periods_per_year: int = 12) -> Decimal:
        acc = self.get_account(account_id)
        years = Decimal(acc.term_months) / Decimal("12")
        r = acc.interest_rate / Decimal("100")
        if acc.capitalization and years > 0:
            factor = (Decimal("1") + r / Decimal(periods_per_year)) ** int(periods_per_year * years)
            total = acc.balance * factor
        else:
            total = acc.balance * (Decimal("1") + r * years)
        return total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    def calculate_loan_annuity_payment(self, principal: Decimal, annual_rate_pct: Decimal, months: int) -> Decimal:
        i = (annual_rate_pct / Decimal("100")) / Decimal("12")
        pow_val = (Decimal("1") + i) ** months
        payment = principal * i * (pow_val / (pow_val - Decimal("1")))
        return payment.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    def build_differentiated_schedule(
        self, principal: Decimal, annual_rate_pct: Decimal, months: int
    ) -> List[Dict[str, Decimal]]:
        base_part = (principal / Decimal(months)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        remaining = principal
        monthly_rate = (annual_rate_pct / Decimal("100")) / Decimal("12")
        schedule: List[Dict[str, Decimal]] = []
        for m in range(1, months + 1):
            interest = (remaining * monthly_rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            body = remaining if m == months else base_part
            total = (body + interest).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            remaining = max(Decimal("0.00"), (remaining - body).quantize(Decimal("0.01")))
            schedule.append({
                "month": Decimal(m),
                "body": body,
                "interest": interest,
                "total": total,
                "remaining": remaining,
            })
        return schedule

    def reconcile_interest(
        self, account_id: int, period_month: str, days: int,
        bank_amount: Decimal, tolerance: Decimal = Decimal("0.05"),
    ) -> InterestAccrual:
        expected = self.calculate_deposit_simple_interest(account_id, days=days)
        bank_val = bank_amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        diff = (bank_val - expected).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        is_disc = abs(diff) > tolerance
        with self.db.session() as session:
            obj = InterestAccrualORM(
                account_id=account_id,
                period_month=period_month,
                days=days,
                calculated_amount=expected,
                bank_amount=bank_val,
                discrepancy=diff,
                is_discrepant=is_disc,
            )
            session.add(obj)
            session.flush()
            return InterestAccrual(obj.id, account_id, period_month, days, expected, bank_val, diff, is_disc)

    def list_interest_accruals(self) -> List[Dict[str, object]]:
        with self.db.session() as session:
            stmt = (
                select(InterestAccrualORM, AccountORM.name, AccountORM.interest_rate, AccountORM.currency)
                .join(AccountORM, AccountORM.id == InterestAccrualORM.account_id)
                .order_by(InterestAccrualORM.id.desc())
            )
            rows = session.execute(stmt).all()
            return [
                {
                    "id": ia.id,
                    "account_id": ia.account_id,
                    "account_name": acc_name,
                    "interest_rate": Decimal(str(acc_rate)).quantize(Decimal("0.01")),
                    "currency": acc_curr,
                    "period_month": ia.period_month,
                    "days": ia.days,
                    "calculated_amount": Decimal(str(ia.calculated_amount)).quantize(Decimal("0.01")),
                    "bank_amount": Decimal(str(ia.bank_amount)).quantize(Decimal("0.01")),
                    "discrepancy": Decimal(str(ia.discrepancy)).quantize(Decimal("0.01")),
                    "is_discrepant": bool(ia.is_discrepant),
                }
                for ia, acc_name, acc_rate, acc_curr in rows
            ]

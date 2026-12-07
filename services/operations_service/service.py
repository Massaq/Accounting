from __future__ import annotations
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select, text

from shared.db.connection import DatabaseManager
from shared.db.orm_models import (
    AccountORM,
    CategoryORM,
    FundContributionORM,
    RecurringTemplateORM,
    SharedFundORM,
    TransactionORM,
    UserORM,
)
from shared.domain.calculators import (
    BankCommissionDecorator,
    BaseAmountCalculator,
    CurrencyConversionDecorator,
)
from shared.domain.models import Category, RecurringTemplate, SharedFund, Transaction
from shared.domain.states import resolve_account_state
from services.accounts_service.service import AccountsService


def _parse_dt(val: str, end_of_day: bool = False) -> datetime:
    if len(val) == 10:
        return datetime.fromisoformat(f"{val}T23:59:59" if end_of_day else f"{val}T00:00:00")
    return datetime.fromisoformat(val)


class OperationsService:
    """Сервіс операцій, переказів, CTE-дерева статей, шаблонів і спільних фондів (SQLAlchemy 2.x)."""

    def __init__(self, db: DatabaseManager, accounts_svc: AccountsService) -> None:
        self.db = db
        self.accounts = accounts_svc

    def create_category(self, name: str, category_type: str, parent_id: Optional[int] = None) -> Category:
        if not name.strip():
            raise ValueError("Назва статті не може бути порожньою.")
        with self.db.session() as session:
            obj = CategoryORM(parent_id=parent_id, name=name.strip(), category_type=category_type)
            session.add(obj)
            session.flush()
            return Category(obj.id, obj.name, obj.category_type, obj.parent_id)

    def get_category_tree(self) -> List[Dict[str, Any]]:
        """Рекурсивний SQL-запит (CTE) через SQLAlchemy text() для PostgreSQL 16 та SQLite."""
        sql = text(
            """
            WITH RECURSIVE cat_tree(id, parent_id, name, category_type, depth, full_path) AS (
                SELECT id, parent_id, name, category_type, 0, CAST(name AS TEXT)
                FROM categories WHERE parent_id IS NULL
                UNION ALL
                SELECT c.id, c.parent_id, c.name, c.category_type, ct.depth + 1,
                       ct.full_path || ' / ' || CAST(c.name AS TEXT)
                FROM categories c
                JOIN cat_tree ct ON c.parent_id = ct.id
            )
            SELECT id, parent_id, name, category_type, depth, full_path
            FROM cat_tree
            ORDER BY full_path
            """
        )
        with self.db.session() as session:
            return [dict(r) for r in session.execute(sql).mappings().all()]

    def register_transaction(
        self, account_id: int, category_id: Optional[int], tx_type: str,
        amount: Decimal, description: str = "", tx_date: Optional[datetime] = None,
        template_id: Optional[int] = None,
    ) -> Transaction:
        amt = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        ts = tx_date or datetime.now()

        with self.db.session() as session:
            acc_orm = session.get(AccountORM, account_id)
            if not acc_orm:
                raise ValueError(f"Рахунок #{account_id} не знайдено.")
            acc = AccountsService._to_domain(acc_orm)
            st = resolve_account_state(acc.state)

            if tx_type == "income":
                new_balance = st.apply_deposit(acc, amt)
            elif tx_type == "expense":
                new_balance = st.apply_withdraw(acc, amt)
            else:
                raise ValueError("Для переказів використовуйте метод transfer_between_accounts().")

            tx_orm = TransactionORM(
                account_id=account_id,
                category_id=category_id,
                template_id=template_id,
                tx_type=tx_type,
                amount=amt,
                commission=Decimal("0.00"),
                tx_date=ts,
                description=description.strip(),
            )
            acc_orm.balance = new_balance
            session.add(tx_orm)
            session.flush()
            return Transaction(
                tx_orm.id, account_id, category_id, tx_type, amt,
                Decimal("0.00"), ts, description.strip(), None, template_id,
            )

    def transfer_between_accounts(
        self, from_account_id: int, to_account_id: int, amount: Decimal,
        commission_pct: Decimal = Decimal("0.00"), fixed_fee: Decimal = Decimal("0.00"),
        exchange_rate: Optional[Decimal] = None, description: str = "Переказ між рахунками",
    ) -> Transaction:
        if from_account_id == to_account_id:
            raise ValueError("Оберіть два різні рахунки для переказу.")
        rates = self.accounts.get_exchange_rates()

        with self.db.session() as session:
            src_orm = session.get(AccountORM, from_account_id)
            dst_orm = session.get(AccountORM, to_account_id)
            if not src_orm or not dst_orm:
                raise ValueError("Рахунок-відправник або рахунок-одержувач не знайдено.")

            src = AccountsService._to_domain(src_orm)
            dst = AccountsService._to_domain(dst_orm)
            src_state = resolve_account_state(src.state)
            dst_state = resolve_account_state(dst.state)

            rate = exchange_rate
            if rate is None:
                rate = (rates.get(src.currency, Decimal("1.00")) / rates.get(dst.currency, Decimal("1.00"))).quantize(
                    Decimal("0.0001"), rounding=ROUND_HALF_UP
                )

            calc = BaseAmountCalculator(amount)
            if commission_pct > 0 or fixed_fee > 0:
                calc = BankCommissionDecorator(calc, percent_rate=commission_pct, fixed_fee=fixed_fee)
            total_debit = calc.calculate()
            commission = calc.commission_amount()

            credit_calc = BaseAmountCalculator(amount)
            if rate != Decimal("1.00"):
                credit_calc = CurrencyConversionDecorator(credit_calc, rate)
            total_credit = credit_calc.calculate()

            src_orm.balance = src_state.apply_withdraw(src, total_debit)
            dst_orm.balance = dst_state.apply_deposit(dst, total_credit)
            ts = datetime.now()

            tx_orm = TransactionORM(
                account_id=from_account_id,
                transfer_account_id=to_account_id,
                tx_type="transfer",
                amount=amount.quantize(Decimal("0.01")),
                commission=commission,
                tx_date=ts,
                description=description.strip(),
            )
            session.add(tx_orm)
            session.flush()
            return Transaction(
                tx_orm.id, from_account_id, None, "transfer",
                amount.quantize(Decimal("0.01")), commission, ts, description.strip(), to_account_id,
            )

    def update_transaction_description(self, tx_id: int, new_description: str) -> None:
        with self.db.session() as session:
            tx_orm = session.get(TransactionORM, tx_id)
            if not tx_orm:
                raise ValueError(f"Операцію #{tx_id} не знайдено.")
            tx_orm.description = new_description.strip()

    def delete_transaction(self, tx_id: int) -> None:
        with self.db.session() as session:
            tx_orm = session.get(TransactionORM, tx_id)
            if not tx_orm:
                raise ValueError(f"Операцію #{tx_id} не знайдено.")
            if tx_orm.tx_type == "transfer":
                raise ValueError("Видалення міжрахункових переказів заборонено для збереження аудиту.")
            acc_orm = session.get(AccountORM, tx_orm.account_id)
            amt = Decimal(str(tx_orm.amount))
            cur_bal = Decimal(str(acc_orm.balance))
            acc_orm.balance = ((cur_bal + amt) if tx_orm.tx_type == "expense" else (cur_bal - amt)).quantize(Decimal("0.01"))
            session.delete(tx_orm)

    def filter_transactions(
        self, account_id: Optional[int] = None, category_id: Optional[int] = None,
        date_from: Optional[str] = None, date_to: Optional[str] = None,
        min_amount: Optional[Decimal] = None, query: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        with self.db.session() as session:
            stmt = (
                select(
                    TransactionORM,
                    AccountORM.name.label("account_name"),
                    AccountORM.currency.label("currency"),
                    func.coalesce(CategoryORM.name, "Переказ").label("category_name"),
                )
                .join(AccountORM, AccountORM.id == TransactionORM.account_id)
                .outerjoin(CategoryORM, CategoryORM.id == TransactionORM.category_id)
            )
            if account_id is not None:
                stmt = stmt.where(TransactionORM.account_id == account_id)
            if category_id is not None:
                stmt = stmt.where(TransactionORM.category_id == category_id)
            if date_from:
                stmt = stmt.where(TransactionORM.tx_date >= _parse_dt(date_from, end_of_day=False))
            if date_to:
                stmt = stmt.where(TransactionORM.tx_date <= _parse_dt(date_to, end_of_day=True))
            if min_amount is not None:
                stmt = stmt.where(TransactionORM.amount >= min_amount)
            if query:
                stmt = stmt.where(func.lower(TransactionORM.description).like(f"%{query.lower()}%"))

            stmt = stmt.order_by(TransactionORM.tx_date.desc(), TransactionORM.id.desc()).limit(limit)
            rows = session.execute(stmt).all()
            return [
                {
                    "id": tx.id,
                    "account_id": tx.account_id,
                    "category_id": tx.category_id,
                    "transfer_account_id": tx.transfer_account_id,
                    "template_id": tx.template_id,
                    "tx_type": tx.tx_type,
                    "amount": str(Decimal(str(tx.amount)).quantize(Decimal("0.01"))),
                    "commission": str(Decimal(str(tx.commission)).quantize(Decimal("0.01"))),
                    "tx_date": tx.tx_date.isoformat(),
                    "description": tx.description,
                    "account_name": acc_name,
                    "currency": currency,
                    "category_name": cat_name,
                }
                for tx, acc_name, currency, cat_name in rows
            ]

    def save_recurring_template(self, tpl: RecurringTemplate) -> RecurringTemplate:
        with self.db.session() as session:
            obj = RecurringTemplateORM(
                account_id=tpl.account_id,
                category_id=tpl.category_id,
                tx_type=tpl.tx_type,
                amount=tpl.amount.quantize(Decimal("0.01")),
                currency=tpl.currency,
                description=tpl.description.strip(),
                periodicity=tpl.periodicity,
                next_date=tpl.next_date,
                end_date=tpl.end_date,
                is_active=bool(tpl.is_active),
            )
            session.add(obj)
            session.flush()
            tpl.id = obj.id
        return tpl

    def list_recurring_templates(self) -> List[Dict[str, Any]]:
        with self.db.session() as session:
            stmt = (
                select(
                    RecurringTemplateORM,
                    AccountORM.name.label("account_name"),
                    CategoryORM.name.label("category_name"),
                )
                .join(AccountORM, AccountORM.id == RecurringTemplateORM.account_id)
                .join(CategoryORM, CategoryORM.id == RecurringTemplateORM.category_id)
                .order_by(RecurringTemplateORM.id.desc())
            )
            return [
                {
                    "id": rt.id,
                    "account_id": rt.account_id,
                    "category_id": rt.category_id,
                    "tx_type": rt.tx_type,
                    "amount": str(Decimal(str(rt.amount)).quantize(Decimal("0.01"))),
                    "currency": rt.currency,
                    "description": rt.description,
                    "periodicity": rt.periodicity,
                    "next_date": rt.next_date.isoformat(),
                    "end_date": rt.end_date.isoformat() if rt.end_date else "",
                    "is_active": bool(rt.is_active),
                    "account_name": acc_name,
                    "category_name": cat_name,
                }
                for rt, acc_name, cat_name in session.execute(stmt).all()
            ]

    def clone_recurring_template(self, template_id: int, new_description: Optional[str] = None) -> RecurringTemplate:
        """Клонування існуючого шаблону через патерн Prototype."""
        with self.db.session() as session:
            r = session.get(RecurringTemplateORM, template_id)
            if not r:
                raise ValueError(f"Шаблон #{template_id} не знайдено.")
            orig = RecurringTemplate(
                id=r.id,
                account_id=r.account_id,
                category_id=r.category_id,
                tx_type=r.tx_type,
                amount=Decimal(str(r.amount)).quantize(Decimal("0.01")),
                currency=r.currency,
                description=r.description,
                periodicity=r.periodicity,
                next_date=r.next_date,
                end_date=r.end_date,
                is_active=bool(r.is_active),
            )
        cloned = orig.clone()
        cloned.description = (new_description or f"{orig.description} (копія)").strip()
        return self.save_recurring_template(cloned)

    @staticmethod
    def _advance_date(current: date, periodicity: str) -> date:
        if periodicity == "daily":
            return current + timedelta(days=1)
        if periodicity == "weekly":
            return current + timedelta(weeks=1)
        if periodicity == "monthly":
            month = current.month + 1
            year = current.year + (month - 1) // 12
            month = ((month - 1) % 12) + 1
            return date(year, month, min(current.day, 28))
        return date(current.year + 1, current.month, min(current.day, 28))

    def run_due_recurring(self, today: date) -> List[Transaction]:
        with self.db.session() as session:
            due = session.scalars(
                select(RecurringTemplateORM).where(
                    RecurringTemplateORM.is_active.is_(True),
                    RecurringTemplateORM.next_date <= today,
                )
            ).all()
            due_data = [
                (r.id, r.account_id, r.category_id, r.tx_type, Decimal(str(r.amount)), r.description, r.next_date, r.periodicity, r.end_date)
                for r in due
            ]

        created: List[Transaction] = []
        for tid, acc_id, cat_id, tx_type, amt, desc, cur_dt, period, end_dt in due_data:
            tx = self.register_transaction(
                acc_id, cat_id, tx_type, amt, desc,
                tx_date=datetime.combine(today, datetime.min.time()),
                template_id=tid,
            )
            created.append(tx)
            nxt = self._advance_date(cur_dt, period)
            still_active = (end_dt is None) or (nxt <= end_dt)
            with self.db.session() as session:
                tpl = session.get(RecurringTemplateORM, tid)
                if tpl:
                    tpl.next_date = nxt
                    tpl.is_active = still_active
        return created

    def create_shared_fund(
        self, family_id: int, name: str, target_amount: Decimal, deadline: Optional[date] = None
    ) -> SharedFund:
        target = target_amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if target <= 0:
            raise ValueError("Цільова сума фонду має бути додатною.")
        with self.db.session() as session:
            obj = SharedFundORM(
                family_id=family_id,
                name=name.strip(),
                target_amount=target,
                current_amount=Decimal("0.00"),
                deadline=deadline,
                state="accumulating",
            )
            session.add(obj)
            session.flush()
            return SharedFund(obj.id, family_id, obj.name, target, Decimal("0.00"), deadline, "accumulating")

    def list_shared_funds(self) -> List[SharedFund]:
        with self.db.session() as session:
            rows = session.scalars(select(SharedFundORM).order_by(SharedFundORM.id)).all()
            return [
                SharedFund(
                    r.id, r.family_id, r.name,
                    Decimal(str(r.target_amount)).quantize(Decimal("0.01")),
                    Decimal(str(r.current_amount)).quantize(Decimal("0.01")),
                    r.deadline, r.state,
                )
                for r in rows
            ]

    def contribute_to_fund(
        self, fund_id: int, account_id: int, user_id: int, amount: Decimal, direction: str = "deposit"
    ) -> SharedFund:
        amt = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        with self.db.session() as session:
            fund_orm = session.get(SharedFundORM, fund_id)
            acc_orm = session.get(AccountORM, account_id)
            if not fund_orm or not acc_orm:
                raise ValueError("Спільний фонд або рахунок не знайдено.")

            acc = AccountsService._to_domain(acc_orm)
            st = resolve_account_state(acc.state)
            cur_amt = Decimal(str(fund_orm.current_amount)).quantize(Decimal("0.01"))
            target_amt = Decimal(str(fund_orm.target_amount)).quantize(Decimal("0.01"))
            fund_state = fund_orm.state

            if direction == "deposit":
                if fund_state != "accumulating":
                    raise RuntimeError("Фонд не приймає внески у поточному стані.")
                acc_orm.balance = st.apply_withdraw(acc, amt)
                new_fund_amt = (cur_amt + amt).quantize(Decimal("0.01"))
                if new_fund_amt >= target_amt:
                    fund_state = "goal_reached"
            elif direction == "withdraw":
                if cur_amt < amt:
                    raise ValueError("Недостатньо коштів у фонді для зняття.")
                acc_orm.balance = st.apply_deposit(acc, amt)
                new_fund_amt = (cur_amt - amt).quantize(Decimal("0.01"))
                if new_fund_amt < target_amt and fund_state == "goal_reached":
                    fund_state = "accumulating"
            else:
                raise ValueError("Невідомий напрямок операції з фондом.")

            fund_orm.current_amount = new_fund_amt
            fund_orm.state = fund_state
            session.add(
                FundContributionORM(
                    fund_id=fund_id,
                    account_id=account_id,
                    user_id=user_id,
                    direction=direction,
                    amount=amt,
                    contribution_date=datetime.now(),
                )
            )
            session.flush()
            return SharedFund(
                fund_id, fund_orm.family_id, fund_orm.name, target_amt, new_fund_amt,
                fund_orm.deadline, fund_state,
            )

    def list_fund_contributions(self) -> List[Dict[str, Any]]:
        with self.db.session() as session:
            stmt = (
                select(
                    FundContributionORM,
                    SharedFundORM.name.label("fund_name"),
                    AccountORM.name.label("account_name"),
                    UserORM.full_name.label("user_name"),
                )
                .join(SharedFundORM, SharedFundORM.id == FundContributionORM.fund_id)
                .join(AccountORM, AccountORM.id == FundContributionORM.account_id)
                .join(UserORM, UserORM.id == FundContributionORM.user_id)
                .order_by(FundContributionORM.id.desc())
            )
            return [
                {
                    "id": fc.id,
                    "fund_id": fc.fund_id,
                    "account_id": fc.account_id,
                    "user_id": fc.user_id,
                    "direction": fc.direction,
                    "amount": str(Decimal(str(fc.amount)).quantize(Decimal("0.01"))),
                    "contribution_date": fc.contribution_date.isoformat(),
                    "fund_name": f_name,
                    "account_name": a_name,
                    "user_name": u_name,
                }
                for fc, f_name, a_name, u_name in session.execute(stmt).all()
            ]

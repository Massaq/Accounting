from __future__ import annotations
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, List

from sqlalchemy import case, extract, func, select

from shared.db.connection import DatabaseManager
from shared.db.orm_models import CategoryORM, TransactionORM


def _to_dt(val: str, end_of_day: bool = False) -> datetime:
    if len(val) == 10:
        return datetime.fromisoformat(f"{val}T23:59:59" if end_of_day else f"{val}T00:00:00")
    return datetime.fromisoformat(val)


class AnalyticsService:
    """Сервіс побудови фінансової статистики на базі SQLAlchemy 2.x (PostgreSQL і SQLite)."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def summary_by_category(self, date_from: str, date_to: str) -> List[Dict[str, Any]]:
        dt_from = _to_dt(date_from, end_of_day=False)
        dt_to = _to_dt(date_to, end_of_day=True)
        with self.db.session() as session:
            cat_col = func.coalesce(CategoryORM.name, "Без статті").label("category")
            stmt = (
                select(
                    cat_col,
                    TransactionORM.tx_type,
                    func.count(TransactionORM.id).label("tx_count"),
                    func.sum(TransactionORM.amount).label("total"),
                )
                .outerjoin(CategoryORM, CategoryORM.id == TransactionORM.category_id)
                .where(
                    TransactionORM.tx_date >= dt_from,
                    TransactionORM.tx_date <= dt_to,
                    TransactionORM.tx_type.in_(("income", "expense")),
                )
                .group_by(cat_col, TransactionORM.tx_type)
                .order_by(func.sum(TransactionORM.amount).desc())
            )
            rows = session.execute(stmt).all()
            return [
                {
                    "category": r.category,
                    "tx_type": r.tx_type,
                    "tx_count": int(r.tx_count),
                    "total": Decimal(str(r.total or 0)).quantize(Decimal("0.01")),
                }
                for r in rows
            ]

    def monthly_cashflow(self, year: str) -> List[Dict[str, Any]]:
        yr = int(year)
        with self.db.session() as session:
            m_col = extract("month", TransactionORM.tx_date).label("m")
            stmt = (
                select(
                    m_col,
                    func.sum(
                        case((TransactionORM.tx_type == "income", TransactionORM.amount), else_=Decimal("0.00"))
                    ).label("income"),
                    func.sum(
                        case((TransactionORM.tx_type == "expense", TransactionORM.amount), else_=Decimal("0.00"))
                    ).label("expense"),
                )
                .where(extract("year", TransactionORM.tx_date) == yr)
                .group_by(m_col)
                .order_by(m_col)
            )
            rows = session.execute(stmt).all()
            return [
                {
                    "month": f"{yr}-{int(r.m):02d}",
                    "income": Decimal(str(r.income or 0)).quantize(Decimal("0.01")),
                    "expense": Decimal(str(r.expense or 0)).quantize(Decimal("0.01")),
                    "net": (Decimal(str(r.income or 0)) - Decimal(str(r.expense or 0))).quantize(Decimal("0.01")),
                }
                for r in rows
            ]

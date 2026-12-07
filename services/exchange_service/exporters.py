from __future__ import annotations
import sqlite3
from abc import ABC, abstractmethod
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, List, Set, Tuple

from openpyxl import Workbook, load_workbook
from sqlalchemy import select

from shared.db.connection import DatabaseManager
from shared.db.orm_models import TransactionORM
from services.operations_service.service import OperationsService


class IDataFormatImplementor(ABC):
    """Інтерфейс реалізатора формату обміну даними (патерн Bridge)."""

    @abstractmethod
    def write_records(self, target_path: str, rows: List[Dict[str, Any]]) -> int:
        pass

    @abstractmethod
    def read_records(self, source_path: str) -> List[Dict[str, Any]]:
        pass


class ExcelFormatImplementor(IDataFormatImplementor):
    """Реалізатор експорту та імпорту у форматі Office Open XML (.xlsx)."""

    HEADERS = ["account_id", "category_id", "tx_type", "amount", "tx_date", "description"]

    def write_records(self, target_path: str, rows: List[Dict[str, Any]]) -> int:
        wb = Workbook()
        ws = wb.active
        ws.title = "Transactions"
        ws.append(self.HEADERS)
        for r in rows:
            ws.append([
                r["account_id"], r["category_id"], r["tx_type"],
                str(Decimal(str(r["amount"])).quantize(Decimal("0.01"))),
                str(r["tx_date"]), r["description"],
            ])
        wb.save(target_path)
        return len(rows)

    def read_records(self, source_path: str) -> List[Dict[str, Any]]:
        wb = load_workbook(source_path, read_only=True)
        ws = wb.active
        data = list(ws.iter_rows(values_only=True))
        if not data:
            return []
        headers = [str(h) for h in data[0]]
        result: List[Dict[str, Any]] = []
        for row in data[1:]:
            if not any(row):
                continue
            rec = dict(zip(headers, row))
            result.append({
                "account_id": int(rec["account_id"]),
                "category_id": int(rec["category_id"]) if rec.get("category_id") not in (None, "") else None,
                "tx_type": str(rec["tx_type"]),
                "amount": str(Decimal(str(rec["amount"])).quantize(Decimal("0.01"))),
                "tx_date": str(rec["tx_date"]),
                "description": str(rec.get("description") or ""),
            })
        return result


class RelationalSQLImplementor(IDataFormatImplementor):
    """Реалізатор обміну даними із зовнішньою реляційною базою даних (SQLite/SQL)."""

    def write_records(self, target_path: str, rows: List[Dict[str, Any]]) -> int:
        ext = sqlite3.connect(target_path)
        with ext:
            ext.execute(
                """CREATE TABLE IF NOT EXISTS exported_transactions (
                   account_id INTEGER, category_id INTEGER, tx_type TEXT,
                   amount TEXT, tx_date TEXT, description TEXT)"""
            )
            ext.execute("DELETE FROM exported_transactions")
            ext.executemany(
                """INSERT INTO exported_transactions
                   (account_id, category_id, tx_type, amount, tx_date, description)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                [
                    (
                        r["account_id"], r["category_id"], r["tx_type"],
                        str(Decimal(str(r["amount"])).quantize(Decimal("0.01"))),
                        str(r["tx_date"]), r["description"],
                    )
                    for r in rows
                ],
            )
        ext.close()
        return len(rows)

    def read_records(self, source_path: str) -> List[Dict[str, Any]]:
        ext = sqlite3.connect(source_path)
        ext.row_factory = sqlite3.Row
        rows = [dict(r) for r in ext.execute("SELECT * FROM exported_transactions").fetchall()]
        ext.close()
        return rows


class OperationsDataExchange:
    """Абстракція двостороннього обміну операціями з дедуплікацією (патерн Bridge)."""

    def __init__(
        self, db: DatabaseManager, ops_svc: OperationsService, implementor: IDataFormatImplementor
    ) -> None:
        self.db = db
        self.ops = ops_svc
        self.implementor = implementor

    def export_all(self, target_path: str) -> int:
        with self.db.session() as session:
            txs = session.scalars(
                select(TransactionORM)
                .where(TransactionORM.tx_type.in_(("income", "expense")))
                .order_by(TransactionORM.id)
            ).all()
            rows = [
                {
                    "account_id": t.account_id,
                    "category_id": t.category_id,
                    "tx_type": t.tx_type,
                    "amount": str(Decimal(str(t.amount)).quantize(Decimal("0.01"))),
                    "tx_date": t.tx_date.isoformat(),
                    "description": t.description,
                }
                for t in txs
            ]
        return self.implementor.write_records(target_path, rows)

    def _existing_signatures(self) -> Set[Tuple[int, str, str, str, str]]:
        with self.db.session() as session:
            txs = session.scalars(select(TransactionORM)).all()
            return {
                (
                    t.account_id,
                    t.tx_type,
                    str(Decimal(str(t.amount)).quantize(Decimal("0.01"))),
                    t.tx_date.isoformat()[:19],
                    t.description,
                )
                for t in txs
            }

    def import_with_dedup(self, source_path: str) -> Dict[str, int]:
        incoming = self.implementor.read_records(source_path)
        existing = self._existing_signatures()
        imported = 0
        skipped = 0
        for rec in incoming:
            amt_norm = str(Decimal(str(rec["amount"])).quantize(Decimal("0.01")))
            dt_norm = str(rec["tx_date"])[:19]
            sig = (int(rec["account_id"]), str(rec["tx_type"]), amt_norm, dt_norm, str(rec["description"]))
            if sig in existing:
                skipped += 1
                continue
            self.ops.register_transaction(
                account_id=int(rec["account_id"]),
                category_id=rec["category_id"],
                tx_type=str(rec["tx_type"]),
                amount=Decimal(amt_norm),
                description=str(rec["description"]),
                tx_date=datetime.fromisoformat(str(rec["tx_date"])),
            )
            existing.add(sig)
            imported += 1
        return {"imported": imported, "skipped_duplicates": skipped}

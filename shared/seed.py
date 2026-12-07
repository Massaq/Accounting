from __future__ import annotations
from datetime import date, datetime
from decimal import Decimal
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from shared.db.connection import DatabaseManager
from shared.db.orm_models import UserORM
from shared.domain.models import RecurringTemplate
from services.accounts_service.service import AccountsService
from services.operations_service.service import OperationsService
from services.receipts_worker.parser import ReceiptParserWorker


def seed_demo_data(
    db: DatabaseManager,
    acc_svc: AccountsService,
    ops_svc: OperationsService,
    ocr_svc: ReceiptParserWorker,
) -> None:
    """Процесобезпечне початкове наповнення демо-даними через SQLAlchemy 2.x."""
    lock_conn = None
    if db.is_postgres:
        lock_conn = db.engine.connect()
        lock_conn.execute(text("SELECT pg_advisory_lock(27012026)"))
        lock_conn.commit()
    try:
        with db.session() as session:
            existing = session.scalar(select(UserORM).where(UserORM.username == "m.hnitii"))
            if existing is not None:
                return

        fam = acc_svc.create_family("Сім'я Гнітіїв")
        u1 = acc_svc.register_user("Гнітій Максим", "m.hnitii", "StrongPass123", "family_admin", fam)
        u2 = acc_svc.register_user("Гнітій Олександр", "o.hnitii", "MemberPass456", "family_member", fam)

        c_inc = ops_svc.create_category("Зарплата", "income")
        c_exp = ops_svc.create_category("Витрати", "expense")
        c_food = ops_svc.create_category("Продукти", "expense", parent_id=c_exp.id)
        c_util = ops_svc.create_category("Комунальні послуги", "expense", parent_id=c_exp.id)
        c_tr = ops_svc.create_category("Транспорт", "expense", parent_id=c_exp.id)

        a_card = acc_svc.create_account(u1.id, "Картка ПриватБанк", "card", "UAH", Decimal("25000.00"))
        a_cash = acc_svc.create_account(u1.id, "Готівка", "cash", "UAH", Decimal("8500.00"))
        a_usd = acc_svc.create_account(u1.id, "Картка Monobank USD", "card", "USD", Decimal("450.00"))
        a_dep = acc_svc.create_account(
            u1.id, "Депозит «Стандарт»", "deposit", "UAH", Decimal("100000.00"),
            interest_rate=Decimal("14.50"), term_months=12, capitalization=True,
        )
        a_frozen = acc_svc.create_account(u1.id, "Резервна картка", "card", "UAH", Decimal("4000.00"))
        acc_svc.change_account_state(a_frozen.id, "freeze")

        ops_svc.register_transaction(
            a_card.id, c_inc.id, "income", Decimal("22000.00"),
            "Зарплата (листопад 2026)", datetime(2026, 11, 25, 10, 15),
        )
        ops_svc.register_transaction(
            a_card.id, c_food.id, "expense", Decimal("1450.50"),
            "Покупка продуктів (Сільпо)", datetime(2026, 11, 27, 18, 20),
        )
        ops_svc.register_transaction(
            a_card.id, c_util.id, "expense", Decimal("3250.00"),
            "Комунальні послуги (YASNO)", datetime(2026, 12, 1, 9, 0),
        )
        ops_svc.register_transaction(
            a_cash.id, c_tr.id, "expense", Decimal("980.00"),
            "Пальне та проїзд", datetime(2026, 12, 2, 14, 10),
        )
        ops_svc.transfer_between_accounts(
            a_usd.id, a_card.id, Decimal("100.00"),
            commission_pct=Decimal("1.00"), fixed_fee=Decimal("0.00"),
            exchange_rate=Decimal("41.50"), description="Конвертація USD → UAH",
        )

        ops_svc.save_recurring_template(
            RecurringTemplate(
                id=None, account_id=a_card.id, category_id=c_util.id,
                tx_type="expense", amount=Decimal("3250.00"), currency="UAH",
                description="Щомісячні комунальні послуги", periodicity="monthly",
                next_date=date(2026, 12, 15),
            )
        )

        raw_ocr = (
            "ТОВ «Сільпо-Фуд»\n"
            "Дата: 02.12.2026\n"
            "Молоко Ферма 2.5% 900мл   48.50\n"
            "Філе куряче охолоджене 1.2кг  214.00\n"
            "Рис басматі преміум 1кг   95.00\n"
            "Хліб цільнозерновий       32.00\n"
            "СУМА: 389.50"
        )
        ocr_svc.save_scan("/storage/receipts/receipt_silpo_20261202.jpg", raw_ocr)

        f1 = ops_svc.create_shared_fund(fam, "Відпустка 2027", Decimal("60000.00"), date(2027, 6, 1))
        ops_svc.contribute_to_fund(f1.id, a_card.id, u1.id, Decimal("18000.00"), "deposit")
        ops_svc.contribute_to_fund(f1.id, a_card.id, u2.id, Decimal("7000.00"), "deposit")

        f2 = ops_svc.create_shared_fund(fam, "Ремонт кухні", Decimal("15000.00"), date(2027, 3, 1))
        ops_svc.contribute_to_fund(f2.id, a_card.id, u1.id, Decimal("15000.00"), "deposit")

        acc_svc.reconcile_interest(a_dep.id, "2026-10", 31, Decimal("1231.51"))
        acc_svc.reconcile_interest(a_dep.id, "2026-11", 30, Decimal("1185.00"))
    except IntegrityError:
        return
    finally:
        if lock_conn is not None:
            try:
                lock_conn.execute(text("SELECT pg_advisory_unlock(27012026)"))
                lock_conn.commit()
            finally:
                lock_conn.close()

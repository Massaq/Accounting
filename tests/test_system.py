from __future__ import annotations
import os
import tempfile
import time
import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal

from shared.db.connection import DatabaseManager, normalize_database_url
from shared.db.orm_models import AccountORM, TransactionORM, UserORM
from shared.domain.calculators import (
    BankCommissionDecorator,
    BaseAmountCalculator,
    CurrencyConversionDecorator,
)
from shared.domain.models import RecurringTemplate
from shared.security.auth import AuthManager
from shared.seed import seed_demo_data
from services.accounts_service.service import AccountsService
from services.operations_service.service import OperationsService
from services.analytics_service.service import AnalyticsService
from services.exchange_service.exporters import (
    ExcelFormatImplementor,
    OperationsDataExchange,
    RelationalSQLImplementor,
)
from services.receipts_worker.parser import ReceiptParserWorker
from gateway.app import create_app


class TestPersonalAccountingCore(unittest.TestCase):
    def setUp(self) -> None:
        self.db = DatabaseManager(":memory:")
        self.db.init_schema()
        self.auth = AuthManager(secret_key="test-secret-kpi-2026")
        self.acc_svc = AccountsService(self.db, self.auth)
        self.ops_svc = OperationsService(self.db, self.acc_svc)
        self.ana_svc = AnalyticsService(self.db)
        self.ocr_svc = ReceiptParserWorker(self.db)

        self.fam_id = self.acc_svc.create_family("Сім'я Гнітіїв")
        self.admin = self.acc_svc.register_user("Гнітій Максим", "m.hnitii", "StrongPass123", "family_admin", self.fam_id)
        self.member = self.acc_svc.register_user("Гнітій Олександр", "o.hnitii", "MemberPass456", "family_member", None)

        self.cat_income = self.ops_svc.create_category("Зарплата", "income")
        self.cat_exp = self.ops_svc.create_category("Витрати", "expense")
        self.cat_food = self.ops_svc.create_category("Продукти", "expense", parent_id=self.cat_exp.id)
        self.cat_util = self.ops_svc.create_category("Комунальні послуги", "expense", parent_id=self.cat_exp.id)

        self.card = self.acc_svc.create_account(self.admin.id, "Картка ПриватБанк", "card", "UAH", Decimal("25000.00"))
        self.usd_card = self.acc_svc.create_account(self.admin.id, "Картка USD", "card", "USD", Decimal("500.00"))
        self.deposit = self.acc_svc.create_account(
            self.admin.id, "Депозит «Стандарт»", "deposit", "UAH", Decimal("100000.00"),
            interest_rate=Decimal("14.50"), term_months=12, capitalization=True,
        )

    def tearDown(self) -> None:
        self.db.close()

    def test_01_auth_security_and_rbac_fr01_fr02(self) -> None:
        with self.db.session() as session:
            u_orm = session.get(UserORM, self.admin.id)
            self.assertNotIn("StrongPass123", u_orm.password_hash)
            self.assertTrue(u_orm.password_hash.startswith("pbkdf2:sha256"))

        token = self.acc_svc.authenticate("m.hnitii", "StrongPass123")
        payload = self.auth.verify_token(token)
        self.assertEqual(payload["role"], "family_admin")

        with self.assertRaises(PermissionError):
            self.auth.verify_token(token[:-3] + "xyz")
        with self.assertRaises(PermissionError):
            self.acc_svc.authenticate("m.hnitii", "WrongPass")

        self.acc_svc.add_family_member("family_admin", self.member.id, self.fam_id)
        with self.assertRaises(PermissionError):
            self.acc_svc.add_family_member("family_member", self.admin.id, self.fam_id)

    def test_02_account_state_lifecycle_and_rename_fr03(self) -> None:
        renamed = self.acc_svc.rename_account(self.card.id, "ПриватБанк Основна")
        self.assertEqual(renamed.name, "ПриватБанк Основна")

        self.acc_svc.change_account_state(self.card.id, "freeze")
        with self.assertRaises(RuntimeError):
            self.ops_svc.register_transaction(self.card.id, self.cat_food.id, "expense", Decimal("100.00"))
        with self.assertRaises(RuntimeError):
            self.ops_svc.register_transaction(self.card.id, self.cat_income.id, "income", Decimal("100.00"))

        self.acc_svc.change_account_state(self.card.id, "unfreeze")
        with self.assertRaises(RuntimeError):
            self.acc_svc.change_account_state(self.card.id, "close")

        empty_acc = self.acc_svc.create_account(self.admin.id, "Тимчасовий", "cash", "UAH", Decimal("0.00"))
        self.acc_svc.change_account_state(empty_acc.id, "close")
        with self.assertRaises(RuntimeError):
            self.acc_svc.change_account_state(empty_acc.id, "unfreeze")

    def test_03_operations_cte_filter_and_acid_fr04_fr05_fr06(self) -> None:
        tx1 = self.ops_svc.register_transaction(self.card.id, self.cat_food.id, "expense", Decimal("1450.50"), "Покупка Сільпо")
        tx2 = self.ops_svc.register_transaction(self.card.id, self.cat_income.id, "income", Decimal("18000.00"), "Аванс")
        self.assertEqual(self.acc_svc.get_account(self.card.id).balance, Decimal("41549.50"))

        self.ops_svc.update_transaction_description(tx1.id, "Продукти Сільпо (оновлено)")
        self.ops_svc.delete_transaction(tx2.id)
        self.assertEqual(self.acc_svc.get_account(self.card.id).balance, Decimal("23549.50"))

        tree = self.ops_svc.get_category_tree()
        self.assertIn("Витрати / Продукти", [c["full_path"] for c in tree])

        found = self.ops_svc.filter_transactions(
            account_id=self.card.id, category_id=self.cat_food.id,
            min_amount=Decimal("1000"), query="сільпо",
        )
        self.assertEqual(len(found), 1)

        bal_before = self.acc_svc.get_account(self.card.id).balance
        with self.assertRaises(RuntimeError):
            with self.db.session() as session:
                acc_orm = session.get(AccountORM, self.card.id)
                acc_orm.balance = Decimal("0.00")
                raise RuntimeError("Штучний збій ACID-транзакції")
        self.assertEqual(self.acc_svc.get_account(self.card.id).balance, bal_before)

    def test_04_decorator_multicurrency_transfer_fr04_fr18(self) -> None:
        self.acc_svc.set_exchange_rate("USD", Decimal("41.50"))
        self.assertEqual(self.acc_svc.convert_to_uah(Decimal("100.00"), "USD"), Decimal("4150.00"))

        calc = CurrencyConversionDecorator(
            BankCommissionDecorator(BaseAmountCalculator(Decimal("100.00")), Decimal("1.50"), Decimal("1.00")),
            Decimal("41.50"),
        )
        self.assertEqual(calc.calculate(), Decimal("4253.75"))

        tx = self.ops_svc.transfer_between_accounts(
            self.usd_card.id, self.card.id, Decimal("100.00"),
            commission_pct=Decimal("1.50"), fixed_fee=Decimal("1.00"),
            exchange_rate=Decimal("41.50"), description="Конвертація USD->UAH",
        )
        self.assertEqual(tx.commission, Decimal("2.50"))
        self.assertEqual(self.acc_svc.get_account(self.usd_card.id).balance, Decimal("397.50"))
        self.assertEqual(self.acc_svc.get_account(self.card.id).balance, Decimal("29150.00"))

    def test_05_prototype_and_recurring_scheduler_fr07(self) -> None:
        base_tpl = RecurringTemplate(
            id=None, account_id=self.card.id, category_id=self.cat_util.id,
            tx_type="expense", amount=Decimal("3200.00"), currency="UAH",
            description="Комунальні послуги", periodicity="monthly",
            next_date=date(2026, 12, 1), tags=["обов'язково"],
        )
        saved_base = self.ops_svc.save_recurring_template(base_tpl)
        cloned_db = self.ops_svc.clone_recurring_template(saved_base.id, "Інтернет (клон)")
        self.assertNotEqual(saved_base.id, cloned_db.id)
        self.assertEqual(len(self.ops_svc.list_recurring_templates()), 2)

        created = self.ops_svc.run_due_recurring(today=date(2026, 12, 5))
        self.assertEqual(len(created), 2)

    def test_06_receipt_ocr_parser_fr08(self) -> None:
        raw_ocr = (
            "ТОВ Сільпо-Фуд\n"
            "Дата: 02.12.2026\n"
            "Молоко Ферма 2.5%   48.50\n"
            "Філе куряче 1.2кг  214.00\n"
            "Рис басматі 1кг     95.00\n"
            "СУМА: 357.50"
        )
        scan = self.ocr_svc.save_scan("/storage/receipts/silpo_0212.jpg", raw_ocr)
        self.assertEqual(scan.merchant, "ТОВ Сільпо-Фуд")
        self.assertEqual(scan.total_sum, Decimal("357.50"))
        self.assertEqual(scan.parsed_data["suggested_category"], "Продукти")
        self.assertEqual(len(scan.parsed_data["items"]), 3)
        self.assertEqual(len(self.ocr_svc.list_scans()), 1)

    def test_07_shared_family_funds_fr13_fr14(self) -> None:
        fund = self.ops_svc.create_shared_fund(self.fam_id, "Відпустка 2027", Decimal("10000.00"), date(2027, 6, 1))
        f1 = self.ops_svc.contribute_to_fund(fund.id, self.card.id, self.admin.id, Decimal("6000.00"), "deposit")
        self.assertEqual(f1.progress_percent, 60.0)
        f2 = self.ops_svc.contribute_to_fund(fund.id, self.card.id, self.admin.id, Decimal("1000.00"), "withdraw")
        self.assertEqual(f2.current_amount, Decimal("5000.00"))
        f3 = self.ops_svc.contribute_to_fund(fund.id, self.card.id, self.admin.id, Decimal("5000.00"), "deposit")
        self.assertEqual(f3.state, "goal_reached")
        self.assertEqual(len(self.ops_svc.list_fund_contributions()), 3)

    def test_08_deposits_loans_and_interest_reconciliation_fr15_fr16_fr17(self) -> None:
        self.assertEqual(self.acc_svc.calculate_deposit_simple_interest(self.deposit.id, days=30), Decimal("1191.78"))
        self.assertGreater(self.acc_svc.forecast_deposit_maturity(self.deposit.id, 12), Decimal("115000.00"))
        self.assertEqual(self.acc_svc.calculate_loan_annuity_payment(Decimal("120000.00"), Decimal("24.00"), 12), Decimal("11347.15"))
        diff_sched = self.acc_svc.build_differentiated_schedule(Decimal("120000.00"), Decimal("24.00"), 12)
        self.assertEqual(diff_sched[0]["total"], Decimal("12400.00"))

        rec = self.acc_svc.reconcile_interest(self.deposit.id, "2026-11", 30, Decimal("1185.00"))
        self.assertEqual(rec.discrepancy, Decimal("-6.78"))
        self.assertTrue(rec.is_discrepant)
        rec_ok = self.acc_svc.reconcile_interest(self.deposit.id, "2026-12", 30, Decimal("1191.80"))
        self.assertFalse(rec_ok.is_discrepant)

    def test_09_bridge_excel_and_sql_exchange_with_dedup_fr10_fr11_fr12(self) -> None:
        self.ops_svc.register_transaction(self.card.id, self.cat_food.id, "expense", Decimal("520.00"), "Чек 1")
        self.ops_svc.register_transaction(self.card.id, self.cat_util.id, "expense", Decimal("1800.00"), "Чек 2")

        with tempfile.TemporaryDirectory() as tmpdir:
            xlsx_path = os.path.join(tmpdir, "ops.xlsx")
            sql_path = os.path.join(tmpdir, "ext.sqlite")

            ex_xlsx = OperationsDataExchange(self.db, self.ops_svc, ExcelFormatImplementor())
            self.assertEqual(ex_xlsx.export_all(xlsx_path), 2)
            res_dup = ex_xlsx.import_with_dedup(xlsx_path)
            self.assertEqual(res_dup["imported"], 0)
            self.assertEqual(res_dup["skipped_duplicates"], 2)

            ex_sql = OperationsDataExchange(self.db, self.ops_svc, RelationalSQLImplementor())
            self.assertEqual(ex_sql.export_all(sql_path), 2)

            db2 = DatabaseManager(":memory:")
            db2.init_schema()
            acc2 = AccountsService(db2, self.auth)
            ops2 = OperationsService(db2, acc2)
            u2 = acc2.register_user("Тест", "t2", "Pass1234", "family_admin", None)
            acc2.create_account(u2.id, "Картка", "card", "UAH", Decimal("50000.00"))
            for cname, ctype in [("Зарплата", "income"), ("Витрати", "expense"), ("Продукти", "expense"), ("Комунальні", "expense")]:
                ops2.create_category(cname, ctype)
            res_imp = OperationsDataExchange(db2, ops2, RelationalSQLImplementor()).import_with_dedup(sql_path)
            self.assertEqual(res_imp["imported"], 2)
            db2.close()

    def test_10_analytics_and_10k_performance_nfr(self) -> None:
        base_dt = datetime(2026, 1, 1, 10, 0)
        objs = [
            TransactionORM(
                account_id=self.card.id,
                category_id=self.cat_food.id if i % 3 else self.cat_util.id,
                tx_type="income" if i % 10 == 0 else "expense",
                amount=Decimal("1500.00") if i % 10 == 0 else Decimal("245.50"),
                commission=Decimal("0.00"),
                tx_date=base_dt + timedelta(minutes=i * 50),
                description=f"Операція #{i} продукти" if i % 2 == 0 else f"Платіж #{i}",
            )
            for i in range(10000)
        ]
        with self.db.session() as session:
            session.add_all(objs)

        t0 = time.perf_counter()
        res_filter = self.ops_svc.filter_transactions(account_id=self.card.id, category_id=self.cat_food.id, query="продукти", limit=50)
        self.assertEqual(len(res_filter), 50)
        self.assertLess((time.perf_counter() - t0) * 1000, 500.0)

        t1 = time.perf_counter()
        summary = self.ana_svc.summary_by_category("2026-01-01", "2026-12-31T23:59:59")
        cashflow = self.ana_svc.monthly_cashflow("2026")
        self.assertGreaterEqual(len(summary), 2)
        self.assertGreaterEqual(len(cashflow), 10)
        self.assertLess((time.perf_counter() - t1) * 1000, 2000.0)

    def test_11_idempotent_seed_and_url_normalization(self) -> None:
        self.assertEqual(
            normalize_database_url("postgresql://app:secret@postgres:5432/accounting"),
            "postgresql+psycopg://app:secret@postgres:5432/accounting",
        )
        db_s = DatabaseManager(":memory:")
        db_s.init_schema()
        acc_s = AccountsService(db_s, self.auth)
        ops_s = OperationsService(db_s, acc_s)
        ocr_s = ReceiptParserWorker(db_s)
        seed_demo_data(db_s, acc_s, ops_s, ocr_s)
        seed_demo_data(db_s, acc_s, ops_s, ocr_s)
        self.assertEqual(len(acc_s.list_users()), 2)
        self.assertEqual(len(acc_s.list_accounts()), 5)
        db_s.close()


class TestFlaskSmorestAPIAndWebUI(unittest.TestCase):
    """Інтеграційні тести Flask-Smorest, Marshmallow (422), Flask-JWT-Extended та Swagger UI."""

    def setUp(self) -> None:
        self.app = create_app(db_path=":memory:", secret_key="api-test-secret", seed=True)
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.app.extensions["accounting_services"]["db"].close()

    def test_12_swagger_openapi_and_health(self) -> None:
        r_health = self.client.get("/api/v1/health")
        self.assertEqual(r_health.status_code, 200)
        self.assertEqual(r_health.get_json()["status"], "ok")

        r_spec = self.client.get("/api/openapi.json")
        self.assertEqual(r_spec.status_code, 200)
        spec = r_spec.get_json()
        self.assertEqual(spec["openapi"], "3.0.3")
        self.assertIn("/api/v1/auth/login", spec["paths"])
        self.assertIn("/api/v1/accounts", spec["paths"])

        r_docs = self.client.get("/api/docs")
        self.assertEqual(r_docs.status_code, 200)

    def test_13_jwt_auth_and_marshmallow_validation_422(self) -> None:
        # Неавторизований запит повертає 401
        r_unauth = self.client.get("/api/v1/accounts")
        self.assertEqual(r_unauth.status_code, 401)

        # Валідація Marshmallow повертає 422 при відсутньому полі
        r_bad = self.client.post("/api/v1/auth/login", json={"username": "m.hnitii"})
        self.assertEqual(r_bad.status_code, 422)

        # Коректний логін видає JWT-токен
        r_login = self.client.post("/api/v1/auth/login", json={"username": "m.hnitii", "password": "StrongPass123"})
        self.assertEqual(r_login.status_code, 200)
        token = r_login.get_json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        # Некоректний account_type блокується Marshmallow (422)
        r_invalid_acc = self.client.post(
            "/api/v1/accounts",
            json={"name": "Крипто", "account_type": "crypto", "currency": "UAH"},
            headers=headers,
        )
        self.assertEqual(r_invalid_acc.status_code, 422)

        # Коректне створення рахунку (201)
        r_ok = self.client.post(
            "/api/v1/accounts",
            json={"name": "Нова картка API", "account_type": "card", "currency": "EUR", "balance": "250.00"},
            headers=headers,
        )
        self.assertEqual(r_ok.status_code, 201)
        self.assertEqual(r_ok.get_json()["balance"], "250.00")

    def test_14_web_ui_all_four_pages_render(self) -> None:
        r_login = self.client.post("/login", data={"username": "m.hnitii", "password": "StrongPass123"}, follow_redirects=True)
        self.assertEqual(r_login.status_code, 200)
        for path in ("/dashboard", "/operations", "/funds", "/analytics"):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200, f"Failed rendering {path}")


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations
from decimal import Decimal
from pathlib import Path

from flask import request
from flask.views import MethodView
from flask_jwt_extended import create_access_token, get_jwt, get_jwt_identity, jwt_required
from flask_smorest import Blueprint, abort
from werkzeug.utils import secure_filename

from gateway.api.schemas import (
    AccountCreateSchema,
    AccountRenameSchema,
    AccountResponseSchema,
    AccountStateSchema,
    AnalyticsCategoryItemSchema,
    AnalyticsQuerySchema,
    CategoryCreateSchema,
    CategoryResponseSchema,
    FamilyMemberAddSchema,
    FundContributeSchema,
    FundCreateSchema,
    FundResponseSchema,
    HealthResponseSchema,
    InterestAccrualResponseSchema,
    InterestReconcileSchema,
    LoginSchema,
    MessageResponseSchema,
    ReceiptUploadResponseSchema,
    RegisterSchema,
    TokenResponseSchema,
    TransactionCreateSchema,
    TransactionQuerySchema,
    TransactionResponseSchema,
    TransactionUpdateSchema,
    TransferCreateSchema,
    UserResponseSchema,
)
from shared.db.connection import DatabaseManager
from services.accounts_service.service import AccountsService
from services.analytics_service.service import AnalyticsService
from services.operations_service.service import OperationsService
from services.receipts_worker.parser import ReceiptParserWorker


def build_api_blueprints(
    db: DatabaseManager,
    acc_svc: AccountsService,
    ops_svc: OperationsService,
    ana_svc: AnalyticsService,
    ocr_svc: ReceiptParserWorker,
    upload_dir: Path,
):
    """Створює набір flask-smorest Blueprint із валідацією Marshmallow та JWT-авторизацією."""

    system_blp = Blueprint("system_api", __name__, url_prefix="/api/v1", description="Системний моніторинг")
    auth_blp = Blueprint("auth_api", __name__, url_prefix="/api/v1/auth", description="Автентифікація та JWT")
    accounts_blp = Blueprint("accounts_api", __name__, url_prefix="/api/v1/accounts", description="Рахунки, стани та сім'я")
    tx_blp = Blueprint("transactions_api", __name__, url_prefix="/api/v1/transactions", description="Операції, перекази та категорії")
    funds_blp = Blueprint("funds_api", __name__, url_prefix="/api/v1/funds", description="Спільні сімейні фонди")
    analytics_blp = Blueprint("analytics_api", __name__, url_prefix="/api/v1/analytics", description="Аналітика та звірка відсотків")
    receipts_blp = Blueprint("receipts_api", __name__, url_prefix="/api/v1/receipts", description="OCR-розпізнавання чеків")

    # ---------------- SYSTEM ----------------
    @system_blp.route("/health")
    class HealthResource(MethodView):
        @system_blp.response(200, HealthResponseSchema)
        def get(self):
            return {"status": "ok", "database": db.backend_name, "orm": "SQLAlchemy 2.x + Alembic"}

    # ---------------- AUTH ----------------
    @auth_blp.route("/login")
    class LoginResource(MethodView):
        @auth_blp.arguments(LoginSchema)
        @auth_blp.response(200, TokenResponseSchema)
        def post(self, data):
            try:
                user = acc_svc.verify_credentials(data["username"], data["password"])
            except PermissionError as exc:
                abort(401, message=str(exc))
            token = create_access_token(
                identity=str(user.id),
                additional_claims={"username": user.username, "role": user.role, "family_id": user.family_id},
            )
            return {"access_token": token, "token_type": "Bearer"}

    @auth_blp.route("/register")
    class RegisterResource(MethodView):
        @auth_blp.arguments(RegisterSchema)
        @auth_blp.response(201, UserResponseSchema)
        def post(self, data):
            try:
                users = acc_svc.list_users()
                fam_id = users[0].family_id if users and users[0].family_id else acc_svc.create_family("Нова сім'я")
                return acc_svc.register_user(
                    data["full_name"], data["username"], data["password"], data["role"], fam_id
                )
            except Exception as exc:
                abort(400, message=str(exc))

    @auth_blp.route("/me")
    class MeResource(MethodView):
        @jwt_required()
        @auth_blp.doc(security=[{"BearerAuth": []}])
        @auth_blp.response(200, UserResponseSchema)
        def get(self):
            user = acc_svc.get_user(int(get_jwt_identity()))
            if not user:
                abort(404, message="Користувача не знайдено.")
            return user

    # ---------------- ACCOUNTS & FAMILY ----------------
    @accounts_blp.route("")
    class AccountsCollectionResource(MethodView):
        @jwt_required()
        @accounts_blp.doc(security=[{"BearerAuth": []}])
        @accounts_blp.response(200, AccountResponseSchema(many=True))
        def get(self):
            return acc_svc.list_accounts()

        @jwt_required()
        @accounts_blp.doc(security=[{"BearerAuth": []}])
        @accounts_blp.arguments(AccountCreateSchema)
        @accounts_blp.response(201, AccountResponseSchema)
        def post(self, data):
            try:
                return acc_svc.create_account(
                    user_id=int(get_jwt_identity()),
                    name=data["name"],
                    account_type=data["account_type"],
                    currency=data["currency"],
                    initial_balance=Decimal(str(data["balance"])),
                    interest_rate=Decimal(str(data["interest_rate"])),
                    term_months=data["term_months"],
                    capitalization=data["capitalization"],
                )
            except Exception as exc:
                abort(400, message=str(exc))

    @accounts_blp.route("/<int:account_id>")
    class AccountItemResource(MethodView):
        @jwt_required()
        @accounts_blp.doc(security=[{"BearerAuth": []}])
        @accounts_blp.arguments(AccountRenameSchema)
        @accounts_blp.response(200, AccountResponseSchema)
        def patch(self, data, account_id: int):
            try:
                return acc_svc.rename_account(account_id, data["name"])
            except Exception as exc:
                abort(400, message=str(exc))

    @accounts_blp.route("/<int:account_id>/state")
    class AccountStateResource(MethodView):
        @jwt_required()
        @accounts_blp.doc(security=[{"BearerAuth": []}])
        @accounts_blp.arguments(AccountStateSchema)
        @accounts_blp.response(200, AccountResponseSchema)
        def patch(self, data, account_id: int):
            try:
                return acc_svc.change_account_state(account_id, data["action"])
            except Exception as exc:
                abort(400, message=str(exc))

    @accounts_blp.route("/family/members")
    class FamilyMembersResource(MethodView):
        @jwt_required()
        @accounts_blp.doc(security=[{"BearerAuth": []}])
        @accounts_blp.response(200, UserResponseSchema(many=True))
        def get(self):
            claims = get_jwt()
            return acc_svc.list_users(family_id=claims.get("family_id"))

        @jwt_required()
        @accounts_blp.doc(security=[{"BearerAuth": []}])
        @accounts_blp.arguments(FamilyMemberAddSchema)
        @accounts_blp.response(200, MessageResponseSchema)
        def post(self, data):
            claims = get_jwt()
            try:
                acc_svc.add_family_member(claims.get("role", ""), data["user_id"], claims.get("family_id") or 1)
                return {"message": "Учасника додано до сім'ї."}
            except PermissionError as exc:
                abort(403, message=str(exc))
            except Exception as exc:
                abort(400, message=str(exc))

    # ---------------- TRANSACTIONS & CATEGORIES ----------------
    @tx_blp.route("")
    class TransactionsResource(MethodView):
        @jwt_required()
        @tx_blp.doc(security=[{"BearerAuth": []}])
        @tx_blp.arguments(TransactionQuerySchema, location="query")
        @tx_blp.response(200, TransactionResponseSchema(many=True))
        def get(self, args):
            return ops_svc.filter_transactions(
                account_id=args.get("account_id"),
                category_id=args.get("category_id"),
                date_from=args.get("date_from"),
                date_to=args.get("date_to"),
                min_amount=args.get("min_amount"),
                query=args.get("q"),
                limit=args.get("limit", 50),
            )

        @jwt_required()
        @tx_blp.doc(security=[{"BearerAuth": []}])
        @tx_blp.arguments(TransactionCreateSchema)
        @tx_blp.response(201, TransactionResponseSchema)
        def post(self, data):
            try:
                tx = ops_svc.register_transaction(
                    account_id=data["account_id"],
                    category_id=data.get("category_id"),
                    tx_type=data["tx_type"],
                    amount=Decimal(str(data["amount"])),
                    description=data.get("description", ""),
                )
                return {
                    "id": tx.id,
                    "account_id": tx.account_id,
                    "category_id": tx.category_id,
                    "tx_type": tx.tx_type,
                    "amount": str(tx.amount),
                    "commission": str(tx.commission),
                    "tx_date": tx.tx_date.isoformat(),
                    "description": tx.description,
                }
            except Exception as exc:
                abort(400, message=str(exc))

    @tx_blp.route("/transfer")
    class TransferResource(MethodView):
        @jwt_required()
        @tx_blp.doc(security=[{"BearerAuth": []}])
        @tx_blp.arguments(TransferCreateSchema)
        @tx_blp.response(201, TransactionResponseSchema)
        def post(self, data):
            try:
                tx = ops_svc.transfer_between_accounts(
                    from_account_id=data["from_account_id"],
                    to_account_id=data["to_account_id"],
                    amount=Decimal(str(data["amount"])),
                    commission_pct=Decimal(str(data["commission_pct"])),
                    fixed_fee=Decimal(str(data["fixed_fee"])),
                    description=data["description"],
                )
                return {
                    "id": tx.id,
                    "account_id": tx.account_id,
                    "category_id": None,
                    "tx_type": tx.tx_type,
                    "amount": str(tx.amount),
                    "commission": str(tx.commission),
                    "tx_date": tx.tx_date.isoformat(),
                    "description": tx.description,
                }
            except Exception as exc:
                abort(400, message=str(exc))

    @tx_blp.route("/<int:tx_id>")
    class TransactionItemResource(MethodView):
        @jwt_required()
        @tx_blp.doc(security=[{"BearerAuth": []}])
        @tx_blp.arguments(TransactionUpdateSchema)
        @tx_blp.response(200, MessageResponseSchema)
        def patch(self, data, tx_id: int):
            try:
                ops_svc.update_transaction_description(tx_id, data["description"])
                return {"message": f"Опис операції #{tx_id} оновлено."}
            except Exception as exc:
                abort(400, message=str(exc))

        @jwt_required()
        @tx_blp.doc(security=[{"BearerAuth": []}])
        @tx_blp.response(200, MessageResponseSchema)
        def delete(self, tx_id: int):
            try:
                ops_svc.delete_transaction(tx_id)
                return {"message": f"Операцію #{tx_id} видалено."}
            except Exception as exc:
                abort(400, message=str(exc))

    @tx_blp.route("/categories")
    class CategoriesResource(MethodView):
        @jwt_required()
        @tx_blp.doc(security=[{"BearerAuth": []}])
        @tx_blp.response(200, CategoryResponseSchema(many=True))
        def get(self):
            return ops_svc.get_category_tree()

        @jwt_required()
        @tx_blp.doc(security=[{"BearerAuth": []}])
        @tx_blp.arguments(CategoryCreateSchema)
        @tx_blp.response(201, CategoryResponseSchema)
        def post(self, data):
            try:
                c = ops_svc.create_category(data["name"], data["category_type"], data.get("parent_id"))
                return {"id": c.id, "parent_id": c.parent_id, "name": c.name, "category_type": c.category_type}
            except Exception as exc:
                abort(400, message=str(exc))

    # ---------------- SHARED FUNDS ----------------
    @funds_blp.route("")
    class FundsCollectionResource(MethodView):
        @jwt_required()
        @funds_blp.doc(security=[{"BearerAuth": []}])
        @funds_blp.response(200, FundResponseSchema(many=True))
        def get(self):
            return ops_svc.list_shared_funds()

        @jwt_required()
        @funds_blp.doc(security=[{"BearerAuth": []}])
        @funds_blp.arguments(FundCreateSchema)
        @funds_blp.response(201, FundResponseSchema)
        def post(self, data):
            claims = get_jwt()
            if claims.get("role") != "family_admin":
                abort(403, message="Створювати спільний фонд може лише адміністратор сім'ї.")
            try:
                return ops_svc.create_shared_fund(
                    family_id=claims.get("family_id") or 1,
                    name=data["name"],
                    target_amount=Decimal(str(data["target_amount"])),
                    deadline=data.get("deadline"),
                )
            except Exception as exc:
                abort(400, message=str(exc))

    @funds_blp.route("/<int:fund_id>/contribute")
    class FundContributeResource(MethodView):
        @jwt_required()
        @funds_blp.doc(security=[{"BearerAuth": []}])
        @funds_blp.arguments(FundContributeSchema)
        @funds_blp.response(200, FundResponseSchema)
        def post(self, data, fund_id: int):
            try:
                return ops_svc.contribute_to_fund(
                    fund_id=fund_id,
                    account_id=data["account_id"],
                    user_id=int(get_jwt_identity()),
                    amount=Decimal(str(data["amount"])),
                    direction=data["direction"],
                )
            except Exception as exc:
                abort(400, message=str(exc))

    # ---------------- ANALYTICS & INTEREST ----------------
    @analytics_blp.route("/summary")
    class AnalyticsSummaryResource(MethodView):
        @jwt_required()
        @analytics_blp.doc(security=[{"BearerAuth": []}])
        @analytics_blp.arguments(AnalyticsQuerySchema, location="query")
        @analytics_blp.response(200, AnalyticsCategoryItemSchema(many=True))
        def get(self, args):
            return ana_svc.summary_by_category(args["date_from"], args["date_to"])

    @analytics_blp.route("/interest/reconcile")
    class InterestReconcileResource(MethodView):
        @jwt_required()
        @analytics_blp.doc(security=[{"BearerAuth": []}])
        @analytics_blp.arguments(InterestReconcileSchema)
        @analytics_blp.response(200, InterestAccrualResponseSchema)
        def post(self, data):
            try:
                return acc_svc.reconcile_interest(
                    account_id=data["account_id"],
                    period_month=data["period_month"],
                    days=data["days"],
                    bank_amount=Decimal(str(data["bank_amount"])),
                )
            except Exception as exc:
                abort(400, message=str(exc))

    # ---------------- RECEIPTS OCR ----------------
    @receipts_blp.route("/upload")
    class ReceiptUploadResource(MethodView):
        @jwt_required()
        @receipts_blp.doc(security=[{"BearerAuth": []}])
        @receipts_blp.response(202, ReceiptUploadResponseSchema)
        def post(self):
            raw_text = request.form.get("raw_text", "").strip()
            uploaded = request.files.get("file")
            if not raw_text and (not uploaded or not uploaded.filename):
                abort(400, message="Передайте файл чека (file) або текст чека (raw_text).")
            saved_path = str(upload_dir / "api_receipt.txt")
            if uploaded and uploaded.filename:
                fname = secure_filename(uploaded.filename)
                full_p = upload_dir / fname
                uploaded.save(str(full_p))
                saved_path = str(full_p)
            try:
                from shared.celery_app import process_receipt_ocr_task

                task = process_receipt_ocr_task.delay(saved_path, raw_text)
                return {
                    "status": "queued",
                    "task_id": str(task.id),
                    "scan_id": None,
                    "file_path": saved_path,
                    "total_sum": None,
                }
            except Exception:
                text_val = raw_text or ocr_svc.extract_text_from_file(saved_path)
                scan = ocr_svc.save_scan(saved_path, text_val)
                return {
                    "status": "processed",
                    "task_id": None,
                    "scan_id": scan.id,
                    "file_path": saved_path,
                    "total_sum": str(scan.total_sum),
                }

    return [system_blp, auth_blp, accounts_blp, tx_blp, funds_blp, analytics_blp, receipts_blp]

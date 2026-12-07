from __future__ import annotations
import os
import tempfile
from datetime import date, timedelta
from decimal import Decimal
from functools import wraps
from pathlib import Path
from typing import Optional

from shared.db.connection import DatabaseManager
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


def create_app(
    db_path: Optional[str] = None,
    secret_key: Optional[str] = None,
    seed: bool = True,
):
    from flask import (
        Flask,
        flash,
        get_flashed_messages,
        make_response,
        redirect,
        render_template,
        request,
        send_file,
        url_for,
    )
    from flask_jwt_extended import (
        JWTManager,
        create_access_token,
        get_jwt_identity,
        set_access_cookies,
        unset_jwt_cookies,
        verify_jwt_in_request,
    )
    from flask_smorest import Api
    from werkzeug.utils import secure_filename

    from gateway.api.blueprints import build_api_blueprints

    app = Flask(__name__, template_folder="templates", static_folder="static")
    sec = secret_key or os.getenv("JWT_SECRET_KEY", "kpi-dev-secret-key-2026")
    app.secret_key = sec

    # Flask-JWT-Extended configuration (headers for REST API / Swagger + cookies for Web UI)
    app.config["JWT_SECRET_KEY"] = sec
    app.config["JWT_TOKEN_LOCATION"] = ["headers", "cookies"]
    app.config["JWT_ACCESS_COOKIE_NAME"] = "access_token"
    app.config["JWT_COOKIE_CSRF_PROTECT"] = False
    app.config["JWT_COOKIE_SAMESITE"] = "Lax"
    app.config["JWT_ACCESS_TOKEN_EXPIRES"] = timedelta(hours=24)

    # Flask-Smorest OpenAPI 3.0.3 + Swagger UI configuration
    app.config["API_TITLE"] = "Personal Accounting REST API"
    app.config["API_VERSION"] = "1.0.0"
    app.config["OPENAPI_VERSION"] = "3.0.3"
    app.config["OPENAPI_URL_PREFIX"] = "/api"
    app.config["OPENAPI_SWAGGER_UI_PATH"] = "/docs"
    app.config["OPENAPI_SWAGGER_UI_URL"] = "https://cdn.jsdelivr.net/npm/swagger-ui-dist/"
    app.config["API_SPEC_OPTIONS"] = {
        "components": {
            "securitySchemes": {
                "BearerAuth": {
                    "type": "http",
                    "scheme": "bearer",
                    "bearerFormat": "JWT",
                }
            }
        }
    }

    JWTManager(app)
    api = Api(app)

    db = DatabaseManager(db_path)
    # На SQLite (локально / у тестах) ініціалізуємо схему автоматично; на PostgreSQL схему створює Alembic
    if not db.is_postgres:
        db.init_schema()

    auth = AuthManager(secret_key=sec)
    acc_svc = AccountsService(db, auth)
    ops_svc = OperationsService(db, acc_svc)
    ana_svc = AnalyticsService(db)
    ocr_svc = ReceiptParserWorker(db)

    upload_dir = Path(os.getenv("RECEIPTS_DIR", "/tmp/receipts_storage"))
    upload_dir.mkdir(parents=True, exist_ok=True)

    if seed:
        seed_demo_data(db, acc_svc, ops_svc, ocr_svc)

    # Register flask-smorest REST API blueprints
    for blp in build_api_blueprints(db, acc_svc, ops_svc, ana_svc, ocr_svc, upload_dir):
        api.register_blueprint(blp)

    # Expose services on app for integration tests
    app.extensions["accounting_services"] = {
        "db": db, "auth": auth, "accounts": acc_svc,
        "operations": ops_svc, "analytics": ana_svc, "ocr": ocr_svc,
    }

    def _current_user():
        try:
            verify_jwt_in_request(optional=True)
            ident = get_jwt_identity()
            if not ident:
                return None
            return acc_svc.get_user(int(ident))
        except Exception:
            return None

    def login_required(view_fn):
        @wraps(view_fn)
        def wrapped(*args, **kwargs):
            if _current_user() is None:
                return redirect(url_for("login_view"))
            return view_fn(*args, **kwargs)
        return wrapped

    def _render_page(template_name: str, title: str, active: str, **ctx):
        user = _current_user()
        body = render_template(template_name, current_user=user, **ctx)
        msgs = get_flashed_messages(with_categories=True)
        return render_template(
            "base.html",
            title=title,
            active=active,
            current_user=user,
            messages=msgs,
            db_backend=db.backend_name,
            body_html=body,
        )

    # ---------------------- AUTH ROUTES ----------------------
    @app.route("/")
    def root():
        return redirect(url_for("ui_dashboard") if _current_user() else url_for("login_view"))

    @app.route("/login", methods=["GET", "POST"])
    def login_view():
        if request.method == "POST":
            try:
                user = acc_svc.verify_credentials(request.form["username"], request.form["password"])
                token = create_access_token(
                    identity=str(user.id),
                    additional_claims={"username": user.username, "role": user.role, "family_id": user.family_id},
                )
                resp = make_response(redirect(url_for("ui_dashboard")))
                set_access_cookies(resp, token)
                flash("Успішний вхід до системи (Flask-JWT-Extended).", "ok")
                return resp
            except Exception as exc:
                flash(str(exc), "error")
        return _render_page("login.html", "Вхід", "login")

    @app.route("/register", methods=["GET", "POST"])
    def register_view():
        if request.method == "POST":
            try:
                existing_users = acc_svc.list_users()
                fam_id = existing_users[0].family_id if existing_users and existing_users[0].family_id else acc_svc.create_family("Нова сім'я")
                user = acc_svc.register_user(
                    request.form["full_name"],
                    request.form["username"],
                    request.form["password"],
                    role=request.form.get("role", "family_member"),
                    family_id=fam_id,
                )
                token = create_access_token(
                    identity=str(user.id),
                    additional_claims={"username": user.username, "role": user.role, "family_id": user.family_id},
                )
                resp = make_response(redirect(url_for("ui_dashboard")))
                set_access_cookies(resp, token)
                flash(f"Користувача {user.full_name} зареєстровано.", "ok")
                return resp
            except Exception as exc:
                flash(f"Помилка реєстрації: {exc}", "error")
        return _render_page("register.html", "Реєстрація", "register")

    @app.route("/logout")
    def logout_view():
        resp = make_response(redirect(url_for("login_view")))
        unset_jwt_cookies(resp)
        flash("Ви вийшли з облікового запису.", "ok")
        return resp

    # ---------------------- PAGE 1: DASHBOARD & ACCOUNTS ----------------------
    @app.route("/dashboard")
    @login_required
    def ui_dashboard():
        accounts = acc_svc.list_accounts()
        rates = acc_svc.get_exchange_rates()
        total_uah = sum((acc_svc.convert_to_uah(a.balance, a.currency) for a in accounts), Decimal("0.00"))
        funds = ops_svc.list_shared_funds()
        funds_total = sum((f.current_amount for f in funds), Decimal("0.00"))
        return _render_page(
            "dashboard.html",
            "Головна панель",
            "dashboard",
            accounts=accounts,
            rates=rates,
            total_uah=total_uah,
            active_count=sum(1 for a in accounts if a.state == "active"),
            funds_total=funds_total,
            recent_tx=ops_svc.filter_transactions(limit=6),
            chart_acc_labels=[a.name for a in accounts if a.balance > 0],
            chart_acc_values=[float(acc_svc.convert_to_uah(a.balance, a.currency)) for a in accounts if a.balance > 0],
        )

    @app.route("/accounts/create", methods=["POST"])
    @login_required
    def ui_create_account():
        user = _current_user()
        try:
            acc = acc_svc.create_account(
                user_id=user.id,
                name=request.form["name"],
                account_type=request.form["account_type"],
                currency=request.form.get("currency", "UAH"),
                initial_balance=Decimal(request.form.get("balance", "0.00") or "0.00"),
                interest_rate=Decimal(request.form.get("interest_rate", "0.00") or "0.00"),
                term_months=int(request.form.get("term_months", "0") or "0"),
                capitalization=(request.form["account_type"] == "deposit"),
            )
            flash(f"Рахунок «{acc.name}» створено.", "ok")
        except Exception as exc:
            flash(str(exc), "error")
        return redirect(url_for("ui_dashboard"))

    @app.route("/accounts/<int:account_id>/rename", methods=["POST"])
    @login_required
    def ui_rename_account(account_id: int):
        try:
            acc = acc_svc.rename_account(account_id, request.form["new_name"])
            flash(f"Рахунок #{acc.id} перейменовано на «{acc.name}».", "ok")
        except Exception as exc:
            flash(str(exc), "error")
        return redirect(url_for("ui_dashboard"))

    @app.route("/accounts/<int:account_id>/state", methods=["POST"])
    @login_required
    def ui_change_state(account_id: int):
        try:
            acc = acc_svc.change_account_state(account_id, request.form["action"])
            flash(f"Стан рахунку «{acc.name}» змінено на «{acc.state}».", "ok")
        except Exception as exc:
            flash(str(exc), "error")
        return redirect(url_for("ui_dashboard"))

    @app.route("/rates/update", methods=["POST"])
    @login_required
    def ui_update_rate():
        try:
            acc_svc.set_exchange_rate(request.form["currency"], Decimal(request.form["rate"]))
            flash(f"Курс {request.form['currency']} оновлено.", "ok")
        except Exception as exc:
            flash(str(exc), "error")
        return redirect(url_for("ui_dashboard"))

    # ---------------------- PAGE 2: OPERATIONS, CATEGORIES, OCR, RECURRING ----------------------
    @app.route("/operations")
    @login_required
    def ui_operations():
        acc_id_raw = request.args.get("account_id", "").strip()
        cat_id_raw = request.args.get("category_id", "").strip()
        d_from = request.args.get("date_from", "").strip()
        d_to = request.args.get("date_to", "").strip()
        q = request.args.get("q", "").strip()
        min_raw = request.args.get("min_amount", "").strip()

        acc_id = int(acc_id_raw) if acc_id_raw.isdigit() else None
        cat_id = int(cat_id_raw) if cat_id_raw.isdigit() else None
        min_amt = Decimal(min_raw) if min_raw else None
        scans = ocr_svc.list_scans(limit=1)

        return _render_page(
            "operations.html",
            "Операції, статті та чеки",
            "operations",
            accounts=acc_svc.list_accounts(),
            categories=ops_svc.get_category_tree(),
            transactions=ops_svc.filter_transactions(
                account_id=acc_id, category_id=cat_id,
                date_from=d_from or None, date_to=d_to or None,
                min_amount=min_amt, query=q or None, limit=50,
            ),
            latest_scan=scans[0] if scans else None,
            templates=ops_svc.list_recurring_templates(),
            today_str=date.today().isoformat(),
            filter_acc=acc_id,
            filter_cat=cat_id,
            filter_from=d_from,
            filter_to=d_to,
            filter_q=q,
            filter_min=min_raw,
        )

    @app.route("/operations/add", methods=["POST"])
    @login_required
    def ui_add_operation():
        try:
            tx = ops_svc.register_transaction(
                account_id=int(request.form["account_id"]),
                category_id=int(request.form["category_id"]),
                tx_type=request.form["tx_type"],
                amount=Decimal(request.form["amount"]),
                description=request.form.get("description", ""),
            )
            flash(f"Операцію #{tx.id} на суму {tx.amount} збережено атомарно.", "ok")
        except Exception as exc:
            flash(str(exc), "error")
        return redirect(url_for("ui_operations"))

    @app.route("/operations/transfer", methods=["POST"])
    @login_required
    def ui_transfer():
        try:
            tx = ops_svc.transfer_between_accounts(
                from_account_id=int(request.form["from_account_id"]),
                to_account_id=int(request.form["to_account_id"]),
                amount=Decimal(request.form["amount"]),
                commission_pct=Decimal(request.form.get("commission_pct", "0.00") or "0.00"),
                fixed_fee=Decimal(request.form.get("fixed_fee", "0.00") or "0.00"),
            )
            flash(f"Переказ #{tx.id} виконано (комісія: {tx.commission}).", "ok")
        except Exception as exc:
            flash(str(exc), "error")
        return redirect(url_for("ui_operations"))

    @app.route("/operations/categories/create", methods=["POST"])
    @login_required
    def ui_create_category():
        try:
            p_raw = request.form.get("parent_id", "").strip()
            parent_id = int(p_raw) if p_raw.isdigit() else None
            c = ops_svc.create_category(request.form["name"], request.form["category_type"], parent_id)
            flash(f"Статтю «{c.name}» додано до ієрархічного довідника.", "ok")
        except Exception as exc:
            flash(str(exc), "error")
        return redirect(url_for("ui_operations"))

    @app.route("/operations/<int:tx_id>/edit", methods=["POST"])
    @login_required
    def ui_edit_operation(tx_id: int):
        try:
            ops_svc.update_transaction_description(tx_id, request.form["description"])
            flash(f"Опис операції #{tx_id} оновлено.", "ok")
        except Exception as exc:
            flash(str(exc), "error")
        return redirect(url_for("ui_operations"))

    @app.route("/operations/<int:tx_id>/delete", methods=["POST"])
    @login_required
    def ui_delete_operation(tx_id: int):
        try:
            ops_svc.delete_transaction(tx_id)
            flash(f"Операцію #{tx_id} видалено з перерахунком балансу.", "ok")
        except Exception as exc:
            flash(str(exc), "error")
        return redirect(url_for("ui_operations"))

    @app.route("/operations/ocr", methods=["POST"])
    @login_required
    def ui_ocr_upload():
        try:
            raw_text = request.form.get("raw_text", "").strip()
            uploaded = request.files.get("receipt_file")
            saved_path = "/storage/receipts/manual_text_receipt.txt"
            if uploaded and uploaded.filename:
                fname = secure_filename(uploaded.filename)
                full_p = upload_dir / fname
                uploaded.save(str(full_p))
                saved_path = str(full_p)
                if not raw_text:
                    raw_text = ocr_svc.extract_text_from_file(saved_path)
            if not raw_text:
                raise ValueError("Завантажте файл чека (JPG, PNG, PDF) або введіть текст чека.")
            scan = ocr_svc.save_scan(saved_path, raw_text)
            flash(
                f"Чек #{scan.id} розпізнано: {scan.merchant}, сума {scan.total_sum} UAH, "
                f"стаття «{scan.parsed_data.get('suggested_category')}».",
                "ok",
            )
        except Exception as exc:
            flash(str(exc), "error")
        return redirect(url_for("ui_operations"))

    @app.route("/operations/ocr/<int:scan_id>/confirm", methods=["POST"])
    @login_required
    def ui_ocr_confirm(scan_id: int):
        try:
            scan = ocr_svc.get_scan(scan_id)
            if not scan:
                raise ValueError("Скан чека не знайдено.")
            if scan.total_sum <= 0:
                raise ValueError("Розпізнана сума чека дорівнює 0.00 — введіть витрату вручну.")
            tx = ops_svc.register_transaction(
                account_id=int(request.form["account_id"]),
                category_id=int(request.form["category_id"]),
                tx_type="expense",
                amount=scan.total_sum,
                description=f"Чек: {scan.merchant}",
            )
            ocr_svc.link_scan_to_transaction(scan_id, tx.id)
            flash(f"Операцію витрати #{tx.id} за чеком #{scan_id} створено.", "ok")
        except Exception as exc:
            flash(str(exc), "error")
        return redirect(url_for("ui_operations"))

    @app.route("/operations/recurring/create", methods=["POST"])
    @login_required
    def ui_create_recurring():
        try:
            acc = acc_svc.get_account(int(request.form["account_id"]))
            tpl = ops_svc.save_recurring_template(
                RecurringTemplate(
                    id=None,
                    account_id=acc.id,
                    category_id=int(request.form["category_id"]),
                    tx_type=request.form["tx_type"],
                    amount=Decimal(request.form["amount"]),
                    currency=acc.currency,
                    description=request.form["description"],
                    periodicity=request.form["periodicity"],
                    next_date=date.fromisoformat(request.form["next_date"]),
                )
            )
            flash(f"Періодичний шаблон #{tpl.id} «{tpl.description}» збережено.", "ok")
        except Exception as exc:
            flash(str(exc), "error")
        return redirect(url_for("ui_operations"))

    @app.route("/operations/recurring/<int:tpl_id>/clone", methods=["POST"])
    @login_required
    def ui_clone_recurring(tpl_id: int):
        try:
            cloned = ops_svc.clone_recurring_template(tpl_id)
            flash(f"Шаблон #{tpl_id} клоновано через Prototype → новий шаблон #{cloned.id}.", "ok")
        except Exception as exc:
            flash(str(exc), "error")
        return redirect(url_for("ui_operations"))

    @app.route("/operations/recurring/run", methods=["POST"])
    @login_required
    def ui_run_recurring():
        try:
            created = ops_svc.run_due_recurring(today=date.today())
            flash(f"Планувальник виконав перевірку: створено {len(created)} періодичних операцій.", "ok")
        except Exception as exc:
            flash(str(exc), "error")
        return redirect(url_for("ui_operations"))

    # ---------------------- PAGE 3: SHARED FAMILY FUNDS & MEMBERS ----------------------
    @app.route("/funds")
    @login_required
    def ui_funds():
        user = _current_user()
        return _render_page(
            "funds.html",
            "Сімейні фонди та учасники",
            "funds",
            funds=ops_svc.list_shared_funds(),
            accounts=acc_svc.list_accounts(),
            contributions=ops_svc.list_fund_contributions(),
            family_members=acc_svc.list_users(family_id=user.family_id),
        )

    @app.route("/funds/members/invite", methods=["POST"])
    @login_required
    def ui_invite_member():
        user = _current_user()
        try:
            if user.role != "family_admin":
                raise PermissionError("Запрошувати учасників сім'ї може лише адміністратор.")
            new_u = acc_svc.register_user(
                full_name=request.form["full_name"],
                username=request.form["username"],
                password=request.form["password"],
                role="family_member",
                family_id=user.family_id or 1,
            )
            flash(f"Учасника сім'ї «{new_u.full_name}» ({new_u.username}) додано.", "ok")
        except Exception as exc:
            flash(str(exc), "error")
        return redirect(url_for("ui_funds"))

    @app.route("/funds/create", methods=["POST"])
    @login_required
    def ui_create_fund():
        user = _current_user()
        try:
            if user.role != "family_admin":
                raise PermissionError("Створювати фонди може лише адміністратор сім'ї.")
            dl = request.form.get("deadline", "").strip()
            f = ops_svc.create_shared_fund(
                family_id=user.family_id or 1,
                name=request.form["name"],
                target_amount=Decimal(request.form["target_amount"]),
                deadline=date.fromisoformat(dl) if dl else None,
            )
            flash(f"Спільний фонд «{f.name}» створено.", "ok")
        except Exception as exc:
            flash(str(exc), "error")
        return redirect(url_for("ui_funds"))

    @app.route("/funds/contribute", methods=["POST"])
    @login_required
    def ui_contribute_fund():
        user = _current_user()
        try:
            fund = ops_svc.contribute_to_fund(
                fund_id=int(request.form["fund_id"]),
                account_id=int(request.form["account_id"]),
                user_id=user.id,
                amount=Decimal(request.form["amount"]),
                direction=request.form.get("direction", "deposit"),
            )
            flash(f"Фонд «{fund.name}» оновлено: {fund.current_amount}/{fund.target_amount} UAH ({fund.progress_percent}%).", "ok")
        except Exception as exc:
            flash(str(exc), "error")
        return redirect(url_for("ui_funds"))

    # ---------------------- PAGE 4: ANALYTICS, DEPOSITS/LOANS, INTEREST, EXCHANGE ----------------------
    @app.route("/analytics")
    @login_required
    def ui_analytics():
        d_from = request.args.get("date_from", "2026-01-01").strip() or "2026-01-01"
        d_to = request.args.get("date_to", "2026-12-31").strip() or "2026-12-31"
        year_str = request.args.get("year", "2026").strip() or "2026"

        loan_sum = Decimal(request.args.get("loan_sum", "120000.00") or "120000.00")
        loan_rate = Decimal(request.args.get("loan_rate", "24.00") or "24.00")
        loan_months = int(request.args.get("loan_months", "12") or "12")
        annuity = acc_svc.calculate_loan_annuity_payment(loan_sum, loan_rate, loan_months)
        diff_schedule = acc_svc.build_differentiated_schedule(loan_sum, loan_rate, loan_months)

        all_accounts = acc_svc.list_accounts()
        interest_accs = [a for a in all_accounts if a.account_type in ("deposit", "credit")] or all_accounts
        deposit_forecasts = [
            {
                "name": a.name,
                "balance": a.balance,
                "currency": a.currency,
                "rate": a.interest_rate,
                "term_months": a.term_months,
                "capitalization": a.capitalization,
                "maturity_total": acc_svc.forecast_deposit_maturity(a.id),
                "expected_profit": (acc_svc.forecast_deposit_maturity(a.id) - a.balance).quantize(Decimal("0.01")),
            }
            for a in all_accounts
            if a.account_type == "deposit"
        ]

        cat_exp = [s for s in ana_svc.summary_by_category(d_from, d_to) if s["tx_type"] == "expense"]
        cf = ana_svc.monthly_cashflow(year_str)

        return _render_page(
            "analytics.html",
            "Відсотки, аналітика та обмін",
            "analytics",
            interest_accounts=interest_accs,
            deposit_forecasts=deposit_forecasts,
            accruals=acc_svc.list_interest_accruals(),
            cat_labels=[s["category"] for s in cat_exp],
            cat_values=[float(s["total"]) for s in cat_exp],
            cf_months=[c["month"] for c in cf],
            cf_income=[float(c["income"]) for c in cf],
            cf_expense=[float(c["expense"]) for c in cf],
            cf_net=[float(c["net"]) for c in cf],
            date_from=d_from,
            date_to=d_to,
            year_str=year_str,
            loan_sum=loan_sum,
            loan_rate=loan_rate,
            loan_months=loan_months,
            annuity_payment=annuity,
            diff_schedule=diff_schedule[:6],
            diff_total_months=len(diff_schedule),
        )

    @app.route("/analytics/reconcile", methods=["POST"])
    @login_required
    def ui_reconcile():
        try:
            rec = acc_svc.reconcile_interest(
                account_id=int(request.form["account_id"]),
                period_month=request.form["period_month"],
                days=int(request.form["days"]),
                bank_amount=Decimal(request.form["bank_amount"]),
            )
            if rec.is_discrepant:
                flash(f"Увага! Виявлено розбіжність Δ = {rec.discrepancy} UAH (очікувано {rec.calculated_amount}).", "error")
            else:
                flash(f"Нарахування банку збігається з розрахунком (Δ = {rec.discrepancy} UAH).", "ok")
        except Exception as exc:
            flash(str(exc), "error")
        return redirect(url_for("ui_analytics"))

    @app.route("/exchange/export/xlsx")
    @login_required
    def ui_export_xlsx():
        tmp = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
        tmp.close()
        OperationsDataExchange(db, ops_svc, ExcelFormatImplementor()).export_all(tmp.name)
        return send_file(tmp.name, as_attachment=True, download_name="personal_accounting_export.xlsx")

    @app.route("/exchange/import/xlsx", methods=["POST"])
    @login_required
    def ui_import_xlsx():
        try:
            f = request.files.get("xlsx_file")
            if not f or not f.filename:
                raise ValueError("Оберіть файл .xlsx.")
            tmp = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
            f.save(tmp.name)
            res = OperationsDataExchange(db, ops_svc, ExcelFormatImplementor()).import_with_dedup(tmp.name)
            os.unlink(tmp.name)
            flash(f"Імпорт Excel завершено: додано {res['imported']}, пропущено дублікатів {res['skipped_duplicates']}.", "ok")
        except Exception as exc:
            flash(f"Помилка імпорту Excel: {exc}", "error")
        return redirect(url_for("ui_analytics"))

    @app.route("/exchange/export/sql")
    @login_required
    def ui_export_sql():
        tmp = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        tmp.close()
        OperationsDataExchange(db, ops_svc, RelationalSQLImplementor()).export_all(tmp.name)
        return send_file(tmp.name, as_attachment=True, download_name="personal_accounting_export.sqlite")

    @app.route("/exchange/import/sql", methods=["POST"])
    @login_required
    def ui_import_sql():
        try:
            f = request.files.get("sql_file")
            if not f or not f.filename:
                raise ValueError("Оберіть файл .sqlite.")
            tmp = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
            f.save(tmp.name)
            res = OperationsDataExchange(db, ops_svc, RelationalSQLImplementor()).import_with_dedup(tmp.name)
            os.unlink(tmp.name)
            flash(f"Імпорт SQL завершено: додано {res['imported']}, пропущено дублікатів {res['skipped_duplicates']}.", "ok")
        except Exception as exc:
            flash(f"Помилка імпорту SQL: {exc}", "error")
        return redirect(url_for("ui_analytics"))

    return app

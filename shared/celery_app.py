from __future__ import annotations
import os
from datetime import date
from celery import Celery
from celery.schedules import crontab

BROKER_URL = os.getenv("RABBITMQ_URL", "amqp://guest:guest@rabbitmq:5672//")

celery_app = Celery("personal_accounting", broker=BROKER_URL)
celery_app.conf.update(
    timezone="Europe/Kyiv",
    enable_utc=True,
    task_serializer="json",
    accept_content=["json"],
    beat_schedule={
        "run-due-recurring-every-morning": {
            "task": "shared.celery_app.run_scheduled_recurring_task",
            "schedule": crontab(hour=8, minute=0),
        }
    },
)


def _build_services():
    from shared.db.connection import DatabaseManager
    from shared.security.auth import AuthManager
    from services.accounts_service.service import AccountsService
    from services.operations_service.service import OperationsService
    from services.receipts_worker.parser import ReceiptParserWorker

    db = DatabaseManager()
    auth = AuthManager(os.getenv("JWT_SECRET_KEY", "kpi-dev-secret-key"))
    acc_svc = AccountsService(db, auth)
    ops_svc = OperationsService(db, acc_svc)
    ocr_svc = ReceiptParserWorker(db)
    return db, acc_svc, ops_svc, ocr_svc


@celery_app.task(name="shared.celery_app.process_receipt_ocr_task")
def process_receipt_ocr_task(file_path: str, raw_text: str = "") -> dict:
    db, _, _, ocr_svc = _build_services()
    try:
        text_val = raw_text.strip() if raw_text.strip() else ocr_svc.extract_text_from_file(file_path)
        scan = ocr_svc.save_scan(file_path, text_val)
        return {"scan_id": scan.id, "merchant": scan.merchant, "total_sum": str(scan.total_sum)}
    finally:
        db.close()


@celery_app.task(name="shared.celery_app.run_scheduled_recurring_task")
def run_scheduled_recurring_task() -> dict:
    db, _, ops_svc, _ = _build_services()
    try:
        created = ops_svc.run_due_recurring(today=date.today())
        return {"created_count": len(created), "ids": [t.id for t in created]}
    finally:
        db.close()

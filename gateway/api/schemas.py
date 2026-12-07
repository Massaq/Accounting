from __future__ import annotations
from decimal import Decimal
from marshmallow import Schema, fields, validate


class HealthResponseSchema(Schema):
    status = fields.String(required=True)
    database = fields.String(required=True)
    orm = fields.String(required=True)


class LoginSchema(Schema):
    username = fields.String(required=True, validate=validate.Length(min=1, max=100))
    password = fields.String(required=True, validate=validate.Length(min=1, max=128))


class RegisterSchema(Schema):
    full_name = fields.String(required=True, validate=validate.Length(min=2, max=120))
    username = fields.String(required=True, validate=validate.Length(min=3, max=100))
    password = fields.String(required=True, validate=validate.Length(min=6, max=128))
    role = fields.String(load_default="family_member", validate=validate.OneOf(["family_admin", "family_member"]))


class TokenResponseSchema(Schema):
    access_token = fields.String(required=True)
    token_type = fields.String(dump_default="Bearer")


class UserResponseSchema(Schema):
    id = fields.Integer(required=True)
    family_id = fields.Integer(allow_none=True)
    full_name = fields.String(required=True)
    username = fields.String(required=True)
    role = fields.String(required=True)


class FamilyMemberAddSchema(Schema):
    user_id = fields.Integer(required=True, validate=validate.Range(min=1))


class AccountCreateSchema(Schema):
    name = fields.String(required=True, validate=validate.Length(min=1, max=100))
    account_type = fields.String(required=True, validate=validate.OneOf(["cash", "card", "deposit", "credit"]))
    currency = fields.String(load_default="UAH", validate=validate.OneOf(["UAH", "USD", "EUR"]))
    balance = fields.Decimal(as_string=True, places=2, load_default=Decimal("0.00"))
    interest_rate = fields.Decimal(as_string=True, places=2, load_default=Decimal("0.00"))
    term_months = fields.Integer(load_default=0, validate=validate.Range(min=0, max=600))
    capitalization = fields.Boolean(load_default=False)


class AccountRenameSchema(Schema):
    name = fields.String(required=True, validate=validate.Length(min=1, max=100))


class AccountStateSchema(Schema):
    action = fields.String(required=True, validate=validate.OneOf(["freeze", "unfreeze", "close"]))


class AccountResponseSchema(Schema):
    id = fields.Integer(required=True)
    user_id = fields.Integer(required=True)
    name = fields.String(required=True)
    account_type = fields.String(required=True)
    currency = fields.String(required=True)
    balance = fields.Decimal(as_string=True, places=2, required=True)
    state = fields.String(required=True)
    interest_rate = fields.Decimal(as_string=True, places=2)
    term_months = fields.Integer()
    capitalization = fields.Boolean()


class CategoryCreateSchema(Schema):
    name = fields.String(required=True, validate=validate.Length(min=1, max=100))
    category_type = fields.String(required=True, validate=validate.OneOf(["income", "expense"]))
    parent_id = fields.Integer(allow_none=True, load_default=None)


class CategoryResponseSchema(Schema):
    id = fields.Integer(required=True)
    parent_id = fields.Integer(allow_none=True)
    name = fields.String(required=True)
    category_type = fields.String(required=True)
    depth = fields.Integer(dump_default=0)
    full_path = fields.String(dump_default="")


class TransactionQuerySchema(Schema):
    account_id = fields.Integer(load_default=None)
    category_id = fields.Integer(load_default=None)
    date_from = fields.String(load_default=None)
    date_to = fields.String(load_default=None)
    min_amount = fields.Decimal(as_string=True, places=2, load_default=None)
    q = fields.String(load_default=None)
    limit = fields.Integer(load_default=50, validate=validate.Range(min=1, max=500))


class TransactionCreateSchema(Schema):
    account_id = fields.Integer(required=True, validate=validate.Range(min=1))
    category_id = fields.Integer(allow_none=True, load_default=None)
    tx_type = fields.String(required=True, validate=validate.OneOf(["income", "expense"]))
    amount = fields.Decimal(as_string=True, places=2, required=True)
    description = fields.String(load_default="", validate=validate.Length(max=255))


class TransferCreateSchema(Schema):
    from_account_id = fields.Integer(required=True, validate=validate.Range(min=1))
    to_account_id = fields.Integer(required=True, validate=validate.Range(min=1))
    amount = fields.Decimal(as_string=True, places=2, required=True)
    commission_pct = fields.Decimal(as_string=True, places=2, load_default=Decimal("0.00"))
    fixed_fee = fields.Decimal(as_string=True, places=2, load_default=Decimal("0.00"))
    description = fields.String(load_default="Переказ між рахунками", validate=validate.Length(max=255))


class TransactionUpdateSchema(Schema):
    description = fields.String(required=True, validate=validate.Length(min=1, max=255))


class TransactionResponseSchema(Schema):
    id = fields.Integer(required=True)
    account_id = fields.Integer(required=True)
    category_id = fields.Integer(allow_none=True)
    tx_type = fields.String(required=True)
    amount = fields.String(required=True)
    commission = fields.String(dump_default="0.00")
    tx_date = fields.String()
    description = fields.String()
    account_name = fields.String()
    currency = fields.String()
    category_name = fields.String()


class FundCreateSchema(Schema):
    name = fields.String(required=True, validate=validate.Length(min=1, max=100))
    target_amount = fields.Decimal(as_string=True, places=2, required=True)
    deadline = fields.Date(allow_none=True, load_default=None)


class FundContributeSchema(Schema):
    account_id = fields.Integer(required=True, validate=validate.Range(min=1))
    amount = fields.Decimal(as_string=True, places=2, required=True)
    direction = fields.String(load_default="deposit", validate=validate.OneOf(["deposit", "withdraw"]))


class FundResponseSchema(Schema):
    id = fields.Integer(required=True)
    family_id = fields.Integer(required=True)
    name = fields.String(required=True)
    target_amount = fields.Decimal(as_string=True, places=2, required=True)
    current_amount = fields.Decimal(as_string=True, places=2, required=True)
    deadline = fields.Date(allow_none=True)
    state = fields.String(required=True)
    progress_percent = fields.Float()


class InterestReconcileSchema(Schema):
    account_id = fields.Integer(required=True, validate=validate.Range(min=1))
    period_month = fields.String(required=True, validate=validate.Regexp(r"^\d{4}-\d{2}$"))
    days = fields.Integer(load_default=30, validate=validate.Range(min=1, max=366))
    bank_amount = fields.Decimal(as_string=True, places=2, required=True)


class InterestAccrualResponseSchema(Schema):
    id = fields.Integer(required=True)
    account_id = fields.Integer(required=True)
    period_month = fields.String(required=True)
    days = fields.Integer(required=True)
    calculated_amount = fields.Decimal(as_string=True, places=2, required=True)
    bank_amount = fields.Decimal(as_string=True, places=2, required=True)
    discrepancy = fields.Decimal(as_string=True, places=2, required=True)
    is_discrepant = fields.Boolean(required=True)


class AnalyticsQuerySchema(Schema):
    date_from = fields.String(data_key="from", load_default="2026-01-01")
    date_to = fields.String(data_key="to", load_default="2026-12-31T23:59:59")


class AnalyticsCategoryItemSchema(Schema):
    category = fields.String(required=True)
    tx_type = fields.String(required=True)
    tx_count = fields.Integer(required=True)
    total = fields.Decimal(as_string=True, places=2, required=True)


class ReceiptUploadResponseSchema(Schema):
    status = fields.String(required=True)
    task_id = fields.String(allow_none=True)
    scan_id = fields.Integer(allow_none=True)
    file_path = fields.String(allow_none=True)
    total_sum = fields.String(allow_none=True)


class MessageResponseSchema(Schema):
    message = fields.String(required=True)

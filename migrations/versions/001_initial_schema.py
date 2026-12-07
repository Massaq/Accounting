"""Initial 3NF schema for Personal Accounting

Revision ID: 001_initial
Revises:
Create Date: 2026-12-06 12:00:00
"""
from __future__ import annotations
from datetime import datetime
from decimal import Decimal

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    json_type = sa.JSON().with_variant(JSONB(), "postgresql")

    op.create_table(
        "families",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )

    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("family_id", sa.Integer(), sa.ForeignKey("families.id", ondelete="SET NULL"), nullable=True),
        sa.Column("full_name", sa.String(120), nullable=False),
        sa.Column("username", sa.String(100), nullable=False, unique=True),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("role", sa.String(20), nullable=False, server_default="family_member"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )

    op.create_table(
        "categories",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("parent_id", sa.Integer(), sa.ForeignKey("categories.id", ondelete="CASCADE"), nullable=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("category_type", sa.String(20), nullable=False),
        sa.CheckConstraint("category_type IN ('income', 'expense')", name="ck_categories_type"),
    )

    op.create_table(
        "accounts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("account_type", sa.String(20), nullable=False),
        sa.Column("balance", sa.Numeric(14, 2), nullable=False, server_default="0.00"),
        sa.Column("currency", sa.String(10), nullable=False, server_default="UAH"),
        sa.Column("state", sa.String(20), nullable=False, server_default="active"),
        sa.Column("interest_rate", sa.Numeric(6, 2), nullable=False, server_default="0.00"),
        sa.Column("term_months", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("capitalization", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.CheckConstraint("account_type IN ('cash', 'card', 'deposit', 'credit')", name="ck_accounts_type"),
        sa.CheckConstraint("state IN ('active', 'frozen', 'closed')", name="ck_accounts_state"),
    )
    op.create_index("idx_accounts_user", "accounts", ["user_id"])

    op.create_table(
        "recurring_templates",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("category_id", sa.Integer(), sa.ForeignKey("categories.id"), nullable=False),
        sa.Column("tx_type", sa.String(20), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("currency", sa.String(10), nullable=False, server_default="UAH"),
        sa.Column("description", sa.String(255), nullable=False, server_default=""),
        sa.Column("periodicity", sa.String(20), nullable=False),
        sa.Column("next_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.CheckConstraint("tx_type IN ('income', 'expense')", name="ck_recurring_tx_type"),
        sa.CheckConstraint("periodicity IN ('daily', 'weekly', 'monthly', 'yearly')", name="ck_recurring_periodicity"),
    )

    op.create_table(
        "transactions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("category_id", sa.Integer(), sa.ForeignKey("categories.id"), nullable=True),
        sa.Column("transfer_account_id", sa.Integer(), sa.ForeignKey("accounts.id"), nullable=True),
        sa.Column("template_id", sa.Integer(), sa.ForeignKey("recurring_templates.id", ondelete="SET NULL"), nullable=True),
        sa.Column("tx_type", sa.String(20), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("commission", sa.Numeric(14, 2), nullable=False, server_default="0.00"),
        sa.Column("tx_date", sa.DateTime(), nullable=False),
        sa.Column("description", sa.String(255), nullable=False, server_default=""),
        sa.CheckConstraint("tx_type IN ('income', 'expense', 'transfer')", name="ck_transactions_type"),
    )
    op.create_index("idx_transactions_acc_date", "transactions", ["account_id", "tx_date"])
    op.create_index("idx_transactions_cat_date", "transactions", ["category_id", "tx_date"])

    op.create_table(
        "receipt_scans",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("transaction_id", sa.Integer(), sa.ForeignKey("transactions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("file_path", sa.String(255), nullable=False),
        sa.Column("merchant", sa.String(120), nullable=False, server_default=""),
        sa.Column("total_sum", sa.Numeric(14, 2), nullable=False, server_default="0.00"),
        sa.Column("raw_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("parsed_data", json_type, nullable=False),
    )

    op.create_table(
        "shared_funds",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("family_id", sa.Integer(), sa.ForeignKey("families.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("target_amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("current_amount", sa.Numeric(14, 2), nullable=False, server_default="0.00"),
        sa.Column("deadline", sa.Date(), nullable=True),
        sa.Column("state", sa.String(20), nullable=False, server_default="accumulating"),
        sa.CheckConstraint("state IN ('accumulating', 'goal_reached', 'closed')", name="ck_shared_funds_state"),
    )

    op.create_table(
        "fund_contributions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("fund_id", sa.Integer(), sa.ForeignKey("shared_funds.id", ondelete="CASCADE"), nullable=False),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("direction", sa.String(20), nullable=False, server_default="deposit"),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("contribution_date", sa.DateTime(), nullable=False),
        sa.CheckConstraint("direction IN ('deposit', 'withdraw')", name="ck_fund_contrib_dir"),
    )
    op.create_index("idx_fund_contrib_fund", "fund_contributions", ["fund_id"])

    op.create_table(
        "interest_accruals",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("period_month", sa.String(7), nullable=False),
        sa.Column("days", sa.Integer(), nullable=False, server_default="30"),
        sa.Column("calculated_amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("bank_amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("discrepancy", sa.Numeric(14, 2), nullable=False, server_default="0.00"),
        sa.Column("is_discrepant", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index("idx_interest_acc_period", "interest_accruals", ["account_id", "period_month"])

    rates_tbl = op.create_table(
        "exchange_rates",
        sa.Column("currency", sa.String(10), primary_key=True),
        sa.Column("rate_to_uah", sa.Numeric(14, 4), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )

    now = datetime(2026, 12, 1, 0, 0, 0)
    op.bulk_insert(
        rates_tbl,
        [
            {"currency": "UAH", "rate_to_uah": Decimal("1.0000"), "updated_at": now},
            {"currency": "USD", "rate_to_uah": Decimal("41.5000"), "updated_at": now},
            {"currency": "EUR", "rate_to_uah": Decimal("44.2000"), "updated_at": now},
        ],
    )


def downgrade() -> None:
    op.drop_table("exchange_rates")
    op.drop_index("idx_interest_acc_period", table_name="interest_accruals")
    op.drop_table("interest_accruals")
    op.drop_index("idx_fund_contrib_fund", table_name="fund_contributions")
    op.drop_table("fund_contributions")
    op.drop_table("shared_funds")
    op.drop_table("receipt_scans")
    op.drop_index("idx_transactions_cat_date", table_name="transactions")
    op.drop_index("idx_transactions_acc_date", table_name="transactions")
    op.drop_table("transactions")
    op.drop_table("recurring_templates")
    op.drop_index("idx_accounts_user", table_name="accounts")
    op.drop_table("accounts")
    op.drop_table("categories")
    op.drop_table("users")
    op.drop_table("families")

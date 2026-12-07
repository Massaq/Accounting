from __future__ import annotations
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


JSONVariant = JSON().with_variant(JSONB(), "postgresql")


class Base(DeclarativeBase):
    """Базовий клас декларативних моделей SQLAlchemy 2.x."""
    pass


class FamilyORM(Base):
    __tablename__ = "families"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now)

    users: Mapped[List["UserORM"]] = relationship(back_populates="family")
    shared_funds: Mapped[List["SharedFundORM"]] = relationship(back_populates="family", cascade="all, delete-orphan")


class UserORM(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    family_id: Mapped[Optional[int]] = mapped_column(ForeignKey("families.id", ondelete="SET NULL"), nullable=True)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    username: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="family_member")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now)

    family: Mapped[Optional["FamilyORM"]] = relationship(back_populates="users")
    accounts: Mapped[List["AccountORM"]] = relationship(back_populates="user", cascade="all, delete-orphan")


class CategoryORM(Base):
    __tablename__ = "categories"
    __table_args__ = (
        CheckConstraint("category_type IN ('income', 'expense')", name="ck_categories_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    parent_id: Mapped[Optional[int]] = mapped_column(ForeignKey("categories.id", ondelete="CASCADE"), nullable=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    category_type: Mapped[str] = mapped_column(String(20), nullable=False)


class AccountORM(Base):
    __tablename__ = "accounts"
    __table_args__ = (
        CheckConstraint("account_type IN ('cash', 'card', 'deposit', 'credit')", name="ck_accounts_type"),
        CheckConstraint("state IN ('active', 'frozen', 'closed')", name="ck_accounts_state"),
        Index("idx_accounts_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    account_type: Mapped[str] = mapped_column(String(20), nullable=False)
    balance: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    currency: Mapped[str] = mapped_column(String(10), nullable=False, default="UAH")
    state: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    interest_rate: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False, default=Decimal("0.00"))
    term_months: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    capitalization: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    user: Mapped["UserORM"] = relationship(back_populates="accounts")


class RecurringTemplateORM(Base):
    __tablename__ = "recurring_templates"
    __table_args__ = (
        CheckConstraint("tx_type IN ('income', 'expense')", name="ck_recurring_tx_type"),
        CheckConstraint("periodicity IN ('daily', 'weekly', 'monthly', 'yearly')", name="ck_recurring_periodicity"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id"), nullable=False)
    tx_type: Mapped[str] = mapped_column(String(20), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(10), nullable=False, default="UAH")
    description: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    periodicity: Mapped[str] = mapped_column(String(20), nullable=False)
    next_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class TransactionORM(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        CheckConstraint("tx_type IN ('income', 'expense', 'transfer')", name="ck_transactions_type"),
        Index("idx_transactions_acc_date", "account_id", "tx_date"),
        Index("idx_transactions_cat_date", "category_id", "tx_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False)
    category_id: Mapped[Optional[int]] = mapped_column(ForeignKey("categories.id"), nullable=True)
    transfer_account_id: Mapped[Optional[int]] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    template_id: Mapped[Optional[int]] = mapped_column(ForeignKey("recurring_templates.id", ondelete="SET NULL"), nullable=True)
    tx_type: Mapped[str] = mapped_column(String(20), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    commission: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    tx_date: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now)
    description: Mapped[str] = mapped_column(String(255), nullable=False, default="")


class ReceiptScanORM(Base):
    __tablename__ = "receipt_scans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    transaction_id: Mapped[Optional[int]] = mapped_column(ForeignKey("transactions.id", ondelete="SET NULL"), nullable=True)
    file_path: Mapped[str] = mapped_column(String(255), nullable=False)
    merchant: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    total_sum: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    raw_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    parsed_data: Mapped[Dict[str, Any]] = mapped_column(JSONVariant, nullable=False, default=dict)


class SharedFundORM(Base):
    __tablename__ = "shared_funds"
    __table_args__ = (
        CheckConstraint("state IN ('accumulating', 'goal_reached', 'closed')", name="ck_shared_funds_state"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    family_id: Mapped[int] = mapped_column(ForeignKey("families.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    target_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    current_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    deadline: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    state: Mapped[str] = mapped_column(String(20), nullable=False, default="accumulating")

    family: Mapped["FamilyORM"] = relationship(back_populates="shared_funds")


class FundContributionORM(Base):
    __tablename__ = "fund_contributions"
    __table_args__ = (
        CheckConstraint("direction IN ('deposit', 'withdraw')", name="ck_fund_contrib_dir"),
        Index("idx_fund_contrib_fund", "fund_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    fund_id: Mapped[int] = mapped_column(ForeignKey("shared_funds.id", ondelete="CASCADE"), nullable=False)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    direction: Mapped[str] = mapped_column(String(20), nullable=False, default="deposit")
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    contribution_date: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now)


class InterestAccrualORM(Base):
    __tablename__ = "interest_accruals"
    __table_args__ = (
        Index("idx_interest_acc_period", "account_id", "period_month"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False)
    period_month: Mapped[str] = mapped_column(String(7), nullable=False)
    days: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    calculated_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    bank_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    discrepancy: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    is_discrepant: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class ExchangeRateORM(Base):
    __tablename__ = "exchange_rates"

    currency: Mapped[str] = mapped_column(String(10), primary_key=True)
    rate_to_uah: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now)

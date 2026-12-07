from __future__ import annotations
import copy
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional


@dataclass
class User:
    id: Optional[int]
    family_id: Optional[int]
    full_name: str
    username: str
    role: str = "family_member"


@dataclass
class Category:
    id: Optional[int]
    name: str
    category_type: str  # 'income' або 'expense'
    parent_id: Optional[int] = None


@dataclass
class Account:
    id: Optional[int]
    user_id: int
    name: str
    account_type: str  # 'cash', 'card', 'deposit', 'credit'
    currency: str = "UAH"
    balance: Decimal = Decimal("0.00")
    state: str = "active"  # 'active', 'frozen', 'closed'
    interest_rate: Decimal = Decimal("0.00")
    term_months: int = 0
    capitalization: bool = False


@dataclass
class RecurringTemplate:
    """Шаблон періодичної операції з підтримкою патерну Prototype (глибоке клонування)."""
    id: Optional[int]
    account_id: int
    category_id: int
    tx_type: str
    amount: Decimal
    currency: str
    description: str
    periodicity: str  # 'daily', 'weekly', 'monthly', 'yearly'
    next_date: date
    end_date: Optional[date] = None
    is_active: bool = True
    tags: List[str] = field(default_factory=list)

    def clone(self) -> RecurringTemplate:
        cloned = copy.deepcopy(self)
        cloned.id = None
        return cloned


@dataclass
class Transaction:
    id: Optional[int]
    account_id: int
    category_id: Optional[int]
    tx_type: str  # 'income', 'expense', 'transfer'
    amount: Decimal
    commission: Decimal = Decimal("0.00")
    tx_date: datetime = field(default_factory=datetime.now)
    description: str = ""
    transfer_account_id: Optional[int] = None
    template_id: Optional[int] = None


@dataclass
class ReceiptScan:
    id: Optional[int]
    transaction_id: Optional[int]
    file_path: str
    merchant: str
    total_sum: Decimal
    raw_text: str
    parsed_data: Dict[str, Any] = field(default_factory=dict)


@dataclass
class SharedFund:
    id: Optional[int]
    family_id: int
    name: str
    target_amount: Decimal
    current_amount: Decimal = Decimal("0.00")
    deadline: Optional[date] = None
    state: str = "accumulating"

    @property
    def progress_percent(self) -> float:
        if self.target_amount <= 0:
            return 0.0
        return min(round(float((self.current_amount / self.target_amount) * Decimal("100")), 1), 100.0)


@dataclass
class InterestAccrual:
    id: Optional[int]
    account_id: int
    period_month: str
    days: int
    calculated_amount: Decimal
    bank_amount: Decimal
    discrepancy: Decimal
    is_discrepant: bool

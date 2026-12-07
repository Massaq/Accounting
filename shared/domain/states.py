from __future__ import annotations
from abc import ABC, abstractmethod
from decimal import Decimal
from typing import Dict, Type
from shared.domain.models import Account


class IAccountState(ABC):
    """Інтерфейс станів життєвого циклу фінансового рахунку (патерн State)."""

    @property
    @abstractmethod
    def code(self) -> str:
        pass

    @abstractmethod
    def apply_deposit(self, account: Account, amount: Decimal) -> Decimal:
        pass

    @abstractmethod
    def apply_withdraw(self, account: Account, amount: Decimal) -> Decimal:
        pass

    @abstractmethod
    def freeze(self, account: Account) -> str:
        pass

    @abstractmethod
    def unfreeze(self, account: Account) -> str:
        pass

    @abstractmethod
    def close(self, account: Account) -> str:
        pass


class ActiveAccountState(IAccountState):
    @property
    def code(self) -> str:
        return "active"

    def apply_deposit(self, account: Account, amount: Decimal) -> Decimal:
        if amount <= 0:
            raise ValueError("Сума поповнення має бути більшою за нуль.")
        account.balance = (account.balance + amount).quantize(Decimal("0.01"))
        return account.balance

    def apply_withdraw(self, account: Account, amount: Decimal) -> Decimal:
        if amount <= 0:
            raise ValueError("Сума списання має бути більшою за нуль.")
        if account.account_type != "credit" and account.balance < amount:
            raise ValueError("Недостатньо коштів на рахунку.")
        account.balance = (account.balance - amount).quantize(Decimal("0.01"))
        return account.balance

    def freeze(self, account: Account) -> str:
        account.state = "frozen"
        return account.state

    def unfreeze(self, account: Account) -> str:
        raise RuntimeError("Рахунок уже перебуває в активному стані.")

    def close(self, account: Account) -> str:
        if account.balance != Decimal("0.00"):
            raise RuntimeError("Закрити можна лише рахунок із нульовим балансом.")
        account.state = "closed"
        return account.state


class FrozenAccountState(IAccountState):
    @property
    def code(self) -> str:
        return "frozen"

    def apply_deposit(self, account: Account, amount: Decimal) -> Decimal:
        raise RuntimeError(f"Рахунок '{account.name}' заморожено; поповнення заблоковано.")

    def apply_withdraw(self, account: Account, amount: Decimal) -> Decimal:
        raise RuntimeError(f"Рахунок '{account.name}' заморожено; списання заблоковано.")

    def freeze(self, account: Account) -> str:
        raise RuntimeError("Рахунок уже заморожено.")

    def unfreeze(self, account: Account) -> str:
        account.state = "active"
        return account.state

    def close(self, account: Account) -> str:
        if account.balance != Decimal("0.00"):
            raise RuntimeError("Для закриття замороженого рахунку баланс має бути 0.00.")
        account.state = "closed"
        return account.state


class ClosedAccountState(IAccountState):
    @property
    def code(self) -> str:
        return "closed"

    def _deny(self, action: str) -> None:
        raise RuntimeError(f"Операція '{action}' неможлива: рахунок остаточно закрито.")

    def apply_deposit(self, account: Account, amount: Decimal) -> Decimal:
        self._deny("поповнення")
        return account.balance

    def apply_withdraw(self, account: Account, amount: Decimal) -> Decimal:
        self._deny("списання")
        return account.balance

    def freeze(self, account: Account) -> str:
        self._deny("заморожування")
        return account.state

    def unfreeze(self, account: Account) -> str:
        self._deny("розморожування")
        return account.state

    def close(self, account: Account) -> str:
        self._deny("повторне закриття")
        return account.state


_STATE_MAP: Dict[str, Type[IAccountState]] = {
    "active": ActiveAccountState,
    "frozen": FrozenAccountState,
    "closed": ClosedAccountState,
}


def resolve_account_state(state_code: str) -> IAccountState:
    if state_code not in _STATE_MAP:
        raise ValueError(f"Невідомий стан рахунку: {state_code}")
    return _STATE_MAP[state_code]()

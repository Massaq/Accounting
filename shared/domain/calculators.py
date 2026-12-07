from __future__ import annotations
from abc import ABC, abstractmethod
from decimal import Decimal, ROUND_HALF_UP


class IAmountCalculator(ABC):
    """Базовий інтерфейс обчислення підсумкової суми операції (патерн Decorator)."""

    @abstractmethod
    def calculate(self) -> Decimal:
        pass

    @abstractmethod
    def commission_amount(self) -> Decimal:
        pass


class BaseAmountCalculator(IAmountCalculator):
    def __init__(self, base_amount: Decimal) -> None:
        if base_amount <= 0:
            raise ValueError("Базова сума має бути додатною.")
        self._base = base_amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    def calculate(self) -> Decimal:
        return self._base

    def commission_amount(self) -> Decimal:
        return Decimal("0.00")


class AmountDecorator(IAmountCalculator, ABC):
    def __init__(self, wrapped: IAmountCalculator) -> None:
        self._wrapped = wrapped

    def commission_amount(self) -> Decimal:
        return self._wrapped.commission_amount()


class BankCommissionDecorator(AmountDecorator):
    """Динамічно додає відсоткову та/або фіксовану комісію банку."""

    def __init__(
        self,
        wrapped: IAmountCalculator,
        percent_rate: Decimal = Decimal("0.00"),
        fixed_fee: Decimal = Decimal("0.00"),
    ) -> None:
        super().__init__(wrapped)
        self._percent = percent_rate
        self._fixed = fixed_fee

    def _fee(self) -> Decimal:
        base_val = self._wrapped.calculate()
        pct_fee = (base_val * self._percent / Decimal("100")).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        return (pct_fee + self._fixed).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    def calculate(self) -> Decimal:
        return (self._wrapped.calculate() + self._fee()).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

    def commission_amount(self) -> Decimal:
        return (self._wrapped.commission_amount() + self._fee()).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )


class CurrencyConversionDecorator(AmountDecorator):
    """Динамічно конвертує суму за заданим обмінним курсом."""

    def __init__(self, wrapped: IAmountCalculator, exchange_rate: Decimal) -> None:
        super().__init__(wrapped)
        if exchange_rate <= 0:
            raise ValueError("Курс валюти має бути додатним.")
        self._rate = exchange_rate

    def calculate(self) -> Decimal:
        return (self._wrapped.calculate() * self._rate).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

    def commission_amount(self) -> Decimal:
        return (self._wrapped.commission_amount() * self._rate).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

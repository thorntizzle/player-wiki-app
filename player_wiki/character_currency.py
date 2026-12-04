"""Parse the Currency intent shared by Character browser and JSON writes."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .xianxia_character_model import XIANXIA_CURRENCY_KEYS


DND_CURRENCY_KEYS = ("cp", "sp", "ep", "gp", "pp")
CURRENCY_FIELDS = (*DND_CURRENCY_KEYS, *XIANXIA_CURRENCY_KEYS)


@dataclass(frozen=True)
class CurrencyDelta:
    denomination: str
    amount: int


def currency_values(payload: Mapping[str, Any]) -> dict[str, Any]:
    return {key: payload[key] for key in CURRENCY_FIELDS if key in payload}


def parse_currency_intent(
    values: Mapping[str, Any], delta: Any, *, denominations: tuple[str, ...],
) -> dict[str, int] | CurrencyDelta:
    supplied = {
        key: value for key, value in values.items()
        if value is not None and (type(value) is not str or value.strip())
    }
    if any(key not in denominations for key in supplied):
        raise ValueError("Choose a denomination supported by this sheet.")
    if delta is not None and type(delta) is not str:
        raise ValueError("Invalid currency adjustment.")
    if delta and delta.strip():
        if supplied:
            raise ValueError("Submit absolute currency values or one adjustment.")
        denomination, sep, amount = delta.partition(":")
        denomination = denomination.strip().lower()
        if not sep or denomination not in denominations:
            raise ValueError("Invalid currency adjustment.")
        try:
            change = int(amount)
        except ValueError as exc:
            raise ValueError("Invalid currency adjustment.") from exc
        if not change:
            raise ValueError("Supply a nonzero currency adjustment.")
        return CurrencyDelta(denomination, change)
    if not supplied:
        raise ValueError("Supply a currency value or adjustment.")

    amounts = {}
    for key, value in supplied.items():
        if type(value) in (int, str) or (type(value) is float and value.is_integer()):
            try:
                amounts[key] = int(value)
                continue
            except ValueError as exc:
                raise ValueError(f"Currency '{key}' requires a whole number.") from exc
        raise ValueError(f"Currency '{key}' requires a whole number.")
    return amounts

"""Exchange sessions and effective-dated contract reference data."""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Iterable
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
logger = logging.getLogger(__name__)
DATA_DIR = Path(__file__).parent / "data"


class DataUnavailableError(RuntimeError):
    """Raised when exchange facts are absent or unverified in strict mode."""


class ExchangeCalendar:
    def __init__(
        self,
        *,
        data_dir: Path | str = DATA_DIR,
        strict: bool = False,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.strict = strict
        self.data_verification = "VERIFIED"

    def _read_document(self, path: Path, label: str) -> dict[str, Any]:
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise DataUnavailableError(f"{label} data is unavailable: {path.name}.") from exc
        except (OSError, json.JSONDecodeError) as exc:
            raise DataUnavailableError(f"Unable to read {label} data {path.name}: {exc}") from exc
        if not isinstance(document, dict) or document.get("schema_version") != 1:
            raise DataUnavailableError(f"{label} data {path.name} has an unsupported schema.")
        return document

    def _verify(self, record: dict[str, Any], label: str) -> None:
        if record.get("needs_verification") is not True:
            return
        message = f"{label} data needs verification against its named source."
        self.data_verification = "UNVERIFIED"
        if self.strict:
            raise DataUnavailableError(message)
        logger.warning(message)

    def validate_reference_data(self, *, strict: bool = True) -> dict[str, Any]:
        """Check every reference document's verification flags before runtime use."""
        unverified: list[str] = []
        documents = sorted(self.data_dir.glob("*.json"))
        for path in documents:
            document = self._read_document(path, "market reference")
            stack: list[tuple[dict[str, Any], str]] = [(document, path.name)]
            while stack:
                record, label = stack.pop()
                verified_flag = record.get("needs_verification")
                if not isinstance(verified_flag, bool):
                    raise DataUnavailableError(
                        f"{label} must explicitly declare needs_verification."
                    )
                if verified_flag:
                    unverified.append(label)
                for key, value in record.items():
                    if isinstance(value, dict):
                        stack.append((value, f"{label}.{key}"))
                    elif isinstance(value, list):
                        stack.extend(
                            (item, f"{label}.{key}[{index}]")
                            for index, item in enumerate(value)
                            if isinstance(item, dict)
                        )
        self.data_verification = "UNVERIFIED" if unverified else "VERIFIED"
        if strict and unverified:
            raise DataUnavailableError(
                "Market reference data needs verification: "
                + ", ".join(sorted(unverified))
            )
        if unverified:
            logger.warning(
                "Market reference data needs verification: %s",
                ", ".join(sorted(unverified)),
            )
        return {
            "status": self.data_verification,
            "documents": [path.name for path in documents],
            "unverified_records": sorted(unverified),
        }

    def _holiday_document(self, exchange: str, year: int) -> dict[str, Any]:
        normalized = exchange.upper()
        if normalized not in {"NSE", "BSE"}:
            raise DataUnavailableError(f"Calendar data is not configured for {normalized}.")
        document = self._read_document(
            self.data_dir / f"{normalized.lower()}_holidays_{year}.json",
            f"{normalized} calendar",
        )
        if document.get("exchange") != normalized or document.get("year") != year:
            raise DataUnavailableError("Holiday data exchange/year does not match the request.")
        if not isinstance(document.get("weekend_days"), list):
            raise DataUnavailableError("Holiday data must contain weekend_days.")
        if not isinstance(document.get("holidays"), list) or not isinstance(
            document.get("special_sessions"), list
        ):
            raise DataUnavailableError("Holiday data must contain holidays and special_sessions lists.")
        self._verify(document, f"{normalized} calendar")
        return document

    @staticmethod
    def _date_records(document: dict[str, Any], key: str) -> dict[date, dict[str, Any]]:
        result: dict[date, dict[str, Any]] = {}
        for item in document[key]:
            if not isinstance(item, dict):
                raise DataUnavailableError(f"{key} entries must be objects.")
            try:
                record_date = date.fromisoformat(item["date"])
            except (KeyError, TypeError, ValueError) as exc:
                raise DataUnavailableError(f"{key} contains an invalid date.") from exc
            if record_date in result:
                raise DataUnavailableError(f"{key} contains duplicate date {record_date}.")
            result[record_date] = item
        return result

    def is_trading_day(self, day: date, exchange: str) -> bool:
        document = self._holiday_document(exchange, day.year)
        specials = self._date_records(document, "special_sessions")
        holidays = self._date_records(document, "holidays")
        special = specials.get(day)
        holiday = holidays.get(day)
        if special is not None:
            self._verify(special, f"{exchange} special session {day}")
            return True
        if holiday is not None:
            self._verify(holiday, f"{exchange} holiday {day}")
            return False
        weekend_days = document["weekend_days"]
        if any(type(value) is not int or not 0 <= value <= 6 for value in weekend_days):
            raise DataUnavailableError("weekend_days must contain weekday numbers from 0 to 6.")
        return day.weekday() not in weekend_days

    @staticmethod
    def _parse_session_time(value: Any, label: str) -> time:
        try:
            parsed = time.fromisoformat(str(value))
        except ValueError as exc:
            raise DataUnavailableError(f"{label} must use a valid local HH:MM time.") from exc
        if parsed.tzinfo is not None:
            raise DataUnavailableError(f"{label} must be an exchange-local time without a timezone.")
        return parsed

    def session_hours(self, day: date, exchange: str) -> tuple[time, time] | None:
        document = self._holiday_document(exchange, day.year)
        specials = self._date_records(document, "special_sessions")
        holidays = self._date_records(document, "holidays")
        special = specials.get(day)
        if special is not None:
            self._verify(special, f"{exchange} special session {day}")
            opening = self._parse_session_time(special.get("open"), "special session open")
            closing = self._parse_session_time(special.get("close"), "special session close")
            if opening >= closing:
                raise DataUnavailableError("Special session open must precede close.")
            return opening, closing
        if day in holidays or day.weekday() in document["weekend_days"]:
            return None
        regular = document.get("regular_session")
        if not isinstance(regular, dict):
            raise DataUnavailableError("Regular session hours are not configured.")
        self._verify(regular, f"{exchange} regular session")
        opening = self._parse_session_time(regular.get("open"), "regular session open")
        closing = self._parse_session_time(regular.get("close"), "regular session close")
        if opening >= closing:
            raise DataUnavailableError("Regular session open must precede close.")
        return opening, closing

    def is_market_open(self, timestamp: datetime, exchange: str) -> bool:
        if timestamp.tzinfo is None or timestamp.utcoffset() is None:
            raise ValueError("timestamp must be timezone-aware.")
        local = timestamp.astimezone(IST)
        hours = self.session_hours(local.date(), exchange)
        return hours is not None and hours[0] <= local.time().replace(tzinfo=None) < hours[1]

    def _shift_trading_day(self, day: date, exchange: str, step: int) -> date:
        candidate = day
        for _ in range(3660):
            candidate += timedelta(days=step)
            if self.is_trading_day(candidate, exchange):
                return candidate
        raise DataUnavailableError("No trading day found within the 10-year search limit.")

    def next_trading_day(self, day: date, exchange: str) -> date:
        return self._shift_trading_day(day, exchange, 1)

    def previous_trading_day(self, day: date, exchange: str) -> date:
        return self._shift_trading_day(day, exchange, -1)

    def _effective_record(
        self,
        filename: str,
        *,
        underlying: str,
        as_of: date,
        label: str,
    ) -> dict[str, Any]:
        document = self._read_document(self.data_dir / filename, label)
        records = document.get("records")
        if not isinstance(records, list):
            raise DataUnavailableError(f"{label} data must contain a records list.")
        matched: list[dict[str, Any]] = []
        for record in records:
            if not isinstance(record, dict):
                raise DataUnavailableError(f"{label} records must be objects.")
            try:
                start = date.fromisoformat(record["effective_from"])
                end = (
                    date.fromisoformat(record["effective_to"])
                    if record.get("effective_to") is not None
                    else None
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise DataUnavailableError(f"{label} record has invalid effective dates.") from exc
            if end is not None and end < start:
                raise DataUnavailableError(f"{label} effective_to precedes effective_from.")
            if (
                str(record.get("underlying", "")).upper() == underlying.upper()
                and as_of >= start
                and (end is None or as_of <= end)
            ):
                matched.append(record)
        if len(matched) != 1:
            raise DataUnavailableError(
                f"No unique {label} record covers {underlying} on {as_of.isoformat()}."
            )
        record = matched[0]
        self._verify(document, label)
        self._verify(record, f"{label} for {underlying}")
        return record

    def lot_size(self, underlying: str, as_of: date) -> int:
        record = self._effective_record(
            "lot_sizes.json",
            underlying=underlying,
            as_of=as_of,
            label="lot size",
        )
        value = record.get("lot_size")
        if type(value) is not int or value <= 0:
            raise DataUnavailableError("Lot size must be a positive integer.")
        return value

    def strike_step(self, underlying: str, as_of: date) -> float:
        record = self._effective_record(
            "strike_steps.json",
            underlying=underlying,
            as_of=as_of,
            label="strike step",
        )
        try:
            value = float(record["strike_step"])
        except (KeyError, TypeError, ValueError) as exc:
            raise DataUnavailableError("Strike step must be a positive finite number.") from exc
        if not math.isfinite(value) or value <= 0:
            raise DataUnavailableError("Strike step must be a positive finite number.")
        return value

    def expiries(self, underlying: str, start: date, end: date) -> list[date]:
        document = self._read_document(self.data_dir / "expiry_rules.json", "expiry")
        records = document.get("records")
        if not isinstance(records, list):
            raise DataUnavailableError("Expiry data must contain a records list.")
        matching = []
        for record in records:
            if not isinstance(record, dict):
                raise DataUnavailableError("Expiry records must be objects.")
            try:
                effective_from = date.fromisoformat(record["effective_from"])
                effective_to = (
                    date.fromisoformat(record["effective_to"])
                    if record.get("effective_to") is not None
                    else None
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise DataUnavailableError("Expiry rule has invalid effective dates.") from exc
            if effective_to is not None and effective_to < effective_from:
                raise DataUnavailableError("Expiry rule effective_to precedes effective_from.")
            if (
                str(record.get("underlying", "")).upper() == underlying.upper()
                and effective_from <= end
                and (effective_to is None or effective_to >= start)
            ):
                matching.append(record)
        if len(matching) != 1:
            raise DataUnavailableError(
                f"No unique expiry rule covers {underlying} between {start} and {end}."
            )
        rule = matching[0]
        self._verify(document, "expiry")
        self._verify(rule, f"expiry rule for {underlying}")
        weekday = rule.get("weekly_weekday")
        if type(weekday) is not int or not 0 <= weekday <= 6:
            raise DataUnavailableError("Expiry weekly_weekday must be 0 through 6.")
        monthly_rule = rule.get("monthly_rule")
        if not isinstance(monthly_rule, dict) or monthly_rule.get("kind") != "last_weekday":
            raise DataUnavailableError("Expiry monthly_rule must define kind=last_weekday.")
        monthly_weekday = monthly_rule.get("weekday")
        if type(monthly_weekday) is not int or not 0 <= monthly_weekday <= 6:
            raise DataUnavailableError("Monthly expiry weekday must be 0 through 6.")

        candidates: set[date] = set()
        cursor = start
        while cursor <= end:
            if cursor.weekday() == weekday:
                candidates.add(cursor)
            cursor += timedelta(days=1)
        month_cursor = date(start.year, start.month, 1)
        while month_cursor <= end:
            month_end = _month_end(month_cursor.year, month_cursor.month)
            while month_end.weekday() != monthly_weekday:
                month_end -= timedelta(days=1)
            if start <= month_end <= end:
                candidates.add(month_end)
            month_cursor = _month_end(month_cursor.year, month_cursor.month) + timedelta(days=1)
        adjusted = {
            candidate
            if self.is_trading_day(candidate, str(rule.get("exchange", "NSE")))
            else self.previous_trading_day(candidate, str(rule.get("exchange", "NSE")))
            for candidate in candidates
        }
        return sorted(day for day in adjusted if start <= day <= end)

    @staticmethod
    def cross_check(
        provider_expiries: Iterable[date],
        calendar_expiries: Iterable[date],
    ) -> dict[str, Any]:
        provider = set(provider_expiries)
        calendar = set(calendar_expiries)
        return {
            "matches": sorted(provider & calendar),
            "provider_only": sorted(provider - calendar),
            "calendar_only": sorted(calendar - provider),
            "has_discrepancies": provider != calendar,
        }


def _month_end(year: int, month: int) -> date:
    if month == 12:
        return date(year, month, 31)
    return date(year, month + 1, 1) - timedelta(days=1)


_DEFAULT_CALENDAR = ExchangeCalendar()


def is_trading_day(day: date, exchange: str) -> bool:
    return _DEFAULT_CALENDAR.is_trading_day(day, exchange)


def session_hours(day: date, exchange: str) -> tuple[time, time] | None:
    return _DEFAULT_CALENDAR.session_hours(day, exchange)


def next_trading_day(day: date, exchange: str) -> date:
    return _DEFAULT_CALENDAR.next_trading_day(day, exchange)


def previous_trading_day(day: date, exchange: str) -> date:
    return _DEFAULT_CALENDAR.previous_trading_day(day, exchange)


def is_market_open(timestamp: datetime, exchange: str) -> bool:
    return _DEFAULT_CALENDAR.is_market_open(timestamp, exchange)


def expiries(underlying: str, start: date, end: date) -> list[date]:
    return _DEFAULT_CALENDAR.expiries(underlying, start, end)


def cross_check(
    provider_expiries: Iterable[date],
    calendar_expiries: Iterable[date],
) -> dict[str, Any]:
    return ExchangeCalendar.cross_check(provider_expiries, calendar_expiries)


def validate_reference_data(
    *,
    strict: bool = True,
    data_dir: Path | str = DATA_DIR,
) -> dict[str, Any]:
    return ExchangeCalendar(data_dir=data_dir).validate_reference_data(strict=strict)


def lot_size(underlying: str, as_of: date) -> int:
    return _DEFAULT_CALENDAR.lot_size(underlying, as_of)


def strike_step(underlying: str, as_of: date) -> float:
    return _DEFAULT_CALENDAR.strike_step(underlying, as_of)

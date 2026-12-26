"""Interactive Brokers statements (Flex Web Service), read daily. The token must never reach a log or an exception."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import logging
import os
import time
from urllib.parse import urlparse
import xml.etree.ElementTree as ET

import requests

log = logging.getLogger(__name__)

BASE_URL = "https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService"
USER_AGENT = "Python/3.11"  # IBKR requires a User-Agent naming the technology and version
VERSION = "3"
TIMEOUT_SEC = 30
POLL_SEC = (2, 3, 5, 8, 13, 20)  # about a minute in total

NAME = "ibkr"
HISTORY = "ibkr_history"
RETRY_HOURS = 3  # ask again after this if the last weekday is missing
OLDEST = date(2000, 1, 1)  # no history before this
TOKEN_WARNING_DAYS = 14

# not ready yet, ask again
_RETRY = {"1001", "1004", "1005", "1006", "1007", "1008", "1009", "1018", "1019", "1021"}
# errors that asking again won't fix
_ACTIONS = {
    "1011": "the Flex Web Service is not active: enable it under Reporting > Flex Queries",
    "1012": "the token has expired: generate a new one and update IBKR_FLEX_TOKEN",
    "1013": "this server's IP address is not the one the token is locked to",
    "1014": "the query ID is not valid: check IBKR_FLEX_QUERY_ID",
    "1015": "the token is not valid: check IBKR_FLEX_TOKEN",
    "1016": "the account is not valid for this query",
}


class FlexError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(f"IBKR Flex {code}: {message}")
        self.code = code


@dataclass(frozen=True)
class Position:
    symbol: str
    description: str
    currency: str
    exchange: str
    isin: str
    conid: str
    quantity: Decimal
    mark_price: Decimal
    value: Decimal
    cost: Decimal          # cost basis in the listing currency, commissions included
    report_date: date
    fx_rate: Decimal = Decimal(1)  # base currency per unit of the listing currency, IBKR's own rate


@dataclass(frozen=True)
class Trade:
    trade_id: str
    symbol: str
    currency: str
    exchange: str
    trade_date: date
    quantity: Decimal      # signed: negative for a sale
    price: Decimal
    commission: Decimal    # what IBKR charged, positive, in commission_currency
    commission_currency: str
    fx_rate: Decimal = Decimal(1)  # base currency per unit of the trade currency on the trade date
    isin: str = ""


@dataclass(frozen=True)
class Statement:
    base_currency: str
    from_date: date
    to_date: date
    generated_at: datetime
    positions: tuple[Position, ...]
    trades: tuple[Trade, ...]
    cash: dict[str, Decimal]                                        # ending cash per currency
    nav: tuple[tuple[date, Decimal, Decimal], ...] = ()             # (day, cash, total) in base
    deposits: tuple[tuple[date, Decimal], ...] = field(default=())  # net deposits in base, by day


def _day(value: str) -> date:
    """Flex dates come in whatever format the query uses."""
    text = value.split(";")[0].split(",")[0].split(" ")[0].strip()
    for pattern in ("%Y%m%d", "%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%d-%b-%y"):
        try:
            return datetime.strptime(text, pattern).date()
        except ValueError:
            continue
    raise ValueError(f"Unrecognised Flex date {value!r}")


def _number(value: str | None) -> Decimal:
    try:
        return Decimal((value or "0").replace(",", ""))
    except InvalidOperation:
        raise ValueError(f"Unrecognised Flex number {value!r}") from None


def _generated(value: str) -> datetime:
    day = _day(value)
    rest = value.replace(";", " ").replace(",", " ").split()
    clock = rest[1] if len(rest) > 1 else "000000"
    clock = clock.replace(":", "")[:6].ljust(6, "0")
    return datetime(day.year, day.month, day.day, int(clock[:2]), int(clock[2:4]), int(clock[4:6]))


def _finest(items, levels: tuple[str, ...]):
    """A query can return two levels of detail, count only the finer one."""
    rows = list(items)
    present = {(row.get("levelOfDetail") or "").upper() for row in rows}
    chosen = next((level for level in levels if level in present), None)
    return [row for row in rows if (row.get("levelOfDetail") or "").upper() in (chosen, "")]


def parse(payload: bytes) -> Statement:
    """Raises when a section is missing, so a broken statement can't empty the stored holdings."""
    root = ET.fromstring(payload)
    if root.tag == "FlexStatementResponse":
        raise FlexError(root.findtext("ErrorCode") or "?", root.findtext("ErrorMessage") or "no statement")
    statements = root.findall("./FlexStatements/FlexStatement")
    if len(statements) != 1:
        raise ValueError(f"Expected one account statement, got {len(statements)}")
    node = statements[0]
    for section in ("OpenPositions", "CashReport", "Trades"):
        if node.find(section) is None:
            raise ValueError(f"The Flex query has no {section} section")
    info = node.find("AccountInformation")
    base = (info.get("currency") if info is not None else None) or "EUR"

    positions = []
    for item in node.iterfind("./OpenPositions/OpenPosition"):
        if item.get("levelOfDetail", "SUMMARY") != "SUMMARY" or item.get("assetCategory", "STK") != "STK":
            continue
        positions.append(Position(
            symbol=item.get("symbol", ""), description=item.get("description", ""), currency=item.get("currency", ""),
            exchange=item.get("listingExchange", ""), isin=item.get("isin", ""), conid=item.get("conid", ""),
            quantity=_number(item.get("position")), mark_price=_number(item.get("markPrice")),
            value=_number(item.get("positionValue")), cost=_number(item.get("costBasisMoney")),
            report_date=_day(item.get("reportDate") or node.get("toDate")),
            fx_rate=_number(item.get("fxRateToBase") or "1"),
        ))
    trades = []
    for item in _finest(node.iterfind("./Trades/Trade"), ("EXECUTION", "ORDER")):
        if item.get("assetCategory", "STK") != "STK":
            continue
        trades.append(Trade(
            trade_id=item.get("tradeID") or item.get("ibExecID") or "", symbol=item.get("symbol", ""),
            currency=item.get("currency", ""), exchange=item.get("listingExchange", ""),
            trade_date=_day(item.get("tradeDate") or item.get("dateTime")),
            quantity=_number(item.get("quantity")), price=_number(item.get("tradePrice")),
            commission=abs(_number(item.get("ibCommission"))),
            commission_currency=item.get("ibCommissionCurrency") or item.get("currency", ""),
            fx_rate=_number(item.get("fxRateToBase") or "1"), isin=item.get("isin", ""),
        ))
    cash, summary = {}, None
    for item in node.iterfind("./CashReport/CashReportCurrency"):
        currency = item.get("currency", "")
        if currency == "BASE_SUMMARY" or item.get("levelOfDetail", "").lower() == "basecurrency":
            summary = _number(item.get("endingCash"))
        elif currency:
            cash[currency] = _number(item.get("endingCash"))
    if not cash and summary is not None:
        cash = {base: summary}  # no breakdown by currency, so all of it is in the base currency
    nav = tuple(sorted(
        (_day(item.get("reportDate")), _number(item.get("cash")), _number(item.get("total")))
        for item in node.iterfind("./EquitySummaryInBase/EquitySummaryByReportDateInBase") if item.get("reportDate")
    ))
    deposits = {}
    for item in _finest(node.iterfind("./CashTransactions/CashTransaction"), ("DETAIL", "SUMMARY")):
        if item.get("type") == "Deposits/Withdrawals":
            # the day IBKR booked it, the transaction itself can be a day earlier
            day = _day(item.get("reportDate") or item.get("dateTime"))
            amount = _number(item.get("amount")) * _number(item.get("fxRateToBase") or "1")
            deposits[day] = deposits.get(day, Decimal(0)) + amount
    return Statement(
        base_currency=base, from_date=_day(node.get("fromDate")), to_date=_day(node.get("toDate")),
        generated_at=_generated(node.get("whenGenerated") or node.get("toDate")),
        positions=tuple(positions), trades=tuple(trades), cash=cash, nav=nav,
        deposits=tuple(sorted(deposits.items())),
    )


def _get(session, url: str, params: dict) -> bytes:
    try:
        response = session.get(url, params=params, timeout=TIMEOUT_SEC, headers={"User-Agent": USER_AGENT})
        response.raise_for_status()
    except requests.RequestException as exc:
        # the URL has the token in it, so keep only the type of error
        status = getattr(getattr(exc, "response", None), "status_code", None)
        raise FlexError("http", type(exc).__name__ + (f" {status}" if status else "")) from None
    return response.content


def _response(payload: bytes) -> ET.Element | None:
    root = ET.fromstring(payload)
    if root.tag != "FlexStatementResponse":
        return None
    if root.findtext("Status") == "Success":
        return root
    code = root.findtext("ErrorCode") or "?"
    raise FlexError(code, _ACTIONS.get(code, root.findtext("ErrorMessage") or "request failed"))


def _statement_url(envelope: ET.Element) -> str:
    """Only https on an IBKR host."""
    url = (envelope.findtext("Url") or envelope.findtext("url") or "").strip()
    parsed = urlparse(url)
    trusted = parsed.scheme == "https" and (parsed.hostname or "").endswith(".interactivebrokers.com")
    return url if trusted and parsed.path.endswith("/GetStatement") else f"{BASE_URL}/GetStatement"


def fetch(token: str, query_id: str, *, period: tuple[date, date] | None = None, session=None, sleep=time.sleep) -> bytes:
    """IBKR allows at most 365 days per statement."""
    session = session or requests.Session()
    params = {"t": token, "q": query_id, "v": VERSION}
    if period:
        params.update(fd=f"{period[0]:%Y%m%d}", td=f"{period[1]:%Y%m%d}")
    envelope = _response(_get(session, f"{BASE_URL}/SendRequest", params))
    reference = envelope.findtext("ReferenceCode") if envelope is not None else None
    if not reference:
        raise FlexError("?", "SendRequest returned no reference code")
    url = _statement_url(envelope)
    last = None
    for wait in POLL_SEC:
        sleep(wait)
        payload = _get(session, url, {"t": token, "q": reference, "v": VERSION})
        try:
            if _response(payload) is None:
                return payload
        except FlexError as exc:
            if exc.code not in _RETRY:
                raise
            last = exc
    raise last or FlexError("timeout", "statement not ready")


def configured() -> bool:
    return bool(os.environ.get("IBKR_FLEX_TOKEN") and os.environ.get("IBKR_FLEX_QUERY_ID"))


def _store(store):
    if store is not None:
        return store
    from macro_portfolio_dashboard.portfolio.store import PortfolioStore
    return PortfolioStore()


def update(store=None, *, now: datetime | None = None, fetch=fetch) -> str | None:
    now = now or datetime.now(timezone.utc)
    payload = fetch(os.environ["IBKR_FLEX_TOKEN"], os.environ["IBKR_FLEX_QUERY_ID"])
    statement = parse(payload)
    _store(store).save_statement(statement, now)
    return None


def backfill(store=None, *, fetch=fetch) -> str | None:
    store = _store(store)
    start = store.history_from()
    if not start or store.history_complete():
        return None
    last = start - timedelta(days=1)
    first = max(OLDEST, last - timedelta(days=364))
    payload = fetch(os.environ["IBKR_FLEX_TOKEN"], os.environ["IBKR_FLEX_QUERY_ID"], period=(first, last))
    statement = parse(payload)
    if statement.to_date > last:
        raise ValueError(f"IBKR sent {statement.from_date}..{statement.to_date} instead of {first}..{last}")
    store.save_history(statement)
    return None


def history_due(store=None) -> bool:
    store = _store(store)
    start = store.history_from()
    return bool(start) and start > OLDEST and not store.history_complete()


def last_weekday(today: date) -> date:
    day = today - timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def demands_refresh(store=None, *, now: datetime | None = None) -> bool:
    now = now or datetime.now(timezone.utc)
    account = _store(store).account()
    if not account.get("statement_to"):
        return True
    if date.fromisoformat(account["statement_to"]) >= last_weekday(now.date()):
        return False
    synced = datetime.fromisoformat(account["synced_at"]) if account.get("synced_at") else None
    return synced is None or now - synced >= timedelta(hours=RETRY_HOURS)


def token_days_left(today: date) -> int | None:
    """IBKR doesn't report when the token expires, so it comes from .env."""
    value = os.environ.get("IBKR_FLEX_TOKEN_EXPIRES", "").strip()
    try:
        return (date.fromisoformat(value) - today).days if value else None
    except ValueError:
        return None

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

from macro_portfolio_dashboard.config import MARKET_DIP_THRESHOLD, VIX_SOFT, VIX_STRONG
from macro_portfolio_dashboard.signals.readings import Readings, usable
from macro_portfolio_dashboard.telegram_bot.transport import esc

_WATCHED = ("vix", "market_dip")


@dataclass(frozen=True)
class Seen:
    alerting: bool = False
    high_fear: bool = False
    high_fear_date: date | None = None
    pending: tuple | None = None
    pending_since: datetime | None = None


def is_alerting(result: Readings) -> bool:
    return any(signal.passes for signal in result.subsignals if signal.name in _WATCHED)


def high_fear(result: Readings) -> bool | None:
    vix = next((s for s in result.subsignals if s.name == "vix"), None)
    return vix.score >= VIX_STRONG if usable(vix) else None


def readings(result: Readings) -> str:
    by_name = {s.name: s for s in result.subsignals}
    parts = []
    if usable(by_name.get("vix")):
        parts.append(f"VIX {by_name['vix'].score:.1f} (line {VIX_SOFT:g})")
    if usable(by_name.get("market_dip")):
        drawdown, line = (f"{value:{spec}}".replace("-", "−") for value, spec in
                          ((by_name["market_dip"].score, "+.1%"), (MARKET_DIP_THRESHOLD, ".0%")))
        parts.append(f"SPY {drawdown} vs 3-mo high (line {line})")
    return " · ".join(parts)


def _watch_known(result: Readings) -> bool:
    return not (set(result.missing_signals) & set(_WATCHED)
                or any(s.metrics.get("stale") for s in result.subsignals if s.name in _WATCHED))


def decide(seen: Seen, result: Readings, today: date) -> tuple[str, Seen]:
    alerting, high = is_alerting(result), high_fear(result)
    after = replace(seen, high_fear=seen.high_fear if high is None else high)
    lines = []
    if alerting and not seen.alerting:
        lines.append(f"<b>Past the line</b> · {esc(readings(result))}")
        after = replace(after, alerting=True, high_fear_date=today if high else seen.high_fear_date)
    elif high and not seen.high_fear and seen.high_fear_date != today:
        vix = next(s for s in result.subsignals if s.name == "vix")
        lines.append(f"<b>VIX {vix.score:.1f}</b> (line {VIX_STRONG:g})")
        after = replace(after, high_fear_date=today)
    elif seen.alerting and not alerting and _watch_known(result):
        lines.append(f"<b>Back inside the line</b> · {esc(readings(result))}")
        after = replace(after, alerting=False)
    return ("\n".join(lines) + "\n\n" if lines else ""), after


def confirm(seen: Seen, heading: str, after: Seen, now: datetime, hold: timedelta) -> tuple[str, Seen]:
    if not heading:
        return "", replace(after, pending=None, pending_since=None)
    key = (after.alerting, after.high_fear)
    since = seen.pending_since if seen.pending == key else now
    if now - since < hold:
        return "", replace(seen, pending=key, pending_since=since)
    return heading, replace(after, pending=None, pending_since=None)

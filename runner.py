import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from time import monotonic, sleep, time as wall_time
from zoneinfo import ZoneInfo

import pandas_market_calendars as mcal
import requests

from config import (
    CF_BYPASS_URL,
    TICK_INTERVAL_SEC,
    VIX_WINDOW_END_HOUR_CT,
    VIX_WINDOW_START_HOUR_CT,
)
from signals.buy_signal import compute_signal

ET = ZoneInfo("America/New_York")
CT = ZoneInfo("America/Chicago")
_NYSE = mcal.get_calendar("XNYS")

EXTENDED_AFTER = timedelta(hours=4)  # after-hours ends 4h after the close

CLOSED, PRE_MARKET, REGULAR, AFTER_HOURS = "closed", "pre_market", "regular", "after_hours"


def _now_et(now: datetime | None = None) -> datetime:
    return now.astimezone(ET) if now else datetime.now(ET)


def vix_active_window(now: datetime | None = None) -> bool:
    now = _now_et(now)
    sched = _NYSE.schedule(start_date=now.date(), end_date=now.date())
    if sched.empty:  # weekend or holiday
        return False
    now_ct = now.astimezone(CT)
    return VIX_WINDOW_START_HOUR_CT <= now_ct.hour < VIX_WINDOW_END_HOUR_CT


def market_session(now: datetime | None = None) -> str:
    now = _now_et(now)
    sched = _NYSE.schedule(start_date=now.date(), end_date=now.date())
    if sched.empty:  # weekend or holiday
        return CLOSED

    open_et = sched.iloc[0]["market_open"].astimezone(ET)
    close_et = sched.iloc[0]["market_close"].astimezone(ET)
    premarket = now.replace(hour=4, minute=0, second=0, microsecond=0)

    if now < premarket or now >= close_et + EXTENDED_AFTER:
        return CLOSED
    if now < open_et:
        return PRE_MARKET
    if now < close_et:
        return REGULAR
    return AFTER_HOURS


def _cf_bypass_ready(timeout: float = 30.0) -> bool:
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        try:
            requests.get(CF_BYPASS_URL, timeout=2)
            return True
        except requests.exceptions.ConnectionError:
            sleep(1)
    print(f"cfbypass never became reachable at {CF_BYPASS_URL}")
    return False


def _no_precondition() -> str | None:
    return None


def _cf_bypass_precondition() -> str | None:
    if _cf_bypass_ready():
        return None
    return f"cfbypass service unreachable at {CF_BYPASS_URL}"


@dataclass(frozen=True)
class MacroCollector:
    name: str
    should_refresh: Callable[[], bool]
    update: Callable[[], str | None]
    precondition: Callable[[], str | None] = field(default=_no_precondition)


def _macro_collectors() -> list[MacroCollector]:
    from collectors import fed_rate, margin_debt, sectors, valuations, yield_curve

    return [
        MacroCollector("fed_rate", fed_rate.should_refresh, fed_rate.update_fed_rate_data),
        MacroCollector("sector", sectors.should_refresh, sectors.update_sector_data),
        MacroCollector("yield_curve", yield_curve.should_refresh, yield_curve.update_yield_curve_data),
        MacroCollector("valuations", valuations.should_refresh, valuations.update_valuations_data),
        MacroCollector(
            "margin_debt",
            margin_debt.should_refresh,
            margin_debt.update_margin_debt_data,
            _cf_bypass_precondition,
        ),
    ]


def refresh_macro(force: bool = False) -> list[tuple[str, str]]:
    failed = []
    for collector in _macro_collectors():
        if not (force or collector.should_refresh()):
            continue
        error = collector.precondition() or collector.update()
        if error:
            failed.append((collector.name, error))
    return failed


def tick(now: datetime | None = None):
    from collectors import margin_debt

    now = _now_et(now)
    session = market_session(now)
    if session == CLOSED and not vix_active_window(now):
        print(f"[{_stamp(now)}] Market closed, VIX quiet; idle.")
        return None

    result = compute_signal()
    current_vix = next((signal for signal in result.subsignals if signal.name == "vix"), None)
    vix_driven_refresh = current_vix is not None and (session in (PRE_MARKET, AFTER_HOURS) or current_vix.passes)
    if vix_driven_refresh or margin_debt.should_refresh():
        refresh_macro()

    report(result, session, now)
    return result


def _stamp(now_et: datetime) -> str:
    return f"{now_et:%Y-%m-%d %H:%M %Z} (local {now_et.astimezone():%H:%M %Z})"


def report(result, session: str, now_et: datetime | None = None) -> None:
    now_et = _now_et(now_et)
    print(f"[{_stamp(now_et)}] session={session}")
    print(f"  Alert: {result.state.upper()}  (passing {result.passing_count}/{result.required_count}; score {result.score:+.2f})")
    print(f"  Rule: {result.detail}")
    if result.missing_signals:
        print(f"  Missing: {', '.join(result.missing_signals)}")
    for s in result.subsignals:
        status = "PASS" if s.passes else "FAIL"
        print(f"    - {s.name:12s} {status:4s} {s.state:11s} {s.detail}")


def _seconds_until_next_boundary(interval_sec: float) -> float:
    if interval_sec <= 0:
        return interval_sec
    return interval_sec - (wall_time() % interval_sec)


def run_forever(interval_sec: float = TICK_INTERVAL_SEC, on_tick=None) -> None:
    print(f"Runner starting: tick every {interval_sec / 60:.0f}m (Ctrl+C to stop).")
    try:
        while True:
            result, error = None, None
            try:
                result = tick()
            except Exception as exc:
                error = exc
                print(f"[{_stamp(_now_et())}] tick failed ({type(exc).__name__}: {exc}); retrying next cycle.")
            if on_tick is not None:
                try:
                    on_tick(result, error)
                except Exception as exc:
                    print(f"[{_stamp(_now_et())}] on_tick callback failed ({type(exc).__name__}: {exc})")
            sleep(_seconds_until_next_boundary(interval_sec))
    except KeyboardInterrupt:
        print("Runner stopped.")


if __name__ == "__main__":
    if "--loop" in sys.argv:
        run_forever()
    else:
        tick()

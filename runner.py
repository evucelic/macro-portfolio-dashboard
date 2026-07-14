from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pandas_market_calendars as mcal

from buy_signal import compute_signal

ET = ZoneInfo("America/New_York")
_NYSE = mcal.get_calendar("XNYS")

PREMARKET_OPEN = time(4, 0)
EXTENDED_AFTER = timedelta(hours=4)  # after-hours ends 4h after the close

CLOSED, PRE_MARKET, REGULAR, AFTER_HOURS = "closed", "pre_market", "regular", "after_hours"


def _now_et(now: datetime | None = None) -> datetime:
    return now.astimezone(ET) if now else datetime.now(ET)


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


def refresh_macro() -> None:
    from collectors import fed_rate, margin_debt, sectors

    for update in (fed_rate.update_fed_rate_data,
                   margin_debt.update_margin_debt_data,
                   sectors.update_sector_data):
        try:
            update()
        except NotImplementedError:
            pass


def tick(now: datetime | None = None):
    now = _now_et(now)
    session = market_session(now)
    if session == CLOSED:
        print(f"[{_stamp(now)}] Market closed — idle.")
        return None

    result = compute_signal()
    current_vix = next((signal for signal in result.subsignals if signal.name == "vix"), None)
    if current_vix is not None and (session in (PRE_MARKET, AFTER_HOURS) or current_vix.passes):
        refresh_macro()

    report(result, session, now)
    return result


def _stamp(now_et: datetime) -> str:
    return f"{now_et:%Y-%m-%d %H:%M %Z} (local {now_et.astimezone():%H:%M %Z})"


def report(result, session: str, now_et: datetime | None = None) -> None:
    now_et = _now_et(now_et)
    print(f"[{_stamp(now_et)}] session={session}")
    print(f"  Alert: {result.state.upper()}  (passing {result.passing_count}/{len(result.subsignals)}; score {result.score:+.2f})")
    print(f"  Rule: {result.detail}")
    if result.missing_signals:
        print(f"  Missing: {', '.join(result.missing_signals)}")
    for s in result.subsignals:
        status = "PASS" if s.passes else "FAIL"
        print(f"    - {s.name:12s} {status:4s} {s.state:11s} {s.detail}")


if __name__ == "__main__":
    tick()

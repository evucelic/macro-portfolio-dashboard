"""FedWatch: page parsing, snapshot publication, comparable observations and refresh gates; no network or live browser."""

from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from macro_portfolio_dashboard.collectors import fed_rate
from macro_portfolio_dashboard.schedule import runner

TODAY = pd.Timestamp("2026-10-29")


@pytest.fixture
def snapshot():
    return pd.DataFrame([
        {"horizon": horizon, "meeting_date": pd.Timestamp(date),
         "prob_ease": 0.0, "prob_no_change": 0.9, "prob_hike": 0.1,
         "reference_lower_bps": 375, "reference_upper_bps": 400}
        for horizon, date in (
            ("nearest", "2026-12-09"),
            ("six_month", "2027-04-28"),
            ("one_year", "2027-10-27"),
        )
    ])


@pytest.mark.parametrize("problem", ["empty", "missing_column", "missing_horizon", "duplicate_horizon",
                                      "missing_date", "past_date", "reversed_dates", "bad_probability"])
def test_invalid_snapshot_keeps_previous_cache(tmp_path, snapshot, problem):
    if problem == "empty":
        snapshot = snapshot.iloc[:0]
    elif problem == "missing_column":
        snapshot = snapshot.drop(columns="prob_hike")
    elif problem == "missing_horizon":
        snapshot = snapshot.iloc[:2]
    elif problem == "duplicate_horizon":
        snapshot.loc[2, "horizon"] = "six_month"
    elif problem == "missing_date":
        snapshot.loc[0, "meeting_date"] = pd.NaT
    elif problem == "past_date":
        snapshot.loc[0, "meeting_date"] = TODAY - pd.Timedelta(days=1)
    elif problem == "reversed_dates":
        snapshot.loc[0, "meeting_date"] = pd.Timestamp("2027-12-01")
    elif problem == "bad_probability":
        snapshot.loc[0, "prob_hike"] = float("nan")

    path = tmp_path / "fed.csv"
    path.write_text("last good snapshot")
    original_mtime = path.stat().st_mtime_ns
    with patch.object(fed_rate, "_today", return_value=TODAY), \
         patch.object(fed_rate.time, "sleep"), \
         patch.object(fed_rate, "_fetch_with_retries", return_value=(snapshot, None)):
        error = fed_rate.update_fed_rate_data(path)

    assert error.startswith("Invalid FedWatch snapshot:")
    assert path.read_text() == "last good snapshot"
    assert path.stat().st_mtime_ns == original_mtime
    assert list(tmp_path.iterdir()) == [path]


def test_valid_snapshot_is_published_and_loadable(tmp_path, snapshot):
    path = tmp_path / "fed.csv"
    path.write_text("old cache")
    with patch.object(fed_rate, "_today", return_value=TODAY), \
         patch.object(fed_rate.time, "sleep"), \
         patch.object(fed_rate, "_fetch_with_retries", return_value=(snapshot, None)):
        assert fed_rate.update_fed_rate_data(path) is None
        loaded = fed_rate.latest_fedwatch(path)
    pd.testing.assert_frame_equal(loaded[snapshot.columns], snapshot)
    assert set(tmp_path.iterdir()) == {path, tmp_path / "fed_history.csv"}


def test_failed_write_preserves_previous_snapshot_and_cleans_temporary_file(tmp_path, snapshot):
    path = tmp_path / "fed.csv"
    path.write_text("old cache")
    with patch.object(fed_rate, "_today", return_value=TODAY), \
         patch.object(fed_rate.time, "sleep"), \
         patch.object(fed_rate, "_fetch_with_retries", return_value=(snapshot, None)), \
         patch.object(pd.DataFrame, "to_csv", side_effect=OSError("disk full")):
        with pytest.raises(OSError, match="disk full"):
            fed_rate.update_fed_rate_data(path)
    assert path.read_text() == "old cache"
    assert list(tmp_path.iterdir()) == [path]


def test_fresh_file_with_a_past_meeting_is_not_usable(tmp_path, snapshot):
    path = tmp_path / "fed.csv"
    snapshot.to_csv(path, index=False)
    with patch.object(fed_rate, "_today", return_value=pd.Timestamp("2026-12-10")):
        with pytest.raises(ValueError, match="past meeting"):
            fed_rate.latest_fedwatch(path)


def test_invalid_fetch_is_retried_before_publication(snapshot):
    invalid = snapshot.iloc[:0]
    with patch.object(fed_rate, "_fetch_meeting_probabilities", side_effect=[invalid, snapshot]) as fetch, \
         patch.object(fed_rate.time, "sleep"):
        result, error = fed_rate._fetch_with_retries(TODAY)
    assert error is None
    assert fetch.call_count == 2
    pd.testing.assert_frame_equal(result, snapshot)


@pytest.mark.parametrize("error", [FileNotFoundError(), ValueError("past meeting"), ValueError("older than 48h")])
def test_missing_or_invalid_cache_demands_refresh(error):
    with patch.object(fed_rate, "latest_fedwatch", side_effect=error):
        assert fed_rate.demands_refresh() is True


def test_valid_cache_does_not_demand_extra_refresh(snapshot):
    with patch.object(fed_rate, "latest_fedwatch", return_value=snapshot):
        assert fed_rate.demands_refresh() is False


def test_runner_registers_fedwatch_rollover_refresh_gate():
    collector = next(c for c in runner._macro_collectors() if c.name == "fed_rate")
    assert collector.demands_refresh is fed_rate.demands_refresh


def observed(hike=.4, reference=375, fetched="2026-11-02T13:00:00+00:00"):
    return pd.DataFrame([
        {"meeting_date": pd.Timestamp(date), "horizon": horizon,
         "prob_ease": 0., "prob_no_change": 1-hike, "prob_hike": hike,
         "reference_lower_bps": reference, "reference_upper_bps": reference+25,
         "fetched_at": fetched, "source_asof": fetched}
        for date, horizon in (("2026-12-09", "nearest"), ("2027-04-28", "six_month"), ("2027-10-27", "one_year"))
    ])


def test_reference_and_source_timestamp_parse_from_live_page_text():
    metadata = fed_rate._reference_metadata("Current target rate is 375-400\n* Data as of 2 Nov 2026 01:31:50 CT")
    assert metadata["reference_lower_bps"] == 375
    assert metadata["reference_upper_bps"] == 400
    assert pd.Timestamp(metadata["source_asof"]) == pd.Timestamp("2026-11-02T07:31:50Z")


def test_probability_changes_use_percentage_points():
    previous = observed(fetched="2026-11-02T01:00:00Z")
    new = fed_rate._add_comparisons(observed(hike=.49), previous)
    assert new.delta_hike_pp.tolist() == pytest.approx([9.] * 3)
    assert new.delta_no_change_pp.tolist() == pytest.approx([-9.] * 3)
    assert (pd.Timestamp(new.fetched_at.iloc[0]) - pd.Timestamp(new.comparison_since.iloc[0])).total_seconds() == 12 * 3600


def test_matching_is_by_meeting_not_the_horizon_label():
    previous = observed(fetched="2026-11-02T01:00:00Z")
    previous["horizon"] = ["six_month", "one_year", "nearest"]
    new = fed_rate._add_comparisons(observed(hike=.5), previous)
    assert new.delta_hike_pp.tolist() == pytest.approx([10.] * 3)


def test_reference_rate_change_resets_the_baseline():
    result = fed_rate._add_comparisons(observed(reference=400), observed(fetched="2026-11-02T01:00:00Z"))
    assert result.delta_hike_pp.isna().all()
    assert result.comparison_status.str.contains("range changed").all()


def test_new_meeting_does_not_inherit_another_meetings_change():
    new = observed()
    new.loc[0, "meeting_date"] = pd.Timestamp("2026-12-16")
    result = fed_rate._add_comparisons(new, observed(fetched="2026-11-02T01:00:00Z"))
    assert pd.isna(result.delta_hike_pp.iloc[0])
    assert "New meeting" in result.comparison_status.iloc[0]


def test_a_snapshot_without_a_reference_range_has_no_fabricated_change():
    previous = observed().assign(reference_lower_bps=None, reference_upper_bps=None)
    result = fed_rate._add_comparisons(observed(), previous)
    assert result.delta_hike_pp.isna().all()


def test_backwards_source_timestamp_cannot_look_like_repricing():
    previous = observed(fetched="2026-11-02T01:00:00Z")
    new = observed(hike=.5)
    new["source_asof"] = "2026-11-01T23:00:00Z"
    result = fed_rate._add_comparisons(new, previous)
    assert result.delta_hike_pp.isna().all()


def test_reference_change_during_scrape_is_retried():
    frame = observed()
    frame.loc[2, "reference_lower_bps"] = 400
    frame.loc[2, "reference_upper_bps"] = 425
    with pytest.raises(ValueError, match="during collection"):
        fed_rate._validate_snapshot(frame, pd.Timestamp("2026-11-02"))


def test_unchanged_source_timestamp_is_not_a_new_consensus_observation():
    old = observed(fetched="2026-11-02T01:00:00Z")
    new = observed(hike=.5)
    new["source_asof"] = old.source_asof
    result = fed_rate._add_comparisons(new, old)
    assert result.delta_hike_pp.isna().all()
    assert result.comparison_status.str.contains("unchanged").all()


def test_percentage_parsing():
    assert fed_rate._percentage("34.2%") == pytest.approx(0.342)


def test_update_fed_rate_data_failure_leaves_cache_untouched(tmp_path):
    path = tmp_path / "fedwatch.csv"
    with patch("macro_portfolio_dashboard.collectors.fed_rate._fetch_with_retries", return_value=(None, "ConnectionError: boom")):
        error = fed_rate.update_fed_rate_data(path)
    assert not path.exists()
    assert error == "ConnectionError: boom"


@pytest.mark.parametrize("text", ["28 Oct26", "28 Oct 26", "28 Oct 2026", "28  October 2026"])
def test_fedwatch_date_layouts(text):
    assert fed_rate._parse_meeting_date(text) == pd.Timestamp("2026-10-28")


def test_fedwatch_rollover_excludes_previous_meeting():
    tabs = [("old", pd.Timestamp("2026-10-28")), ("next", pd.Timestamp("2026-12-09")),
            ("six", pd.Timestamp("2027-04-28")), ("year", pd.Timestamp("2027-10-27"))]
    selected = fed_rate._select_meeting_tabs(tabs, pd.Timestamp("2026-10-29"))
    assert selected["nearest"][0] == "next"
    assert selected["six_month"][0] == "six"
    assert selected["one_year"][0] == "year"


@pytest.mark.parametrize("values", [(0., 0., 0.), (float("nan"), .5, .5), (-.1, .6, .5), (.1, .1, .1)])
def test_fedwatch_invalid_probabilities(values):
    with pytest.raises(ValueError, match="distribution"):
        fed_rate._validate_probabilities(values)


def test_fedwatch_timeout_error_is_concise():
    from selenium.common.exceptions import TimeoutException
    with patch.object(fed_rate, "_fetch_meeting_probabilities", side_effect=TimeoutException("", stacktrace=["browser frame"])), \
         patch.object(fed_rate, "SCRAPE_RETRIES", 1):
        snapshot, error = fed_rate._fetch_with_retries(pd.Timestamp("2026-10-29"))
    assert snapshot is None
    assert "Stacktrace" not in error
    assert "did not become ready" in error


def test_fedwatch_expired_cache_is_rejected(tmp_path):
    import os
    import time
    path = tmp_path / "fed.csv"
    path.write_text("meeting_date,prob_ease,prob_no_change,prob_hike,horizon\n2099-01-01,0,1,0,nearest\n")
    os.utime(path, (time.time() - 49 * 3600,) * 2)
    with pytest.raises(ValueError, match="older than"):
        fed_rate.latest_fedwatch(path)


def test_fedwatch_waits_through_postback_and_invalid_rows():
    from selenium.common.exceptions import StaleElementReferenceException
    browser = MagicMock()
    card = MagicMock()
    card.text = "28 Oct 2026"
    browser.find_elements.return_value = [card]
    table = MagicMock()
    browser.find_element.return_value = table
    cells = [MagicMock(), MagicMock(), MagicMock()]
    for cell, text in zip(cells, ["0.0%", "90.6%", "9.4%"]):
        cell.text = text
    table.find_elements.side_effect = [StaleElementReferenceException(), [], cells]
    wait = MagicMock()

    def poll(predicate, **kwargs):
        assert predicate(browser) is False
        assert predicate(browser) is False
        return predicate(browser)

    wait.until.side_effect = poll
    row = fed_rate._scrape_meeting_probabilities(browser, wait, "tab", pd.Timestamp("2026-10-28"))
    assert row["prob_hike"] == pytest.approx(.094)
    assert row["prob_no_change"] == pytest.approx(.906)


def test_fedwatch_uses_direct_tool_when_outer_iframe_is_missing():
    from selenium.common.exceptions import TimeoutException
    from contextlib import contextmanager
    browser = MagicMock()
    browser.get.side_effect = [TimeoutException(), None]
    wait = MagicMock()
    wait.until.side_effect = TimeoutException()

    @contextmanager
    def session(timeout):
        yield browser

    selected = {name: ("tab", pd.Timestamp("2027-01-01")) for name in fed_rate._HORIZONS}
    row = dict(meeting_date=pd.Timestamp("2027-01-01"), prob_ease=0., prob_no_change=1., prob_hike=0.)
    with patch.object(fed_rate, "chrome_session", session), \
         patch.object(fed_rate, "WebDriverWait", return_value=wait), \
         patch.object(fed_rate, "_list_meeting_tabs", return_value=[]), \
         patch.object(fed_rate, "_select_meeting_tabs", return_value=selected), \
         patch.object(fed_rate, "_scrape_meeting_probabilities", return_value=row):
        result = fed_rate._fetch_meeting_probabilities(pd.Timestamp("2026-11-02"))
    assert len(result) == 3
    assert browser.get.call_args_list[-1].args == (fed_rate.FEDWATCH_TOOL_URL,)
    browser.switch_to.default_content.assert_called_once()

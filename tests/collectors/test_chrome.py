"""A Chrome session is always quit and its profile removed."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from macro_portfolio_dashboard.collectors import chrome


@pytest.fixture(autouse=True)
def _chromedriver_log_in_tmp(tmp_path, monkeypatch):
    monkeypatch.setattr(chrome, "CHROMEDRIVER_LOG", tmp_path / "chromedriver.log")


def test_chrome_session_removes_its_profile_dir_when_the_body_raises():
    """A crashed session never deletes its own profile; left alone they pile up in /tmp."""
    driver = MagicMock()
    with patch("macro_portfolio_dashboard.collectors.chrome.webdriver.Chrome", return_value=driver) as chrome_cls:
        with pytest.raises(ValueError):
            with chrome.chrome_session(30):
                raise ValueError("tab crashed")
    args = chrome_cls.call_args.kwargs["options"].arguments
    profile_dir = next(a.split("=", 1)[1] for a in args if a.startswith("--user-data-dir="))
    assert not Path(profile_dir).exists()
    driver.quit.assert_called_once()


def test_chrome_session_quits_the_driver_on_the_happy_path():
    driver = MagicMock()
    with patch("macro_portfolio_dashboard.collectors.chrome.webdriver.Chrome", return_value=driver):
        with chrome.chrome_session(30) as yielded:
            assert yielded is driver
        driver.quit.assert_called_once()


def test_chrome_session_quits_the_driver_when_the_body_raises():
    driver = MagicMock()
    with patch("macro_portfolio_dashboard.collectors.chrome.webdriver.Chrome", return_value=driver):
        with pytest.raises(ValueError):
            with chrome.chrome_session(30):
                raise ValueError("scrape blew up")
    driver.quit.assert_called_once()


def test_chrome_session_quits_the_driver_when_the_timeout_setting_raises():
    """A failure after the browser starts must still quit it, or a chrome process is left behind."""
    driver = MagicMock()
    driver.set_page_load_timeout.side_effect = RuntimeError("session not created")
    with patch("macro_portfolio_dashboard.collectors.chrome.webdriver.Chrome", return_value=driver):
        with pytest.raises(RuntimeError):
            with chrome.chrome_session(30):
                pass
    driver.quit.assert_called_once()


def test_chrome_session_sets_the_page_load_timeout_it_was_given():
    driver = MagicMock()
    with patch("macro_portfolio_dashboard.collectors.chrome.webdriver.Chrome", return_value=driver):
        with chrome.chrome_session(42):
            pass
    driver.set_page_load_timeout.assert_called_once_with(42)

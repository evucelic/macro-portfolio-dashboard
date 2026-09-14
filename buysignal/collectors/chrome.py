from __future__ import annotations

import random
from contextlib import contextmanager

from selenium import webdriver
from selenium.webdriver.chrome.options import Options

from buysignal.config import USER_AGENTS


def _options() -> Options:
    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--window-size=1920,1200")
    options.add_argument(f"user-agent={random.choice(USER_AGENTS)}")
    return options


@contextmanager
def chrome_session(page_load_timeout: float):
    driver = webdriver.Chrome(options=_options())
    try:
        driver.set_page_load_timeout(page_load_timeout)
        yield driver
    finally:
        driver.quit()

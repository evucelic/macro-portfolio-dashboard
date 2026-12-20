"""The dashboard as its own process: `python -m macro_portfolio_dashboard.web`. It reads what the bot stores and fetches nothing.

DASHBOARD_URL (its path is the secret prefix), DASHBOARD_OWNER_ID and the key the bot leaves in data/web are all it needs.
"""
from __future__ import annotations

import logging
import os
import time
from urllib.parse import urlsplit

from macro_portfolio_dashboard import config, logs
from macro_portfolio_dashboard.collectors import headlines
from macro_portfolio_dashboard.portfolio.store import PortfolioStore
from macro_portfolio_dashboard.web import account, api as web_api, auth, server

log = logging.getLogger("macro_portfolio_dashboard.web")


def build(store: PortfolioStore) -> web_api.Api:
    return web_api.Api(lambda: store, account.read, headlines=lambda start, end: headlines.between(start, end),
                       checklist=account.checklist, fed=account.fed)


def main() -> None:
    logs.configure(config.DATA_DIR / "web" / "web.log")
    url = os.environ.get("DASHBOARD_URL", "")
    owner = int(os.environ.get("DASHBOARD_OWNER_ID") or 0)
    prefix = urlsplit(url).path.rstrip("/")
    if not url or not owner:
        log.info("Dashboard off: DASHBOARD_URL and DASHBOARD_OWNER_ID are both needed")
        while True:   # idle rather than exit, so a deploy without the dashboard stays healthy
            time.sleep(3600)
    if len(prefix.strip("/")) < 16:
        log.warning("DASHBOARD_URL has no long secret path; every scanner can reach the page shell")
    key = auth.read_key()
    while key is None:   # the bot writes it on start
        log.info("Waiting for the bot to write %s", auth.KEY_FILE)
        time.sleep(10)
        key = auth.read_key()
    server.serve(build(PortfolioStore()), server.Settings(key, owner, prefix), "0.0.0.0", int(os.environ.get("DASHBOARD_PORT", "8080")))


if __name__ == "__main__":
    main()

# BuySignal

A personal tool for one long-term ETF investor: market readings, a read-only view of an Interactive Brokers account, and the context for deciding when to invest new cash. It never places orders.

Two parts share one data folder:

| Part | |
|---|---|
| Bot (`python -m buysignal`) | collects the readings and prices on a schedule, sends a few data-only messages, takes no commands |
| Dashboard (`python -m buysignal.web`) | Telegram Mini App, opened from the chat's menu button; reads the bot's caches, never fetches |

Both serve one Telegram account (`TELEGRAM_CHAT_ID`). Nothing either does is visible to anyone else.

## Messages

| Message | When | Sound |
|---|---|---|
| Daily close: value, € and % change, week, YTD; S&P 500, Euro Stoxx 50, VIX; events | trading days 22:30 local | only when an event is new |
| Past the line / Back inside: VIX ≥ 22, SPY ≥ 5% under its 63-session high; VIX ≥ 30 once a day | once the change has held 2 h | yes |
| Week review (Week, MTD, YTD) and month review (Month, YTD, 1Y): today's holdings beside the indices | Sunday and the 1st, 20:00 | yes |
| Refresh failures, runner start and stop | as they happen | no |

Events, each announced once while it holds: cash on the account worth a share, with the whole-share plan · a held fund's day at |z| ≥ 2 within 3 days, with its headline · a lot turning tax-free within 7 days · a funded goal whose bad case falls short · a goal's sale within 30 days. Every message has a button to the dashboard tab it concerns.

## Dashboard

| Tab | |
|---|---|
| Home | account value, day, week, YTD; buy plan in whole shares for the cash on the account (or the usual deposit) against the target mix; goals; tax; unusual days of held funds; headlines |
| Markets | each reading with its own history (VIX, Fed meeting odds and the 6-month path, margin debt, S&P 500 drawdown, industry EPS forecasts and revisions, credit spread, 10y−3m curve); S&P 500 with headlines on the sessions they reached; EUR crosses; returns of held funds, indices, sectors, commodities and bonds over 1D–1Y, ranked or as a heat table |
| Portfolio | value vs paid in; each fund in its own currency; your buys and sales replayed into other funds (same euros, same days); mix vs target, editable; rebalance or pay tax; gains turning tax-free by month; trades |
| Goals | claims on the money in order, funded earliest sale first; cash first, then shares; sale plan and tax on the sell day; outlook cone from every past window of the same length |

Charts follow the finger with a crosshair; amounts are in each market's own currency except Portfolio and the euro section.

## Data

| Source | Feeds |
|---|---|
| Yahoo Finance | VIX, indices, held and compared funds, industry and company EPS estimates |
| CME FedWatch (headless Chrome) | meeting probabilities |
| FINRA | monthly margin debt |
| FRED | Baa spread (BAA10Y), 10y−3m (T10Y3M), 2y − fed funds |
| ECB | euro reference rates |
| Central banks, agencies, market desks (RSS/Atom) | headlines, stored with first-seen time |
| IBKR Flex Web Service | statement: positions, cash, trades, deposits, daily NAV |

Each NYSE session appends the readings and rule outcomes to `data/checklistlog.jsonl`: append-only, never backfilled, for later evaluation. Tax follows Croatian rules (NN 152/24): 12% on gains, FIFO, lots held two years exempt.

## Security

| | |
|---|---|
| Bot | send-only: it reads no messages and registers no commands |
| Dashboard access | Telegram launch data signed for this bot, user id = `TELEGRAM_CHAT_ID`, signed < 6 h ago (writes < 1 h) |
| Key | the bot writes `data/web/webapp.key` (HMAC of the token, 0600); the web container never sees `.env` |
| Exposure | the reverse proxy forwards only the dashboard's secret path |
| Container | internal network (no internet), read-only root, no capabilities, uid 1000, 384 MB |
| Server | fixed file set loaded at start, 8 KB JSON bodies, 8 parallel requests, 10 bad signatures per address → 10 min lockout |
| IBKR | Flex token can only download a report and is locked to the server's IP |
| CI | deploys only from pushes to `main`; no workflow runs on pull requests |

## Running

```sh
.venv/bin/pytest -q
docker compose up -d                       # bot and web; settings in .env (see .env.example)
docker compose run --rm --no-deps bot python -m scripts.check_ibkr
docker compose run --rm --no-deps bot python -m scripts.check_sources [--browser] [--earnings]
```

`data/` holds the caches, `portfolio.sqlite3` and the checklist log; it is excluded from Git and the image.

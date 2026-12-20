# macro-portfolio-dashboard

My personal project for keeping an eye on my long-term ETF account without opening the broker app every day. It pulls the macro stuff I actually care about (VIX, Fed odds, margin debt, how far the S&P is off its high, earnings forecasts) and puts it next to my Interactive Brokers account, in a Telegram Mini App. A small bot sends me a short daily close and pings me when something's worth a look.

It's read-only: it never trades. It just helps me decide when to put new cash in.

<p>
  <img src="docs/home.png" width="260" alt="Home tab">
  <img src="docs/crosshair.gif" width="260" alt="Dragging the crosshair across the VIX chart">
  <img src="docs/returns.png" width="260" alt="Returns heat table">
</p>

*Screenshots use made-up data.*

## What the bot sends me

The bot doesn't take commands. It only sends messages, and each one has a button that opens the right tab.

- **Daily close** at 22:30 on trading days: account value and day change, week and YTD, plus the S&P 500, Euro Stoxx 50 and VIX. It's silent unless something new happened.
- **Pushes** when VIX crosses 22 or the S&P drops 5% below its 3-month high, and only once it's held for 2 hours. VIX ≥ 30 pings at most once a day.
- **Reviews** on Sunday (the week) and on the 1st (the month): my current mix next to the indices.
- **Events**, each said once:
  - cash on the account that's enough for a share, with the whole-share plan;
  - a fund I hold having an unusual day, with the headline;
  - a lot turning tax-free soon;
  - a goal that falls short in the bad case;
  - a goal's sale coming up.

## The dashboard

<img src="docs/portfolio.png" width="260" align="right" alt="Portfolio tab">

- **Home**: value, plan for the cash I have, goals, tax, headlines.
- **Markets**: every reading against its own history; the S&P with headlines pinned to the days they hit; returns of my funds, indices, sectors, commodities and bonds as a ranked list or a heat table.
- **Portfolio**:
  - each fund in its own currency;
  - "what if I'd bought X instead" with the same euros on the same days;
  - mix vs target, which I can edit;
  - tax lots and trades.
- **Goals**: what the money is for, funded earliest-sale first, with a bad-case cone from past returns.

Charts follow your finger. Tax follows Croatian rules: 12% on gains, FIFO, tax-free after two years.

<br clear="right">

## Where the data comes from

Yahoo Finance (prices, EPS estimates), CME FedWatch (scraped with headless Chrome), FINRA (margin debt), FRED (credit spread, yield curve), ECB (euro rates), a bunch of central bank and news RSS feeds, and IBKR's Flex Web Service for the account.

Every NYSE session the readings get appended to `data/checklistlog.jsonl`. That file is never backfilled, so later I can check whether any of this actually helped.

## Locked down

It's just for me, so:

- **Bot**: send-only. It ignores incoming messages and has no commands.
- **Dashboard access**: only opens with Telegram launch data signed for this bot, for my user id, from the last 6 h (1 h for edits). Repeated bad signatures get locked out.
- **Network**: the proxy forwards only a secret path; everything else is dropped. The web container is on an internal network with no internet, a read-only filesystem and no capabilities, and never sees `.env`.
- **IBKR**: the Flex token can only download a report, and it's IP-locked to the server.
- **CI**: deploys only on pushes to `main`. Nothing runs on PRs.

## Running it

```sh
docker compose up -d                       # bot + dashboard, settings in .env (see .env.example)
.venv/bin/pytest -q
docker compose run --rm --no-deps bot python -m scripts.check_ibkr
docker compose run --rm --no-deps bot python -m scripts.check_sources [--browser] [--earnings]
```

Pushing to `main` builds the image and deploys it to my server. `data/` (caches, `portfolio.sqlite3`, the checklist log) stays out of Git and the image.

Right now it's wired for my own account. Making it easy for someone else to set up is a later thing.

# macro-portfolio-dashboard

I buy ETFs through Interactive Brokers for the long run, and before every buy I'd end up checking the same few things: where VIX is, what the market expects from the Fed, margin debt, how far the S&P is from its recent high, earnings forecasts. This puts all of that in one Telegram Mini App next to my IBKR account, so I'm not opening five tabs every time.

It never places orders and there's no buy/sell signal anywhere, just the numbers.

**[Try the demo](https://demo.eugen-vucelic.from.hr)**: real market data, invented account.

<p>
  <img src="docs/home.png" width="200" alt="Home tab">
  <img src="docs/crosshair.gif" width="200" alt="Crosshair on the VIX chart">
  <img src="docs/returns.png" width="200" alt="Returns table">
  <img src="docs/portfolio.png" width="200" alt="Portfolio tab">
</p>

(fake account in the screenshots)

## Telegram

You can't talk to the bot, it only sends:

- a daily close at 22:30 on trading days with the account value, day/week/YTD, S&P 500, Euro Stoxx 50 and VIX. Silent unless something new came up
- a ping when VIX goes over 22 or the S&P drops 5% under its 3-month high, once that's held for two hours (VIX over 30 at most once a day)
- a weekly review on Sunday evening and a monthly one on the 1st

"Something new" means things like cash on the account that would buy a share, one of my funds having an unusual day (with the headline that probably explains it), a lot going tax-free within a week, a goal that comes up short in the bad case, or a goal's sale date getting close.

Every message has a button that opens the dashboard on the relevant tab.

## Dashboard

Home has the account, what I'd buy with the cash I have, goals and tax. Markets has each indicator with its own history, headlines pinned on the S&P chart, and a returns table for my funds, indices, sectors, commodities and bonds. Portfolio shows each fund in its own currency, my target mix (editable), tax lots, and what I'd have now if the same euros had gone into something else on the same days. Goals is money set aside for specific things, with a bad-case range from past returns.

Tax is Croatian: 12% on gains, FIFO, nothing after two years.

## Data

Yahoo Finance, CME FedWatch (scraped with headless Chrome), FINRA, the FRED API (free key in `FRED_API_KEY`), ECB, a bunch of RSS feeds, and IBKR's Flex Web Service for the account.

This product uses the FRED® API but is not endorsed or certified by the Federal Reserve Bank of St. Louis.

Each NYSE session gets appended to `data/checklistlog.jsonl` and never rewritten, so at some point I can check whether any of this was worth watching.

## Security

The repo is public, the data isn't. The dashboard only opens with Telegram launch data signed for my bot and my user id, no older than 6 hours (1 hour for anything that writes), and too many bad signatures from one address get locked out for 10 minutes. The proxy forwards one long secret path and drops everything else. The web container has no internet access, a read-only filesystem, no Linux capabilities, and never sees `.env`. The demo is a separate container that mounts nothing but `public/`, where the bot puts market data by a fixed list. The IBKR Flex token can only download a report, and only from the server's IP.

## Running

```sh
docker compose up -d     # needs a .env, see .env.example
.venv/bin/pytest -q
docker compose run --rm --no-deps bot python -m scripts.check_ibkr
docker compose run --rm --no-deps bot python -m scripts.check_sources [--browser] [--earnings]
```

A push to `main` runs the tests, builds the image and deploys it to my server.

Setup is built around my own account for now. If I ever make it usable for someone else it'll get proper instructions.

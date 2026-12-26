# macro-portfolio-dashboard

Personal dashboard for my ETF portfolio and a few market indicators. It's a Telegram Mini App.

**[Demo](https://eugen-vucelic.from.hr/macro-portfolio-dashboard/)** (made-up data)

<img src="docs/demo.gif" width="330" alt="Opening the dashboard from a Telegram message: what to buy, Fed odds, index returns, a fund comparison and the goals">

- portfolio, trades and tax from Interactive Brokers
- VIX, Fed rate odds, margin debt, credit spread, yield curve, earnings estimates
- what to buy next to stay on my target mix
- savings goals
- Telegram messages: markets and macro every morning after a US session, the portfolio on Sundays

The morning message:

```
Thu 24 Dec
Wall Street ends higher on Christmas Eve on trade optimism, megacap gains

             Last   Day  Week
S&P 500     7,431 +0.7% +1.8%
Nasdaq 100 28,004 +0.5% +0.6%
Euro50      6,257 +0.3% +2.2%
US 10y      5.03%   0bp  +5bp
VIX          14.8  −0.9  −2.6
EUR/USD     1.069 +0.2% −0.1%
Brent        90.8 +0.2% +0.9%
Gold        3,647 +0.8% −0.8%

Fed 27 Jan: hold 15%, hike 85%
Fed 9 Jun: hike 98%

• Price Increases Kept Pressure on U.S. Consumers in November · NYT
• U.S. and China Extend Trade Truce to July · NYT

Next: Fed minutes 30 Dec · ECB 4 Feb
```

Python, pandas, SQLite and plain JavaScript.

<sub>This product uses the FRED® API but is not endorsed or certified by the Federal Reserve Bank of St. Louis.</sub>

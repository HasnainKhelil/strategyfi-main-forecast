# Data and privacy

## Network requests

The desktop app can request public candle data from Binance Futures and the Pakistan Stock Exchange. Optional MetaTrader 5 data comes from the user's local terminal. Optional context lookup can contact FRED, Binance, and PSX endpoints. The PSX companion app can request daily candles from PSX and intraday candles from SCS Trade.

These providers may receive ordinary request metadata such as the requested ticker and interval. Their availability, rate limits, and terms can change. The project does not operate a market-data or inference server.

## Local files

Desktop market caches and exported results are written to local folders. Android inference runs on the device. In the PSX app, an imported candle CSV is read locally and is not uploaded by the app. Do not put private credentials or account information in a CSV.

## Data quality

Provider feeds may be delayed, incomplete, corrected, or unavailable. The app attempts to exclude unfinished candles, but this cannot guarantee that source data is correct. Some exchange calendars, holidays, corporate actions, and special sessions are not modeled.

# StrategyFi user guide

**Not financial advice.** Results vary between runs and can be wrong.

## Android installation

Get Main-Forecast.apk and its checksum from [Releases](https://github.com/HasnainKhelil/strategyfi-main-forecast/releases/latest). On Windows run `Get-FileHash Main-Forecast.apk` and compare the full SHA-256 digest before opening the APK on an ARM64 or x86-64 Android 7+ device. Version 1.0.2 displays “Not financial advice” in the app.

Keep the app open during inference. After 30 seconds in the background the engine shuts down and unfinished work may be lost. Internet access is needed for prices.

## First forecast

Choose Binance Futures, a ticker and an interval. Start with one path and three forecast candles. Increase the path count to compare the first sample in grey with the selected path. Technical structure and optional dated evidence help rank samples. The purple scenario is synthetic. Scores do not measure the probability of profit.

PSX high and low values here use the extremes of open and close. Use PSX Only for reported daily highs and lows. MT5 requires Windows.

## Troubleshooting

If the ticker list fails, check provider availability and retry later. Allow time for both Hugging Face downloads on the first desktop run. If history is insufficient, choose another interval or symbol.

[Desktop setup](https://github.com/HasnainKhelil/strategyfi-main-forecast#desktop-setup) · [Build Android](https://github.com/HasnainKhelil/strategyfi-main-forecast/blob/main/android/README.md) · [Privacy](https://github.com/HasnainKhelil/strategyfi-main-forecast/blob/main/docs/data-and-privacy.md) · [Report vulnerabilities privately](https://github.com/HasnainKhelil/strategyfi-main-forecast/security/advisories/new)

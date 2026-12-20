# StrategyFi Main Forecast

[Android download and checksum](https://github.com/HasnainKhelil/strategyfi-main-forecast/releases/latest) · [User guide](docs/Home.md) · [Discussions](https://github.com/HasnainKhelil/strategyfi-main-forecast/discussions)

StrategyFi is a local desktop and Android application for exploring model based market forecasts. It includes the multi market desktop app, its Android `general` flavor, a PSX only companion app, and the Python source for the forecasting model interface.

> **Not financial advice.** Forecasts are uncertain model outputs for research and education. They are not investment recommendations, signals, or guarantees of future prices or returns. Do your own research and consult a qualified professional before making financial decisions.

## Model components

The apps use one forecasting model family with two separately loaded components:

| Component | Hugging Face repository | Role |
| --- | --- | --- |
| Kronos-small | [NeoQuasar/Kronos-small](https://huggingface.co/NeoQuasar/Kronos-small) | Forecast model |
| Kronos-Tokenizer-base | [NeoQuasar/Kronos-Tokenizer-base](https://huggingface.co/NeoQuasar/Kronos-Tokenizer-base) | Encodes and decodes OHLCV candles |

These are a model and its tokenizer, not two independent market predictors. The Git checkout excludes pretrained weights. Android releases bundle exported model stages. They are fetched by the Python model loader on first desktop use. Android builds export ONNX files from the same model and tokenizer; see [Android setup](android/README.md).

## Desktop setup

Python 3.10 or newer is recommended. On Windows:

```powershell
py -3.11 -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-app.txt
python strategyfi_app.py
```

The app opens at `http://127.0.0.1:5000`. `run.bat` starts the same app from the local `venv` folder. The server binds to loopback for local use.

The app can read public Binance Futures and PSX market data. MetaTrader 5 is optional and needs a locally running Windows terminal with a connected broker account. Optional context data is fetched from public sources when requested. Network providers can change availability, rate limits, and terms.

## PSX companion app

The PSX focused app is also included at the repository root under [`psx only/`](psx%20only/). Its dedicated repository has focused setup notes, security guidance, and a Wiki: [strategyfi-psx-forecast](https://github.com/HasnainKhelil/strategyfi-psx-forecast).

## Android source

The Android project contains both `general` and `psx` flavors. Source code and build scripts are included; local SDK installs, release signing keys, APKs, and exported model weights are excluded. Read [android/README.md](android/README.md) for prerequisites and build steps. Never commit a signing key or `release.properties`.

## Repository map

- `strategyfi_app.py`, `master_inference.py`, and `fundamental_fetch.py`: local multi market app and inference overlays.
- `model/`: the MIT licensed Kronos architecture and predictor implementation.
- `psx only/`: standalone PSX desktop app source.
- `android/`: Android app source, export scripts, and build tooling.
- `webui/`: an additional local Kronos prediction interface.
- `finetune/` and `finetune_csv/`: fine tuning code and examples. Market datasets and generated reports are not included.
- `tests/`: existing project checks and regression fixtures.

## Data and privacy

Market history caches and generated results are stored locally in ignored `data_cache/` and output folders. The app requests market data from its configured providers. It does not place orders. The PSX app processes imported candle CSVs locally; the Android app performs model inference on the device. See [docs/data-and-privacy.md](docs/data-and-privacy.md).

## Contributing and security

Read [CONTRIBUTING.md](CONTRIBUTING.md), [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md), and [SECURITY.md](SECURITY.md). Please do not open a public issue containing credentials, private account information, or unreleased vulnerability details.

## License

Project source is licensed under the MIT License. Kronos source retains its upstream MIT attribution; bundled Lightweight Charts source retains its Apache 2.0 notices. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) and the license files under `android/` and `psx only/static/`.

### PSX price fields

The chart labels historical highs and lows estimated from reported opens and closes. The downloaded JSON includes `historical_high_low` alongside `hist`. Weekly and monthly ranges use the daily estimates. For reported daily OHLCV use [PSX Only](https://github.com/HasnainKhelil/strategyfi-psx-forecast).

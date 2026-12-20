# Android source and builds

This Android project contains two app flavors: `general` (Main Forecast) and `psx` (PSX Only). Inference is designed to run on the device using ONNX Runtime. Internet access is still needed for market data. No APKs, model exports, SDK installation, or release signing material are included in this repository.

## Prerequisites

- Python 3.11 and the repository's `requirements-app.txt`
- JDK 17, Android SDK platform 35, and Android build tools
- Local Hugging Face cache containing `NeoQuasar/Kronos-small` and `NeoQuasar/Kronos-Tokenizer-base`
- The optional export packages in `android/requirements-export.txt`

The helper `setup_tools.py` installs a local build toolchain under `android/tools`. Review it before running and follow any SDK licence prompts yourself.

## Build

From the repository root, create and activate a Python environment and install the application and export dependencies:

```powershell
python -m pip install -r requirements-app.txt
python -m pip install -r android/requirements-export.txt
```

Run a desktop forecast once so the model and tokenizer are present in the Hugging Face cache. Then:

```powershell
python android/export_models.py
python android/prepare.py
python android/setup_tools.py
.\android\build.ps1 -Tasks @('assembleGeneralDebug','assemblePsxDebug')
```

The export script writes ONNX files under the ignored `android/models/` folder. `prepare.py` copies them into ignored Android assets. Debug APKs are written by Gradle under `android/app/build/outputs/apk/`. To build only one flavor, pass its task, such as `assembleGeneralDebug` or `assemblePsxDebug`.

## Release signing

Release signing keys and passwords are private build material. Create and store them locally if you need signed release builds. Never commit `android/signing/`, `release.properties`, `.jks`, or `.keystore` files. Keep a backup securely; losing a key can prevent users from updating an installed release.

## Runtime notes

The app serves its local UI on loopback with a random per-launch session token and Origin checks. The main flavor does not provide the desktop MetaTrader 5 connection. The PSX flavor needs live network access for market data. Forecasts remain uncertain model estimates and are not financial advice.

For a signed build, supply FORECAST_KEY_PASSWORD through a secret manager. Set FORECAST_KEYSTORE to the absolute path of the private JKS file if stored outside android/signing. Use the release task for your flavor. Keep the original signing identity for updates.

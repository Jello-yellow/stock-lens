# Stock Lens

Stock Lens is a desktop app for stock charts, watchlists, and next-session predictions. It also stores prediction history and self-calibration results for each stock bot.

## Contents

- `StockChartApp/` - Windows desktop app (C# with WebView2), local Python backend, and web UI files.
- `stock_lens/` - Python app with a chart UI and prediction tools.
- `*-study-sheet.md` - notes about the stock market, prediction, and algorithms.

## Build and run

### StockChartApp

Needs Windows, the .NET 10 SDK, and Python 3.

1. Install the Python packages:
   `python -m pip install -r StockChartApp/backend/requirements.txt`
2. Build the app:
   `dotnet build StockChartApp/StockChartApp.csproj`
3. Run the app:
   `dotnet run --project StockChartApp/StockChartApp.csproj`

The app starts its own Python backend and opens the window. It saves data in `%LOCALAPPDATA%\StockChartApp\stock_lens.db`. If Python is not on your PATH, set `STOCKLENS_PYTHON` to the path of `python.exe`.

### stock_lens

Needs Python 3.

1. Install the Python packages:
   `python -m pip install -r stock_lens/requirements.txt`
2. Run the app:
   `python stock_lens/main.py`

You can also double-click `stock_lens/run.bat`. Add `--demo` to run offline with simulated data. Add `--smoke` to run a self-test and exit.

## Disclaimer

This software is for education and research only. It is not financial, investment, or trading advice.

Predictions come from past data and can be wrong. Markets can move against you, and you can lose money.

You alone are responsible for your decisions and your trades. The authors and contributors are not financially responsible for any loss, damage, or other harm caused by using this software or relying on its output.

Use this software at your own risk. It comes with no warranty.

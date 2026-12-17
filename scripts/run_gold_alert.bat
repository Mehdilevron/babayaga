@echo off
REM ============================================================
REM  Live GOLD sweep-reclaim alerter — leave this running 24/7.
REM  Pings ntfy topic  claude-mt5-alerts-7f3k2  the MOMENT gold
REM  sweeps a session/day level and a 5m candle closes back
REM  inside (your AMD entry trigger). READ-ONLY: never trades.
REM
REM  Start it:  double-click this file, or run it in a Command
REM  Prompt on the VPS. Close the window to stop.
REM ============================================================
cd /d "%~dp0\.."
echo Gold sweep alerter running. Alerts go to ntfy topic claude-mt5-alerts-7f3k2.
echo Checking gold every 60 seconds. Close this window to stop.
:loop
python scripts\gold_sweep_alert.py --once --topic claude-mt5-alerts-7f3k2 --lookback 3 --state "%TEMP%\gold_sweep_state.json"
timeout /t 60 /nobreak >nul
goto loop

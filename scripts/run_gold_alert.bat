@echo off
REM ============================================================
REM  Live GOLD sweep-reclaim alerter (Exness XAUUSD, MT5 feed).
REM  Leave this running on the SAME VPS as MetaTrader 5, logged
REM  into Exness with Algo Trading on. It reads YOUR broker's
REM  gold price, so the levels match your chart to the cent, and
REM  pings ntfy topic  claude-mt5-alerts-7f3k2  the MOMENT gold
REM  sweeps a session/day level and a 5m candle closes back
REM  inside (your AMD entry trigger). READ-ONLY: never trades.
REM
REM  If your account names gold XAUUSDm, set the suffix below.
REM ============================================================
cd /d "%~dp0\.."
set EXNESS_SUFFIX=
echo Gold sweep alerter (Exness MT5) running -> ntfy claude-mt5-alerts-7f3k2
echo Reading XAUUSD%EXNESS_SUFFIX% from the MT5 terminal. Close this window to stop.
:loop
python scripts\gold_sweep_alert.py --once --source mt5 --symbol XAU/USD --suffix "%EXNESS_SUFFIX%" --topic claude-mt5-alerts-7f3k2 --lookback 3 --state "%TEMP%\gold_sweep_state.json"
timeout /t 60 /nobreak >nul
goto loop

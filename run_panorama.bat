@echo off
chcp 65001 >nul
cd /d E:/freqtrade-ema-vwap
echo Generating dashboard, opening browser in 5-10s...
.venv\Scripts\python.exe scripts\panorama_html.py
if errorlevel 1 pause
start "" web\panorama.html

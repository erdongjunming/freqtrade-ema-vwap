@echo off
cd /d E:\freqtrade-ema-vwap
if exist web\panorama.html goto open
echo First run: generating dashboard...
.venv\Scripts\python.exe scripts\panorama_html.py --fast
:open
start "" "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" "file:///E:/freqtrade-ema-vwap/web/panorama.html?t=%RANDOM%"

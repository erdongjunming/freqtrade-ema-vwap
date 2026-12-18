@echo off
cd /d E:\freqtrade-ema-vwap
if exist web\panorama.html goto open
echo First run: generating dashboard...
.venv\Scripts\python.exe scripts\panorama_html.py --fast
if errorlevel 1 goto failed
:open
.venv\Scripts\python.exe scripts\panorama_agent.py --ensure
if errorlevel 1 goto failed
start "" "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" "http://127.0.0.1:18769/panorama.html?t=%RANDOM%"
exit /b 0
:failed
echo BTC dashboard failed to start. Check Python and local port 18769.
pause
exit /b 1

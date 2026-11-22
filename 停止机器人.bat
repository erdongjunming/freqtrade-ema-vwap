@echo off
cd /d E:\freqtrade-ema-vwap
if not exist user_data\.freqtrade mkdir user_data\.freqtrade
echo stop > user_data\.freqtrade\stop
echo Stop signal sent. Bot will exit within a minute.
timeout /t 3 >nul

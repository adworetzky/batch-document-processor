@echo off
title Batch Document Processor
cd /d "%~dp0"

echo ========================================
echo   Batch Document Processor
echo ========================================
echo.

echo Checking dependencies...
python -m pip install -r requirements.txt --quiet
echo Dependencies ready.
echo.

echo Starting app... (your browser will open automatically)
echo Close this window to stop the app.
echo.

python -m streamlit run app.py
pause

@echo off
cd /d "%~dp0"
python run.py --reload %*
if errorlevel 1 pause

@echo off
rem myAISky backend server launcher (works from double-click or any directory)
cd /d "%~dp0"
python -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
if errorlevel 1 pause

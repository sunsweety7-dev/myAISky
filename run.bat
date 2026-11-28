@echo off
rem myAISky 백엔드 서버 실행 (프로젝트 루트에서 실행해도, 더블클릭해도 동작)
cd /d "%~dp0"
python -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
if errorlevel 1 pause

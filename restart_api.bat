@echo off
REM Restart Graph RAG API only (fixes stale /demo and orphan uvicorn workers)

if exist venv\Scripts\python.exe (
    set PYTHON=venv\Scripts\python.exe
    set UVICORN=venv\Scripts\uvicorn.exe
) else (
    set PYTHON=python
    set UVICORN=uvicorn
)

echo Stopping anything on port 8002...
for /f "tokens=5" %%a in ('netstat -aon ^| findstr :8002 ^| findstr LISTENING') do taskkill /F /PID %%a >nul 2>&1
taskkill /F /IM uvicorn.exe >nul 2>&1
for /f "tokens=2" %%a in ('wmic process where "CommandLine like '%%spawn_main%%'" get ProcessId 2^>nul ^| findstr /r "[0-9]"') do taskkill /F /PID %%a >nul 2>&1
timeout /t 2 /nobreak >nul

set API_LOG=api_%RANDOM%.log
echo Starting API (log: %API_LOG%)...
start /B "Graph RAG API" cmd /c "%UVICORN% graph_rag.api:app --host 0.0.0.0 --port 8002 > %API_LOG% 2>&1"
timeout /t 20 /nobreak >nul

%PYTHON% -c "import json,urllib.request,sys;d=json.load(urllib.request.urlopen('http://127.0.0.1:8002/health',timeout=30));sys.exit(0 if d.get('demo_ready') else 1)"
if errorlevel 1 (
    echo [ERROR] API is up but /demo is missing. Check %API_LOG%
    exit /b 1
)

echo [OK] API ready: http://localhost:8002/demo
exit /b 0

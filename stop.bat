@echo off
REM Stop script for Drilling Reports RAG System (Windows)
REM This script stops both the API server and Streamlit UI

echo ========================================
echo  Stopping Drilling Reports RAG System
echo ========================================
echo.

REM Stop processes on port 8002 (API)
echo [1/2] Stopping API server (port 8002)...
for /f "tokens=5" %%a in ('netstat -aon ^| findstr :8002 ^| findstr LISTENING') do (
    taskkill /F /PID %%a >nul 2>&1
)
taskkill /F /IM uvicorn.exe >nul 2>&1
REM Orphan workers left behind when uvicorn --reload parent dies (Windows)
for /f "tokens=2" %%a in ('wmic process where "CommandLine like '%%spawn_main%%'" get ProcessId 2^>nul ^| findstr /r "[0-9]"') do (
    taskkill /F /PID %%a >nul 2>&1
)

REM Stop processes on port 8501 (Streamlit)
echo [2/2] Stopping Streamlit UI (port 8501)...
for /f "tokens=5" %%a in ('netstat -aon ^| findstr :8501 ^| findstr LISTENING') do (
    taskkill /F /PID %%a >nul 2>&1
    if errorlevel 1 (
        echo [WARN] No Streamlit process found on port 8501
    ) else (
        echo [OK] Streamlit UI stopped
    )
)

echo.
echo ========================================
echo  All services stopped
echo ========================================
echo.

pause

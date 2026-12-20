@echo off
REM Start Drilling Reports Graph RAG (Windows)

echo ========================================
echo  Drilling Reports Graph RAG
echo ========================================
echo.

if exist venv\Scripts\python.exe (
    set PYTHON=venv\Scripts\python.exe
    set UVICORN=venv\Scripts\uvicorn.exe
    set STREAMLIT=venv\Scripts\streamlit.exe
) else (
    set PYTHON=python
    set UVICORN=uvicorn
    set STREAMLIT=streamlit
)

echo [1/3] Starting Docker services (Neo4j + Ollama)...
for /f "delims=" %%i in ('%PYTHON% -c "from graph_rag.config import get_settings; print(get_settings().neo4j_uri)"') do set "RAG_NEO4J_URI=%%i"
set "RAG_API_HOST=0.0.0.0"
set "RAG_STREAMLIT_ADDRESS="
if /I "%RAG_NEO4J_URI%"=="bolt://127.0.0.1:7688" (
    set "RAG_API_HOST=127.0.0.1"
    set "RAG_STREAMLIT_ADDRESS=--server.address 127.0.0.1"
    docker compose -f docker-compose.drilling3.yml -p rag-drilling3 up -d
    if not errorlevel 1 docker compose up -d ollama
) else (
    docker compose up -d neo4j ollama
)
if errorlevel 1 (
    echo [ERROR] Failed to start Docker services. Is Docker Desktop running?
    pause
    exit /b 1
)

echo [2/3] Waiting for Neo4j to initialize...
timeout /t 20 /nobreak >nul

echo [3/3] Starting API and Streamlit...
for /f "tokens=5" %%a in ('netstat -aon ^| findstr :8002 ^| findstr LISTENING') do taskkill /F /PID %%a >nul 2>&1
taskkill /F /IM uvicorn.exe >nul 2>&1
for /f "tokens=2" %%a in ('wmic process where "CommandLine like '%%spawn_main%%'" get ProcessId 2^>nul ^| findstr /r "[0-9]"') do taskkill /F /PID %%a >nul 2>&1
for /f "tokens=5" %%a in ('netstat -aon ^| findstr :8501 ^| findstr LISTENING') do taskkill /F /PID %%a >nul 2>&1

set API_LOG=api_%RANDOM%.log
start /B "Graph RAG API" cmd /c "%UVICORN% graph_rag.api:app --host %RAG_API_HOST% --port 8002 > %API_LOG% 2>&1"
timeout /t 15 /nobreak >nul

%PYTHON% -c "import json,urllib.request,sys; d=json.load(urllib.request.urlopen('http://127.0.0.1:8002/health',timeout=20)); sys.exit(0 if d.get('demo_ready') else 1)" >nul 2>&1
if errorlevel 1 (
    echo [WARN] API started but /demo route missing — run stop.bat then start.bat again.
) else (
    echo [OK] API ready with /demo route
)

echo.
echo  API Server:   http://localhost:8002
echo  Demo page:    http://localhost:8002/demo
echo  Streamlit UI: http://localhost:8501
echo.

%STREAMLIT% run streamlit_app.py --server.port 8501 --server.headless true %RAG_STREAMLIT_ADDRESS%

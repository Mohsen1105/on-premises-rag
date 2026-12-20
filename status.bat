@echo off
REM Status check script for Drilling Reports RAG System (Windows)

echo ========================================
echo  RAG System Status Check
echo ========================================
echo.

REM Check Docker Desktop
echo [Docker Desktop]
docker ps >nul 2>&1
if errorlevel 1 (
    echo Status: NOT RUNNING
    echo.
    echo Please start Docker Desktop first!
    goto :END
) else (
    echo Status: Running
)
echo.

REM Check Neo4j
echo [Neo4j Database]
docker ps | findstr ai-neo4j >nul 2>&1
if errorlevel 1 (
    echo Status: STOPPED
    echo Command: docker start ai-neo4j
) else (
    echo Status: Running
    docker exec ai-neo4j cypher-shell -u neo4j -p Mohsen1105$ "MATCH (n:DailyReport) RETURN count(n) as reports" 2>nul | findstr reports
)
echo.

REM Check Ollama
echo [Ollama LLM]
docker ps | findstr ai-ollama >nul 2>&1
if errorlevel 1 (
    echo Status: STOPPED
    echo Command: docker start ai-ollama
) else (
    echo Status: Running
    docker exec ai-ollama ollama list 2>nul | findstr qwen
)
echo.

REM Check API Server
echo [API Server - Port 8002]
netstat -an | findstr :8002 | findstr LISTENING >nul 2>&1
if errorlevel 1 (
    echo Status: STOPPED
    echo URL: http://localhost:8002
) else (
    echo Status: Running
    curl -s http://localhost:8002/health 2>nul
    echo.
)
echo.

REM Check Streamlit UI
echo [Streamlit UI - Port 8501]
netstat -an | findstr :8501 | findstr LISTENING >nul 2>&1
if errorlevel 1 (
    echo Status: STOPPED
    echo URL: http://localhost:8501
) else (
    echo Status: Running
    echo URL: http://localhost:8501
)
echo.

:END
echo ========================================
echo  End of Status Check
echo ========================================
echo.
pause

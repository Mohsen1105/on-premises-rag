#!/bin/bash
# Start Drilling Reports Graph RAG (Linux/Mac)

set -e

echo "========================================"
echo " Drilling Reports Graph RAG"
echo "========================================"

if [ -f .env ]; then
  set -a
  source .env
  set +a
fi

API_PORT="${API_PORT:-8002}"

echo "[1/3] Starting Docker services (Neo4j + Ollama)..."
API_HOST=0.0.0.0
STREAMLIT_ADDRESS=()
if [ "${NEO4J_URI:-}" = "bolt://127.0.0.1:7688" ]; then
  API_HOST=127.0.0.1
  STREAMLIT_ADDRESS=(--server.address 127.0.0.1)
  docker compose -f docker-compose.drilling3.yml -p rag-drilling3 up -d
  docker compose up -d ollama
else
  docker compose up -d neo4j ollama
fi

echo "[2/3] Waiting for Neo4j..."
sleep 15

echo "[3/3] Starting API and Streamlit..."
for port in "$API_PORT" 8501; do
  if lsof -Pi :"$port" -sTCP:LISTEN -t &>/dev/null; then
    kill -9 "$(lsof -t -i:"$port")" 2>/dev/null || true
  fi
done

uvicorn graph_rag.api:app --host "$API_HOST" --port "$API_PORT" --reload > api.log 2>&1 &
API_PID=$!
sleep 5

echo ""
echo " API Server:   http://localhost:$API_PORT"
echo " Streamlit UI: http://localhost:8501"
echo ""

trap "kill $API_PID 2>/dev/null; exit" INT TERM
streamlit run streamlit_app.py --server.port 8501 --server.headless true "${STREAMLIT_ADDRESS[@]}"

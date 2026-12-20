#!/bin/bash
# Stop Drilling Reports Graph RAG (Linux/Mac)

API_PORT="${API_PORT:-8002}"

echo "Stopping API (port $API_PORT)..."
if lsof -Pi :"$API_PORT" -sTCP:LISTEN -t &>/dev/null; then
    kill -9 "$(lsof -t -i:"$API_PORT")" 2>/dev/null
    echo "API stopped"
fi

echo "Stopping Streamlit (port 8501)..."
if lsof -Pi :8501 -sTCP:LISTEN -t &>/dev/null; then
    kill -9 "$(lsof -t -i:8501)" 2>/dev/null
    echo "Streamlit stopped"
fi

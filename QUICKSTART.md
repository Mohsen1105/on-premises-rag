# Drilling Reports RAG System - Quick Start Guide

## 🚀 Running the Application

### Windows

**Start the app:**
```bash
start.bat
```

**Stop the app:**
```bash
stop.bat
```

### Linux/Mac

**Start the app:**
```bash
./start.sh
```

**Stop the app:**
```bash
./stop.sh
```

---

## 🌐 Access the Application

Once started, open your browser and navigate to:

**Streamlit UI**: http://localhost:8501

The API server runs automatically on http://localhost:8002

---

## 📋 Prerequisites

Before running the app, ensure:

1. ✅ **Docker Desktop is running**
2. ✅ **Python 3.12** installed with all dependencies
3. ✅ **Stop Windows Ollama** if running (Docker Ollama will be used)

### Install Python Dependencies (First Time Only)

Activate the project venv and install into it (not system Python):

```bash
venv\Scripts\activate          # Windows
pip install -r requirements.txt
```

### Configure `.env`

Your `.env` must include Graph RAG settings (see `.env.example`):

```
NEO4J_PASSWORD=your-password
API_PORT=8002
```

Without `NEO4J_PASSWORD`, Neo4j will fail to start (`Invalid value for NEO4J_AUTH: 'neo4j/'`).

---

## 🎯 Using the Application

### 1. Answer Mode Selection

In the sidebar, choose your answer mode:

- **📋 Simple (Rule-based)**:
  - Fast responses
  - Rule-based answer generation
  - Always available

- **🧠 LLM (AI-powered)**:
  - Intelligent analysis using Qwen 2.5 (7B model)
  - Detailed insights from drilling reports
  - Takes longer but provides expert-level answers

### 2. Search for Drilling Reports

Enter your question in the search box:

**Example queries:**
- "What drilling problems occurred with stuck pipe?"
- "What was the mud weight when drilling at depths over 2000m?"
- "Which wells had issues with mud losses?"
- "Show me reports about circulation problems"

### 3. Advanced Filters (Optional)

Expand "Advanced Filters" in the sidebar to filter by:
- Well Code (e.g., PZ-062)
- Date Range
- Maximum Results (5-50)

### 4. View Results

Results are displayed in three formats:
- **📋 List View**: Expandable cards with full summaries
- **📊 Chart View**: Visual analytics with Plotly
- **📄 Table View**: Tabular format with full details

### 5. Export Data

Click the download button to export results as CSV.

---

## 🔧 Troubleshooting

### Docker Issues

**Problem**: "Docker Desktop is not running"
- **Solution**: Start Docker Desktop and wait for it to fully initialize

### Port Already in Use

**Problem**: Port 8002 or 8501 already in use
- **Solution**: Run the stop script first, then start again

### Neo4j Connection Error

**Problem**: "Failed to connect to Neo4j"
- **Solution**:
  1. Check Docker Desktop is running
  2. Start Neo4j container: `docker start ai-neo4j`
  3. Wait 15 seconds for Neo4j to initialize
  4. Restart the application

### Ollama LLM Not Working

**Problem**: LLM mode falls back to simple mode
- **Solution**:
  1. Stop Windows Ollama service if running
  2. Check Docker Ollama is running: `docker start ai-ollama`
  3. Verify models available: `docker exec ai-ollama ollama list`

### Timeout Errors

**Problem**: "Read timed out" error
- **Explanation**: LLM generation can take 1-2 minutes for complex queries
- **Solution**:
  - Wait for the request to complete (timeouts set to 3 minutes)
  - Use Simple mode for faster responses
  - Reduce "Max Results" in filters

---

## 📊 System Architecture

```
┌─────────────────┐
│  Streamlit UI   │  Port 8501 (You interact here)
│  (Frontend)     │
└────────┬────────┘
         │
         ▼
┌─────────────────┐
│  FastAPI        │  Port 8002 (Graph RAG API)
│  (Backend)      │
└────────┬────────┘
         │
    ┌────┴────┬──────────┐
    ▼         ▼          ▼
┌────────┐ ┌────────┐ ┌────────────┐
│ Neo4j  │ │ Ollama │ │ Sentence   │
│ Graph  │ │  LLM   │ │ Transformers│
│ +Vector│ │        │ │  (embed)   │
└────────┘ └────────┘ └────────────┘
  7687      11434
```

---

## 📁 Important Files

- `start.bat` / `start.sh`: Start the application
- `stop.bat` / `stop.sh`: Stop the application
- `graph_rag/` — API package (config, query service, embeddings)
- `pipeline/` — relational DB → CSV → Neo4j → embeddings
- `rag_query_api.py` — uvicorn entry point (backward compatible)
- `streamlit_app.py` — Streamlit UI
- `docker-compose.yml` — Neo4j + Ollama only
- `api.log`: API server logs (created when running)

---

## 🔒 Security Notes

- The system runs entirely on-premises
- No data leaves your local machine
- Default Neo4j password: `Mohsen1105$` (change in docker-compose.yml)
- API runs on localhost only by default

---

## 📚 Data

- **609,700 daily drilling reports** indexed with embeddings
- **384-dimensional vectors** using all-MiniLM-L6-v2 model
- **Vector similarity search** with 0.83-0.87 relevance scores
- **Full summaries** with metadata (well code, date, depth, mud type, etc.)

---

## 🎓 Additional Resources

- **Full Documentation**: See `RAG_SYSTEM_README.md`
- **Streamlit Guide**: See `STREAMLIT_UI_GUIDE.md`
- **Embeddings Info**: See `EMBEDDINGS_README.md`
- **Project Overview**: See `README.md`

---

## 🆘 Support

If you encounter issues:

1. Check the logs: `api.log`
2. Verify Docker containers: `docker ps`
3. Test API health: `curl http://localhost:8002/health`
4. Review this guide's troubleshooting section

---

**Happy Searching! 🛢️**

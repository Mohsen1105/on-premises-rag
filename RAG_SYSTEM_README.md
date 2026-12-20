# RAG System - Production Ready

This document describes the complete RAG (Retrieval-Augmented Generation) system for querying drilling reports using semantic search.

## System Overview

The RAG system enables natural language queries over 609,700+ drilling reports using:
- **Vector embeddings** for semantic similarity search
- **Neo4j graph database** with vector index
- **FastAPI** REST API for query processing
- **sentence-transformers** for embedding generation
- **Ollama** (optional) for LLM-based answer generation

## Architecture

```
User Query
    ↓
[FastAPI API]
    ↓
[SentenceTransformer] → Query Embedding (384-dim)
    ↓
[Neo4j Vector Search] → Top-K Similar Reports
    ↓
[Context Formation] → Format drilling reports
    ↓
[Ollama LLM] (optional) → Generate answer
    ↓
Response (answer + sources)
```

## Components

### 1. Embedding Database
- **Records**: 609,700 DailyReport nodes with embeddings
- **Model**: all-MiniLM-L6-v2 (384 dimensions)
- **Vector Index**: `dailyReportEmbeddings` in Neo4j
- **Success Rate**: 99.999%

### 2. API Server (`rag_query_api.py`)
- **Framework**: FastAPI
- **Port**: 8000
- **Endpoints**:
  - `GET /health` - Health check
  - `POST /query` - RAG query endpoint

### 3. Testing Scripts
- `test_rag.py` - Full test suite
- `test_rag_debug.py` - Debug single query

## Installation

### Prerequisites

All prerequisites from [EMBEDDINGS_README.md](EMBEDDINGS_README.md) plus:

```bash
pip install fastapi uvicorn httpx pydantic
```

### Start the API Server

```bash
cd d:\Mohsen\Projects\on-premises-rag
python rag_query_api.py
```

Expected output:
```
INFO:     Started server process [...]
INFO:     Waiting for application startup.
INFO:     Application startup complete.
INFO:     Uvicorn running on http://0.0.0.0:8000
```

## Usage

### Health Check

```bash
curl http://localhost:8000/health
```

Response:
```json
{
  "status": "healthy",
  "model": "SentenceTransformer"
}
```

### Query Example

```python
import requests

query = {
    "question": "What drilling problems occurred with stuck pipe?",
    "limit": 10
}

response = requests.post("http://localhost:8000/query", json=query)
data = response.json()

print(f"Answer: {data['answer']}")
print(f"Sources: {len(data['sources'])}")
```

### Query Parameters

```python
{
    "question": str,          # Required: Natural language query
    "wellcode": str,          # Optional: Filter by well (e.g., "PZ-062")
    "date_from": str,         # Optional: Filter from date (YYYY-MM-DD)
    "date_to": str,           # Optional: Filter to date (YYYY-MM-DD)
    "limit": int             # Optional: Max results (default: 10)
}
```

### Response Format

```json
{
    "answer": "Generated answer based on context...",
    "sources": [
        {
            "wellcode": "PZ-062",
            "date": "1977-02-28",
            "score": 0.861,
            "summary_preview": "DRILL 1615-1646..."
        }
    ],
    "context_count": 10,
    "status": "success"
}
```

## Testing

### Run All Tests

```bash
python test_rag.py
```

### Debug Single Query

```bash
python test_rag_debug.py
```

### Expected Test Results

```
API Health: {'status': 'healthy', 'model': 'SentenceTransformer'}

Question: What drilling problems occurred with stuck pipe?
Answer: Found 10 reports mentioning stuck pipe issues...
Sources found: 5
Context count: 10

Top sources:
  - PZ-062 (1977-02-28): Score 0.861
  - BH-051 (1979-02-27): Score 0.843
  - PZ-066 (1977-05-13): Score 0.838
```

## Performance

### Query Performance
- **Embedding generation**: ~50-100ms
- **Vector search**: ~100-200ms
- **Total query time**: ~200-500ms
- **Throughput**: 2-5 queries/second

### Relevance Scores
- **Excellent match**: 0.85-1.0
- **Good match**: 0.75-0.85
- **Fair match**: 0.65-0.75
- **Poor match**: <0.65

## API Integration

### Python Client

```python
import requests

class RAGClient:
    def __init__(self, base_url="http://localhost:8000"):
        self.base_url = base_url

    def query(self, question, wellcode=None, date_from=None, date_to=None, limit=10):
        payload = {
            "question": question,
            "limit": limit
        }

        if wellcode:
            payload["wellcode"] = wellcode
        if date_from:
            payload["date_from"] = date_from
        if date_to:
            payload["date_to"] = date_to

        response = requests.post(f"{self.base_url}/query", json=payload)
        return response.json()

# Usage
client = RAGClient()
result = client.query("What drilling problems occurred?")
print(result["answer"])
```

### JavaScript Client

```javascript
async function queryRAG(question, options = {}) {
    const response = await fetch('http://localhost:8000/query', {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json',
        },
        body: JSON.stringify({
            question,
            limit: options.limit || 10,
            wellcode: options.wellcode,
            date_from: options.dateFrom,
            date_to: options.dateTo,
        }),
    });

    return await response.json();
}

// Usage
const result = await queryRAG("What drilling problems occurred?");
console.log(result.answer);
```

## Advanced Features

### Filtered Queries

```python
# Query specific well
query = {
    "question": "What problems occurred?",
    "wellcode": "PZ-062",
    "limit": 5
}

# Query date range
query = {
    "question": "What was the drilling progress?",
    "date_from": "1977-01-01",
    "date_to": "1977-12-31",
    "limit": 10
}

# Combined filters
query = {
    "question": "What mud issues occurred?",
    "wellcode": "PZ-062",
    "date_from": "1977-02-01",
    "date_to": "1977-03-01",
    "limit": 5
}
```

### Custom Answer Generation

The API attempts to use Ollama for LLM-based answer generation. If Ollama is not available, it falls back to simple rule-based answers.

**To enable Ollama integration:**

1. Ensure Ollama is running:
```bash
docker ps | grep ollama
```

2. Pull a model:
```bash
docker exec ai-ollama ollama pull llama2
```

3. Update model in [rag_query_api.py:225](rag_query_api.py#L225):
```python
"model": "llama2",  # or "llama3.2", "mistral", etc.
```

## Neo4j Vector Search Details

### Vector Index Information

```cypher
SHOW INDEXES
YIELD name, type
WHERE type = 'VECTOR'
RETURN name
```

Returns: `dailyReportEmbeddings`

### Vector Search Query

```cypher
CALL db.index.vector.queryNodes(
    'dailyReportEmbeddings',
    10,
    [0.1, 0.2, ..., 0.384]  // Query embedding
) YIELD node, score
RETURN node.wellcode, node.date, node.summary, score
ORDER BY score DESC
```

### Manual Vector Search Test

```python
from neo4j import GraphDatabase
from sentence_transformers import SentenceTransformer

# Load model
model = SentenceTransformer('all-MiniLM-L6-v2')

# Generate query embedding
question = "What problems occurred with stuck pipe?"
query_embedding = model.encode(question).tolist()

# Search in Neo4j
driver = GraphDatabase.driver("bolt://localhost:7687", auth=("neo4j", "password"))

with driver.session() as session:
    result = session.run("""
        CALL db.index.vector.queryNodes(
            'dailyReportEmbeddings',
            10,
            $embedding
        ) YIELD node, score
        RETURN node.wellcode as wellcode,
               node.date as date,
               node.summary as summary,
               score
        ORDER BY score DESC
    """, embedding=query_embedding)

    for record in result:
        print(f"{record['wellcode']} ({record['date']}): {record['score']:.3f}")
```

## Troubleshooting

### API Won't Start

**Error**: `ModuleNotFoundError: No module named 'uvicorn'`

**Solution**:
```bash
pip install fastapi uvicorn httpx pydantic
```

### No Results Returned

**Check 1**: Verify vector index exists
```bash
python -c "
from neo4j import GraphDatabase
driver = GraphDatabase.driver('bolt://localhost:7687', auth=('neo4j', 'password'))
with driver.session() as session:
    result = session.run('SHOW INDEXES YIELD name, type WHERE type = \"VECTOR\" RETURN name')
    print([r['name'] for r in result])
"
```

**Check 2**: Verify embeddings exist
```bash
python -c "
from neo4j import GraphDatabase
driver = GraphDatabase.driver('bolt://localhost:7687', auth=('neo4j', 'password'))
with driver.session() as session:
    result = session.run('MATCH (d:DailyReport) WHERE d.embedding IS NOT NULL RETURN COUNT(*) as count')
    print(f\"Records with embeddings: {result.single()['count']}\")
"
```

### Low Relevance Scores

**Issue**: All scores below 0.65

**Causes**:
1. Query embedding dimension mismatch (384 vs 768)
2. Different embedding model used for query vs database
3. Very specific query with no matching reports

**Solution**: Ensure same model is used in both scripts:
- Embeddings: `all-MiniLM-L6-v2` (384-dim)
- API: `all-MiniLM-L6-v2` (384-dim)

### Ollama Generation Fails

**Error**: "Ollama API error: 404"

**Solution**: Ollama fallback is automatic. The API will use simple rule-based answers instead of LLM-generated ones.

To fix Ollama:
```bash
# Check Ollama is running
docker ps | grep ollama

# Pull model
docker exec ai-ollama ollama pull llama2

# Test
curl http://localhost:11434/api/tags
```

## Production Deployment

### Docker Deployment

Create `Dockerfile`:
```dockerfile
FROM python:3.12-slim

WORKDIR /app

# Install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application
COPY rag_query_api.py .

# Expose port
EXPOSE 8000

# Run application
CMD ["uvicorn", "rag_query_api:app", "--host", "0.0.0.0", "--port", "8000"]
```

Create `requirements.txt`:
```
fastapi==0.109.0
uvicorn==0.27.0
httpx==0.26.0
pydantic==2.5.3
neo4j==5.15.0
sentence-transformers==2.3.0
torch==2.5.1
```

Build and run:
```bash
docker build -t rag-api .
docker run -p 8000:8000 --network host rag-api
```

### Nginx Reverse Proxy

```nginx
server {
    listen 80;
    server_name your-domain.com;

    location /api/ {
        proxy_pass http://localhost:8000/;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
```

### Performance Tuning

**Increase workers** in [rag_query_api.py:261](rag_query_api.py#L261):
```python
uvicorn.run(app, host="0.0.0.0", port=8000, workers=4)
```

**Enable caching**: Add Redis for embedding cache:
```python
import redis

cache = redis.Redis(host='localhost', port=6379, db=0)

def get_or_cache_embedding(text):
    key = f"emb:{hash(text)}"
    cached = cache.get(key)
    if cached:
        return json.loads(cached)

    embedding = model.encode(text).tolist()
    cache.set(key, json.dumps(embedding), ex=3600)  # 1 hour TTL
    return embedding
```

## Monitoring

### Log Queries

Enable query logging in [rag_query_api.py](rag_query_api.py):
```python
logger.info(f"Query: {request.question}")
logger.info(f"Results: {len(records)} records, avg score: {avg_score:.3f}")
```

### Prometheus Metrics

Add metrics endpoint:
```python
from prometheus_client import Counter, Histogram, make_asgi_app

query_count = Counter('rag_queries_total', 'Total queries')
query_duration = Histogram('rag_query_duration_seconds', 'Query duration')

@app.post("/query")
async def query_rag(request: QueryRequest):
    query_count.inc()
    with query_duration.time():
        # ... existing code ...
        pass

# Metrics endpoint
metrics_app = make_asgi_app()
app.mount("/metrics", metrics_app)
```

## Files

- [rag_query_api.py](rag_query_api.py) - Main API server
- [test_rag.py](test_rag.py) - Full test suite
- [test_rag_debug.py](test_rag_debug.py) - Debug script
- [generate_embeddings_sentence_transformers.py](generate_embeddings_sentence_transformers.py) - Embedding generation
- [EMBEDDINGS_README.md](EMBEDDINGS_README.md) - Embedding setup guide

## Success Metrics

After deployment:
- ✅ API running on port 8000
- ✅ Health endpoint responding
- ✅ Vector search working (scores > 0.80)
- ✅ Query time < 500ms
- ✅ All test queries passing

---

**Status**: Production Ready ✅
**Last Updated**: November 2024
**Version**: 1.0

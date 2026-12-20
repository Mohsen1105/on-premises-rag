# Streamlit UI Guide

## Overview

Professional web interface for querying your drilling reports RAG system with visual analytics and advanced filtering.

## Access

**URL**: http://localhost:8501

**Requirements**:
- RAG API running on port 8000
- Streamlit installed (`pip install streamlit plotly`)

## Features

### 1. 🔎 Search Interface
- **Natural Language Queries**: Ask questions in plain English
- **Real-time Search**: Results appear in seconds
- **Query History**: Quick access to recent queries
- **Example Queries**: Pre-built examples to get started

### 2. 🔍 Advanced Filters

Located in the left sidebar:
- **Well Code Filter**: Search specific wells (e.g., "PZ-062")
- **Date Range Filter**: Filter by date range
- **Result Limit**: Control number of results (5-50)

### 3. 📊 Multiple View Modes

#### List View
- Card-based layout with source details
- Color-coded relevance scores:
  - 🟢 Green: Excellent match (≥0.85)
  - 🟡 Orange: Good match (0.75-0.85)
  - 🔴 Red: Fair match (<0.75)
- Well code, date, and summary preview

#### Chart View
- **Bar Chart**: Relevance scores by well
- **Pie Chart**: Score distribution (High/Medium/Low)
- Interactive hover details

#### Table View
- Sortable data table
- All source information in structured format
- **Download CSV**: Export results for analysis

### 4. 💬 Answer Display
- AI-generated or rule-based answers
- Context from top-matching reports
- Source citations

### 5. 📈 Metrics Dashboard
- Total sources found
- Sources displayed
- Average relevance score

## Usage Examples

### Basic Query
1. Enter question: "What drilling problems occurred with stuck pipe?"
2. Click **Search**
3. View results in preferred format

### Filtered Query
1. Open **Advanced Filters** in sidebar
2. Set **Well Code**: PZ-062
3. Set **Date Range**: 1977-01-01 to 1977-12-31
4. Enter question: "What problems occurred?"
5. Click **Search**

### Using Query History
1. Previous queries appear in sidebar
2. Click any query to re-run it
3. Click **Clear History** to reset

### Example Queries (Click to Try)
- "What drilling problems occurred with stuck pipe?"
- "What was the mud weight when drilling at depths over 2000m?"
- "Which wells had issues with mud losses?"
- "What bit types were used in well PZ-062?"
- "Show me reports about circulation problems"

## UI Components

### Header Section
- Status indicator (API connection)
- Search bar
- Action buttons (Search, Clear)

### Sidebar
- Query settings
- Advanced filters
- Query history
- Example queries

### Results Section
- Metrics cards
- Answer box
- Tabbed views (List/Chart/Table)
- Source cards with metadata

### Footer
- System information
- Database stats

## Customization

### Change Port

Edit command in startup:
```bash


```

### Disable Usage Stats

Create `.streamlit/config.toml`:
```toml
[browser]
gatherUsageStats = false
```

### Custom Theme

Add to `.streamlit/config.toml`:
```toml
[theme]
primaryColor = "#1f77b4"
backgroundColor = "#ffffff"
secondaryBackgroundColor = "#f0f2f6"
textColor = "#262730"
font = "sans serif"
```

## Keyboard Shortcuts

- **Ctrl+Enter**: Submit search (when in text area)
- **R**: Rerun app
- **C**: Clear cache

## Performance Tips

1. **Limit Results**: Use slider to control number of sources
2. **Specific Filters**: Add well code or date range to narrow search
3. **Cache Responses**: Results are cached in session

## Troubleshooting

### UI Won't Load

**Check**:
```bash
# Ensure API is running
curl http://localhost:8000/health

# Check Streamlit is running
curl http://localhost:8501
```

**Solution**: Restart both services

### "API Not Running" Error

**Check API**:
```bash
python rag_query_api.py
```

Wait for: `Uvicorn running on http://0.0.0.0:8000`

### Slow Performance

**Solutions**:
1. Reduce result limit (10 instead of 50)
2. Add filters to narrow search
3. Check API logs for bottlenecks

### UI Crashes

**Restart**:
```bash
# Stop Streamlit
Ctrl+C

# Clear cache
streamlit cache clear

# Restart
streamlit run streamlit_app.py
```

## Development

### File Structure
```
streamlit_app.py           # Main UI application
rag_query_api.py          # Backend API (must be running)
.streamlit/               # Configuration (optional)
  ├── config.toml         # Theme and settings
  └── secrets.toml        # API keys (if needed)
```

### Adding Features

**Example: Add new metric**

```python
# In streamlit_app.py, metrics section
with col4:
    st.markdown('<div class="metric-card">', unsafe_allow_html=True)
    processing_time = results.get('processing_time', 0)
    st.metric("⚡ Query Time", f"{processing_time:.2f}s")
    st.markdown('</div>', unsafe_allow_html=True)
```

**Example: Add new filter**

```python
# In sidebar, advanced filters
rig_filter = st.text_input(
    "Rig Name",
    placeholder="e.g., RIG-001",
    help="Filter by rig name"
)

# Pass to API
results = query_rag_api(
    question=query_text,
    rig=rig_filter if rig_filter else None,
    ...
)
```

## Production Deployment

### Docker Deployment

Create `Dockerfile.streamlit`:
```dockerfile
FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY streamlit_app.py .

EXPOSE 8501

CMD ["streamlit", "run", "streamlit_app.py", "--server.port=8501", "--server.headless=true"]
```

Build and run:
```bash
docker build -f Dockerfile.streamlit -t rag-ui .
docker run -p 8501:8501 --network host rag-ui
```

### Nginx Reverse Proxy

```nginx
server {
    listen 80;
    server_name your-domain.com;

    location / {
        proxy_pass http://localhost:8501;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
```

### Environment Variables

Set API URL for production:

```python
# In streamlit_app.py
import os

API_BASE_URL = os.getenv("RAG_API_URL", "http://localhost:8000")
```

Then:
```bash
export RAG_API_URL=http://your-api-server:8000
streamlit run streamlit_app.py
```

## Screenshots

### Main Interface
- Clean search bar
- Query history sidebar
- Example queries

### Results View
- List view with colored scores
- Chart visualizations
- Downloadable table

### Filters
- Well code input
- Date range pickers
- Result limit slider

## Quick Start Commands

```bash
# Start API (Terminal 1)
python rag_query_api.py

# Start UI (Terminal 2)
streamlit run streamlit_app.py

# Access UI
# Open browser: http://localhost:8501
```

## Advanced Features

### Session State
- Query history persists during session
- Current results cached
- Filter settings remembered

### Data Export
- Download results as CSV
- Includes all metadata
- Timestamped filenames

### Visual Analytics
- Real-time score distribution
- Comparative well analysis
- Interactive charts with Plotly

## Support

**Check logs**:
```bash
# Streamlit logs
# Visible in terminal where streamlit is running

# API logs
# Check terminal running rag_query_api.py
```

**Clear cache**:
```bash
streamlit cache clear
```

**Reset app**:
```bash
# In browser, press 'R' or click "Rerun"
```

## Files

- [streamlit_app.py](streamlit_app.py) - Main UI application
- [rag_query_api.py](rag_query_api.py) - Backend API
- [RAG_SYSTEM_README.md](RAG_SYSTEM_README.md) - API documentation

---

**Status**: Production Ready ✅
**Last Updated**: November 2024
**Port**: 8501
**Dependencies**: streamlit, plotly, pandas, requests

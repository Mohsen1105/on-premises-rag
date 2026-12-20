"""Backward-compatible entry point for uvicorn."""

from graph_rag.api import app

if __name__ == "__main__":
    import uvicorn

    from graph_rag.config import get_settings

    settings = get_settings()
    uvicorn.run(app, host=settings.api_host, port=settings.api_port, log_level="info")

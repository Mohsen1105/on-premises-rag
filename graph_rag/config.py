import os
from dataclasses import dataclass
from datetime import datetime, time
from functools import lru_cache

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


@dataclass(frozen=True)
class Settings:
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: str = "change-me"
    ollama_host: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5:7b-instruct"
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_dimensions: int = 384
    vector_index_name: str = "dailyReportEmbeddings"
    api_host: str = "0.0.0.0"
    api_port: int = 8002
    rdbms_conn_string: str = ""
    drilling3_sync_enabled: bool = False
    # Daily refresh time, HH:MM in Tehran
    drilling3_sync_time: time = time(7)
    # Tag for user-submitted data; when set, queries only search this dataset (public demo site)
    graph_dataset: str = ""
    ingest_api_key: str = ""
    # Admin key guarding object CRUD endpoints (create/edit/delete custom objects)
    admin_api_key: str = ""
    # Dataset tag applied to manually created objects in the private graph
    manual_dataset: str = ""
    # Allow guarded edits/deletes of DDR-derived nodes (Well, DailyReport, ...)
    allow_ddr_edit: bool = False
    # Require every newly created object to link to at least one existing node
    require_object_link: bool = True


def _sync_time(value: str) -> time:
    try:
        return datetime.strptime(value.strip() or "07:00", "%H:%M").time()
    except ValueError:
        raise ValueError(f"DRILLING3_SYNC_TIME must be HH:MM, for example 03:00, not {value!r}") from None


def _load_settings() -> Settings:
    return Settings(
        neo4j_uri=os.getenv("NEO4J_URI", "bolt://localhost:7687"),
        neo4j_user=os.getenv("NEO4J_USER", "neo4j"),
        neo4j_password=os.getenv("NEO4J_PASSWORD", "change-me"),
        ollama_host=os.getenv("OLLAMA_HOST", "http://localhost:11434"),
        ollama_model=os.getenv("OLLAMA_MODEL", "qwen2.5:7b-instruct"),
        embedding_model=os.getenv("EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2"),
        embedding_dimensions=int(os.getenv("EMBEDDING_DIMENSIONS", "384")),
        vector_index_name=os.getenv("VECTOR_INDEX_NAME", "dailyReportEmbeddings"),
        api_host=os.getenv("API_HOST", "0.0.0.0"),
        api_port=int(os.getenv("API_PORT", "8002")),
        rdbms_conn_string=os.getenv("RDBMS_CONN_STRING", ""),
        drilling3_sync_enabled=os.getenv("DRILLING3_SYNC_ENABLED", "").strip().lower() in ("1", "true", "yes", "on"),
        drilling3_sync_time=_sync_time(os.getenv("DRILLING3_SYNC_TIME", "")),
        graph_dataset=os.getenv("GRAPH_DATASET", "").strip(),
        ingest_api_key=os.getenv("INGEST_API_KEY", "").strip(),
        admin_api_key=os.getenv("ADMIN_API_KEY", "").strip(),
        manual_dataset=os.getenv("MANUAL_DATASET", "").strip(),
        allow_ddr_edit=os.getenv("ALLOW_DDR_EDIT", "").strip().lower() in ("1", "true", "yes", "on"),
        require_object_link=os.getenv("REQUIRE_OBJECT_LINK", "true").strip().lower() in ("1", "true", "yes", "on"),
    )


@lru_cache
def get_settings() -> Settings:
    return _load_settings()

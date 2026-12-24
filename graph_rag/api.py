import logging
import os
import secrets
from contextlib import asynccontextmanager
from ipaddress import ip_address
from pathlib import Path

import asyncio

from fastapi import Depends, FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from graph_rag.config import get_settings
from graph_rag.cypher_guard import ensure_read_only_cypher, read_session
from graph_rag.ingest_models import BatchIngestRequest, IngestResult, IngestSubmission
from graph_rag.ingest_service import ingest_batch, ingest_submission
from graph_rag.neo4j_client import close_driver, get_driver
from graph_rag.object_models import (
    LinkInput,
    ObjectCreate,
    ObjectUpdate,
    ObjectValidationError,
)
from graph_rag.object_schema import registry_as_dict
from graph_rag.object_service import (
    ObjectNotFoundError,
    ObjectPermissionError,
    create_object,
    delete_object,
    get_object,
    import_objects_csv,
    link_objects,
    list_objects,
    unlink_objects,
    update_object,
)
from graph_rag.oilai_evidence_contract import (
    CONTRACT_VERSION as OILAI_EVIDENCE_CONTRACT,
    OILAIReadEvidenceRequest,
    OILAIReadEvidenceResponse,
    query_oilai_graph_evidence,
)
from graph_rag.oilai_read import (
    list_oilai_daily_reports,
    list_oilai_event_candidates,
    list_oilai_formation_facts,
    list_oilai_knowledge_evidence,
    list_oilai_operation_blocks,
    list_oilai_wells,
)
from graph_rag.query_service import QueryRequest, QueryResponse, process_query
from graph_rag.llm import generate_answer_ollama, generate_cypher_query, warmup_ollama

from graph_rag.file_ingest import FileParseError, all_templates
from graph_rag.request_context import clear_request_dataset, set_request_dataset
from graph_rag.sample_data import list_samples
from graph_rag.session_service import (
    cleanup_expired_sessions,
    end_session,
    get_session_graph,
    get_session_preview,
    ingest_session_item,
    ingest_uploaded_file,
    load_sample_dataset,
    session_dataset,
    session_state,
    start_session,
)
from graph_rag.well_profile import get_well_profile, get_wells_map
from graph_rag.wells import search_well_codes

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

_PUBLIC_DIR = Path(__file__).resolve().parent.parent / "public"
_SUBMIT_HTML = _PUBLIC_DIR / "submit.html"
_DEMO_HTML = _PUBLIC_DIR / "demo-session.html"


def _client_is_loopback(request: Request) -> bool:
    """True for a caller on this machine (TestClient counts as local)."""
    client_host = request.client.host if request.client else ""
    try:
        return ip_address(client_host).is_loopback
    except ValueError:
        return client_host in {"localhost", "testclient"}


def _serves_private_graph() -> bool:
    """A deployment without GRAPH_DATASET answers from the whole private graph (for example Drilling3)."""
    return not get_settings().graph_dataset


def _verify_ingest_key(x_ingest_key: str | None = Header(default=None)) -> None:
    settings = get_settings()
    if settings.ingest_api_key and x_ingest_key != settings.ingest_api_key:
        raise HTTPException(status_code=401, detail="Invalid or missing X-Ingest-Key header")


def _verify_persistent_ingest(
    request: Request,
    x_ingest_key: str | None = Header(default=None),
) -> None:
    """Persistent ingest writes into the graph. On a private graph an unset INGEST_API_KEY means this machine only."""
    if get_settings().ingest_api_key:
        _verify_ingest_key(x_ingest_key)
        return
    if _serves_private_graph() and not _client_is_loopback(request):
        raise HTTPException(status_code=503, detail="INGEST_API_KEY is not configured")


def _verify_admin_key(
    request: Request,
    x_admin_key: str | None = Header(default=None),
) -> str:
    """Guard object CRUD endpoints. Returns the actor label for audit.

    With ADMIN_API_KEY unset, only callers on this machine (the local Streamlit editor) may edit objects.
    """
    settings = get_settings()
    if settings.admin_api_key:
        if not secrets.compare_digest(x_admin_key or "", settings.admin_api_key):
            raise HTTPException(status_code=401, detail="Invalid or missing X-Admin-Key header")
    elif not _client_is_loopback(request):
        raise HTTPException(status_code=503, detail="ADMIN_API_KEY is not configured")
    return "admin"


def _verify_query_token(
    request: Request,
    authorization: str | None = Header(default=None),
) -> None:
    """Questions over the private graph need QUERY_API_TOKEN as a bearer token.

    Without a configured token only callers on this machine may ask. A public deployment (GRAPH_DATASET set)
    keeps its open demo queries, which see only that dataset.
    """
    if not _serves_private_graph():
        return
    expected = os.getenv("QUERY_API_TOKEN", "").strip()
    if not expected:
        if _client_is_loopback(request):
            return
        raise HTTPException(status_code=503, detail="QUERY_API_TOKEN is not configured")
    scheme, separator, supplied = (authorization or "").partition(" ")
    if not separator or scheme.lower() != "bearer" or not secrets.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Invalid or missing bearer token")


def _query_auth_mode() -> str:
    if not _serves_private_graph():
        return "open_public_dataset"
    return "bearer" if os.getenv("QUERY_API_TOKEN", "").strip() else "loopback_only"


def _verify_drilling3_sync_access(
    request: Request,
    x_admin_key: str | None = Header(default=None),
    x_drilling3_sync: str | None = Header(default=None),
) -> None:
    if x_drilling3_sync != "local-app":
        raise HTTPException(status_code=403, detail="Drilling3 synchronization requires the app header")
    expected = get_settings().admin_api_key
    if expected:
        if not secrets.compare_digest(x_admin_key or "", expected):
            raise HTTPException(status_code=401, detail="Invalid or missing X-Admin-Key header")
        return
    try:
        loopback = ip_address(request.client.host).is_loopback if request.client else False
    except ValueError:
        loopback = False
    if not loopback:
        raise HTTPException(status_code=403, detail="Drilling3 synchronization is available locally")
    if request.method == "POST" and request.headers.get("origin"):
        raise HTTPException(status_code=403, detail="Use the local app to request synchronization")


def _verify_oilai_evidence_token(
    request: Request,
    authorization: str | None = Header(default=None),
) -> None:
    """Require a bearer token remotely; allow tokenless access only from loopback."""
    expected = os.getenv("OILAI_READ_TOKEN", "").strip()
    client_host = request.client.host if request.client else ""
    try:
        loopback = ip_address(client_host).is_loopback
    except ValueError:
        loopback = client_host in {"localhost", "testclient"}

    if not expected:
        if loopback:
            return
        raise HTTPException(status_code=503, detail="OILAI_READ_TOKEN is not configured")
    scheme, separator, supplied = (authorization or "").partition(" ")
    if not separator or scheme.lower() != "bearer" or not secrets.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Invalid or missing bearer token")


async def _expired_session_sweeper(interval_seconds: int = 120):
    """Periodically delete expired demo sessions so TTL is enforced on time."""
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            closed = await asyncio.to_thread(cleanup_expired_sessions)
            if closed:
                logger.info("Swept %d expired demo session(s)", closed)
        except Exception:  # noqa: BLE001
            logger.exception("Expired-session sweep failed")


async def _warmup_ollama_in_background() -> None:
    """Warm the optional LLM without blocking deterministic read-only routes."""
    try:
        await asyncio.wait_for(warmup_ollama(), timeout=60)
        logger.info("Ollama warmup completed")
    except asyncio.TimeoutError:
        logger.warning("Ollama warmup timed out after 60 seconds; deterministic routes remain available")
    except Exception:  # noqa: BLE001
        logger.exception("Ollama warmup failed; deterministic routes remain available")


@asynccontextmanager
async def lifespan(app: FastAPI):
    get_driver()
    logger.info("Starting Ollama warmup in the background; deterministic routes are ready independently")
    warmup = asyncio.create_task(_warmup_ollama_in_background())
    sweeper = asyncio.create_task(_expired_session_sweeper())
    logger.info("API ready")
    scheduler = None
    if get_settings().drilling3_sync_enabled:
        from graph_rag.drilling3_schedule import Drilling3Sync

        app.state.drilling3_sync = Drilling3Sync()
        scheduler = asyncio.create_task(app.state.drilling3_sync.schedule())
    try:
        yield
    finally:
        tasks = [sweeper, warmup]
        if scheduler is not None:
            tasks.append(scheduler)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if scheduler is not None:
            await app.state.drilling3_sync.finish()
        close_driver()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Drilling Reports Graph RAG API",
        description="RAG over Neo4j knowledge graph built from relational drilling data",
        lifespan=lifespan,
    )

    if _PUBLIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(_PUBLIC_DIR)), name="static")

    cors_origins = [o.strip() for o in os.getenv("CORS_ALLOWED_ORIGINS", "").split(",") if o.strip()]
    if cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
            allow_headers=["*"],
        )

    @app.middleware("http")
    async def session_scope_middleware(request, call_next):
        session_id = request.headers.get("X-Session-Id", "").strip()
        if session_id:
            state = await asyncio.to_thread(session_state, session_id)
            if state != "active":
                detail = (
                    "Your demo session has expired. Please start a new workspace."
                    if state == "expired"
                    else "Session not found or already ended. Please start a new workspace."
                )
                return JSONResponse(status_code=410, content={"detail": detail, "sessionState": state})
            set_request_dataset(session_dataset(session_id))
        try:
            return await call_next(request)
        finally:
            clear_request_dataset()

    @app.get("/health")
    async def health_check():
        settings = get_settings()
        route_paths = sorted(
            {getattr(r, "path", "") for r in app.routes if getattr(r, "path", "").startswith("/")}
        )
        return {
            "status": "healthy",
            "oilai_evidence_contract": OILAI_EVIDENCE_CONTRACT,
            "oilai_evidence_auth": "bearer" if os.getenv("OILAI_READ_TOKEN", "").strip() else "loopback_only",
            "query_auth": _query_auth_mode(),
            "embedding_model": settings.embedding_model,
            "embedding_dimensions": settings.embedding_dimensions,
            "embedding_status": "lazy",
            "vector_index": settings.vector_index_name,
            "routes": route_paths,
            "demo_ready": "/demo" in route_paths,
        }

    @app.get("/drilling3/sync")
    async def drilling3_sync_status(request: Request, _: None = Depends(_verify_drilling3_sync_access)):
        sync = getattr(request.app.state, "drilling3_sync", None)
        return await sync.status() if sync else {"available": False}

    @app.post("/drilling3/sync", status_code=202)
    async def start_drilling3_sync(request: Request, _: None = Depends(_verify_drilling3_sync_access)):
        sync = getattr(request.app.state, "drilling3_sync", None)
        if sync is None or not (await sync.status())["available"]:
            raise HTTPException(status_code=409, detail="Drilling3 synchronization is unavailable")
        return {"started": sync.start("manual"), "running": True}

    @app.get("/wells")
    async def list_wells(q: str = "", limit: int = 50):
        codes = list(search_well_codes(q, min(limit, 200)))
        return {"wells": codes, "count": len(codes)}

    @app.get("/wells/map")
    async def wells_map(q: str = "", limit: int = 5000):
        wells = get_wells_map(limit=min(limit, 10000), q=q)
        return {"wells": wells, "count": len(wells)}

    @app.get("/wells/{wellcode}/profile")
    async def well_profile(wellcode: str, recent_limit: int = 15):
        profile = get_well_profile(wellcode, recent_limit=min(recent_limit, 50))
        if not profile:
            raise HTTPException(status_code=404, detail=f"Well {wellcode!r} not found")
        return profile

    # --- OIL AI Phase 0 read/export endpoints --------------------------- #
    @app.get("/oil-ai/wells")
    async def oil_ai_wells(q: str = "", limit: int = 200, skip: int = 0):
        rows = list_oilai_wells(q=q, limit=limit, skip=skip)
        return {"wells": rows, "count": len(rows)}

    @app.get("/oil-ai/daily-reports")
    async def oil_ai_daily_reports(
        wellcode: str = "",
        date_from: str = "",
        date_to: str = "",
        q: str = "",
        limit: int = 200,
        skip: int = 0,
    ):
        rows = list_oilai_daily_reports(
            wellcode=wellcode or None,
            date_from=date_from or None,
            date_to=date_to or None,
            q=q,
            limit=limit,
            skip=skip,
        )
        return {"daily_reports": rows, "count": len(rows)}

    @app.get("/oil-ai/formation-facts")
    async def oil_ai_formation_facts(
        wellcode: str = "",
        date_from: str = "",
        date_to: str = "",
        limit: int = 200,
        skip: int = 0,
    ):
        rows = list_oilai_formation_facts(
            wellcode=wellcode or None,
            date_from=date_from or None,
            date_to=date_to or None,
            limit=limit,
            skip=skip,
        )
        return {"formation_facts": rows, "count": len(rows)}

    @app.get("/oil-ai/operation-blocks")
    async def oil_ai_operation_blocks(
        wellcode: str = "",
        date_from: str = "",
        date_to: str = "",
        q: str = "",
        limit: int = 200,
        skip: int = 0,
    ):
        rows = list_oilai_operation_blocks(
            wellcode=wellcode or None,
            date_from=date_from or None,
            date_to=date_to or None,
            q=q,
            limit=limit,
            skip=skip,
        )
        return {"operation_blocks": rows, "count": len(rows)}

    @app.get("/oil-ai/event-candidates")
    async def oil_ai_event_candidates(
        wellcode: str = "",
        date_from: str = "",
        date_to: str = "",
        event_type: str = "",
        limit: int = 200,
        skip: int = 0,
    ):
        rows = list_oilai_event_candidates(
            wellcode=wellcode or None,
            date_from=date_from or None,
            date_to=date_to or None,
            event_type=event_type,
            limit=limit,
            skip=skip,
        )
        return {"event_candidates": rows, "count": len(rows)}

    @app.get("/oil-ai/knowledge-evidence")
    async def oil_ai_knowledge_evidence(
        wellcode: str = "",
        date_from: str = "",
        date_to: str = "",
        q: str = "",
        limit: int = 200,
        skip: int = 0,
    ):
        rows = list_oilai_knowledge_evidence(
            wellcode=wellcode or None,
            date_from=date_from or None,
            date_to=date_to or None,
            q=q,
            limit=limit,
            skip=skip,
        )
        return {"knowledge_evidence": rows, "count": len(rows)}

    @app.post("/oil-ai/evidence/query", response_model=OILAIReadEvidenceResponse)
    async def oil_ai_evidence_query(
        request: OILAIReadEvidenceRequest,
        _: None = Depends(_verify_oilai_evidence_token),
    ):
        return await asyncio.to_thread(query_oilai_graph_evidence, request)

    @app.post("/ingest/report", response_model=IngestResult)
    async def ingest_report(
        submission: IngestSubmission,
        _: None = Depends(_verify_persistent_ingest),
    ):
        try:
            return ingest_submission(submission)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("Ingest failed")
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.post("/ingest/batch", response_model=IngestResult)
    async def ingest_batch_endpoint(
        request: BatchIngestRequest,
        _: None = Depends(_verify_persistent_ingest),
    ):
        try:
            return ingest_batch(request)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("Batch ingest failed")
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.get("/submit", response_class=HTMLResponse)
    async def submit_form_page():
        """Embeddable HTML form for company website (iframe or redirect)."""
        if not _SUBMIT_HTML.is_file():
            raise HTTPException(status_code=404, detail="Submit form template not found")
        html = _SUBMIT_HTML.read_text(encoding="utf-8")
        api_base = os.getenv("PUBLIC_API_URL", f"http://localhost:{settings.api_port}")
        inject = f'<script>window.INGEST_API_BASE="{api_base}";</script>'
        return html.replace("</head>", inject + "\n</head>")

    @app.get("/demo", response_class=HTMLResponse)
    async def demo_session_page():
        """Ephemeral per-user demo: staging → ingest → grid → cleanup."""
        if not _DEMO_HTML.is_file():
            raise HTTPException(status_code=404, detail="Demo session page not found")
        html = _DEMO_HTML.read_text(encoding="utf-8")
        api_base = os.getenv("PUBLIC_API_URL", f"http://localhost:{settings.api_port}")
        inject = f'<script>window.INGEST_API_BASE="{api_base}";</script>'
        return html.replace("</head>", inject + "\n</head>")

    @app.post("/session/start")
    async def session_start():
        session = start_session()
        meta = session.meta()
        return {
            "sessionId": meta.session_id,
            "expiresAt": meta.expires_at,
            "dataset": meta.dataset,
            "ttlMinutes": max(1, int((session.expires_at - session.created_at).total_seconds() // 60)),
            "message": "Temporary workspace created. Data is isolated and will be deleted when the session ends.",
        }

    @app.get("/session/{session_id}/preview")
    async def session_preview(session_id: str):
        try:
            return get_session_preview(session_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/session/{session_id}/ingest")
    async def session_ingest(
        session_id: str,
        submission: IngestSubmission,
        _: None = Depends(_verify_ingest_key),
    ):
        """Stage JSON/CSV, import to Neo4j, return grid row for the demo UI."""
        try:
            return ingest_session_item(session_id, submission)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("Session ingest failed")
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.post("/session/{session_id}/upload")
    async def session_upload(
        session_id: str,
        kind: str = "reports",
        file: UploadFile = File(...),
        _: None = Depends(_verify_ingest_key),
    ):
        """Upload a CSV/Excel file (kind=wells|reports), build graph, return it."""
        try:
            content = await file.read()
            return ingest_uploaded_file(session_id, kind, file.filename or "upload.csv", content)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except FileParseError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("File upload ingest failed")
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.get("/session/{session_id}/graph")
    async def session_graph(session_id: str, node_limit: int = 150):
        try:
            return get_session_graph(session_id, node_limit=min(node_limit, 500))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/samples")
    async def samples_list():
        return {"samples": list_samples()}

    @app.post("/session/{session_id}/load-sample")
    async def session_load_sample(
        session_id: str,
        name: str = "usa",
        _: None = Depends(_verify_ingest_key),
    ):
        try:
            return load_sample_dataset(session_id, name)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("Load sample failed")
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.get("/templates/{name}", response_class=PlainTextResponse)
    async def download_template(name: str):
        templates = all_templates()
        if name not in templates:
            raise HTTPException(status_code=404, detail="Unknown template")
        return PlainTextResponse(
            templates[name],
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

    @app.post("/session/{session_id}/end")
    async def session_end(session_id: str):
        return end_session(session_id, reason="user_requested")

    # --- Custom object CRUD (private graph extension) -------------------- #
    def _map_object_error(exc: Exception) -> HTTPException:
        if isinstance(exc, ObjectValidationError):
            return HTTPException(status_code=400, detail=str(exc))
        if isinstance(exc, ObjectPermissionError):
            return HTTPException(status_code=403, detail=str(exc))
        if isinstance(exc, ObjectNotFoundError):
            return HTTPException(status_code=404, detail=str(exc))
        logger.exception("Object operation failed")
        return HTTPException(status_code=500, detail=str(exc))

    @app.get("/schema/objects")
    async def schema_objects():
        """Return the object-type registry (drives the editor UI)."""
        return {"objects": registry_as_dict()}

    @app.post("/objects")
    async def create_object_endpoint(
        payload: ObjectCreate,
        actor: str = Depends(_verify_admin_key),
    ):
        try:
            return create_object(payload, actor=actor)
        except Exception as exc:
            raise _map_object_error(exc) from exc

    @app.get("/objects/{label}")
    async def list_objects_endpoint(label: str, limit: int = 100, skip: int = 0, search: str = ""):
        return {"label": label, "objects": list_objects(label, limit=limit, skip=skip, search=search or None)}

    @app.get("/objects/{label}/{object_id}")
    async def get_object_endpoint(label: str, object_id: str, id_key: str = ""):
        from graph_rag.object_schema import get_object_type

        key_name = id_key
        if not key_name:
            obj_type = get_object_type(label)
            key_name = obj_type.id_key if obj_type else "id"
        obj = get_object(label, {key_name: object_id})
        if not obj:
            raise HTTPException(status_code=404, detail=f"{label} {object_id!r} not found")
        return obj

    @app.patch("/objects/{label}")
    async def update_object_endpoint(
        label: str,
        payload: ObjectUpdate,
        actor: str = Depends(_verify_admin_key),
    ):
        try:
            return update_object(
                label, payload.key, payload.properties,
                actor=actor, allow_ddr_edit=payload.allow_ddr_edit,
            )
        except Exception as exc:
            raise _map_object_error(exc) from exc

    @app.delete("/objects/{label}")
    async def delete_object_endpoint(
        label: str,
        payload: ObjectUpdate,
        actor: str = Depends(_verify_admin_key),
    ):
        try:
            delete_object(label, payload.key, actor=actor, allow_ddr_edit=payload.allow_ddr_edit)
            return {"status": "deleted", "label": label, "key": payload.key}
        except Exception as exc:
            raise _map_object_error(exc) from exc

    @app.post("/objects/{label}/link")
    async def link_object_endpoint(
        label: str,
        key: dict,
        link: LinkInput,
        actor: str = Depends(_verify_admin_key),
    ):
        try:
            link_objects(label, key, link, actor=actor)
            return {"status": "linked", "label": label, "key": key}
        except Exception as exc:
            raise _map_object_error(exc) from exc

    @app.post("/objects/{label}/unlink")
    async def unlink_object_endpoint(
        label: str,
        key: dict,
        link: LinkInput,
        actor: str = Depends(_verify_admin_key),
    ):
        try:
            unlink_objects(label, key, link, actor=actor)
            return {"status": "unlinked", "label": label, "key": key}
        except Exception as exc:
            raise _map_object_error(exc) from exc

    @app.post("/objects/{label}/import")
    async def import_objects_endpoint(
        label: str,
        file: UploadFile = File(...),
        actor: str = Depends(_verify_admin_key),
    ):
        """Upload CSV/Excel to bulk-create custom objects of ``label``."""
        try:
            content = await file.read()
            return import_objects_csv(label, file.filename or "upload.csv", content, actor=actor)
        except FileParseError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            raise _map_object_error(exc) from exc

    @app.get("/templates/objects/{label}.csv", response_class=PlainTextResponse)
    async def download_object_template(label: str):
        from graph_rag.object_csv import csv_template

        try:
            body = csv_template(label)
        except FileParseError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return PlainTextResponse(
            body,
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{label.lower()}.csv"'},
        )

    @app.post("/query", response_model=QueryResponse)
    async def query_rag(request: QueryRequest, _: None = Depends(_verify_query_token)):
        return await process_query(request)

    @app.post("/query-cypher", response_model=QueryResponse)
    async def query_with_cypher(request: QueryRequest, _: None = Depends(_verify_query_token)):
        try:
            cypher_query = ensure_read_only_cypher(await generate_cypher_query(request.question))
            with read_session() as session:
                records = [dict(record) for record in session.run(cypher_query)]

            if not records:
                return QueryResponse(
                    answer="No results found for your query.",
                    sources=[],
                    context_count=0,
                    status="no_results",
                    answer_mode_used="cypher",
                )

            sources = [{"data": r, "type": "cypher_result"} for r in records[:10]]
            context_summary = f"Query Results ({len(records)} records):\n"
            for i, r in enumerate(records[:5], 1):
                context_summary += f"\n{i}. {r}\n"

            try:
                answer = await generate_answer_ollama(request.question, context_summary)
                answer_mode = "cypher"
            except Exception as exc:
                logger.error("Answer generation failed: %s", exc)
                answer = f"Found {len(records)} results.\n\n"
                for i, r in enumerate(records[:3], 1):
                    answer += f"{i}. {r}\n\n"
                answer_mode = "cypher_simple"

            return QueryResponse(
                answer=answer,
                sources=sources,
                context_count=len(records),
                status="success",
                answer_mode_used=answer_mode,
            )
        except Exception as exc:
            logger.error("Error in Cypher query: %s", exc)
            return QueryResponse(
                answer=f"Error processing query: {exc}",
                sources=[],
                context_count=0,
                status="error",
                answer_mode_used="cypher",
            )

    return app


app = create_app()

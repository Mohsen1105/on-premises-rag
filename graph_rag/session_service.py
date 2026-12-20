"""Ephemeral demo sessions: temp staging files, scoped Neo4j ingest, cleanup."""

from __future__ import annotations

import csv
import json
import logging
import shutil
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from graph_rag.config import get_settings
from graph_rag.file_ingest import ENTITY_SPECS, parse_entity, parse_reports, parse_wells
from graph_rag.ingest_models import IngestSubmission
from graph_rag.ingest_service import (
    ingest_entity_rows,
    ingest_reports,
    ingest_submission,
    ingest_wells,
)
from graph_rag.neo4j_client import get_driver

logger = logging.getLogger(__name__)

SESSION_PREFIX = "session:"
DEFAULT_TTL_MINUTES = 30


def _sessions_root() -> Path:
    root = Path(__file__).resolve().parent.parent / "data" / "sessions"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _ttl_minutes() -> int:
    import os

    try:
        return max(5, int(os.getenv("SESSION_TTL_MINUTES", str(DEFAULT_TTL_MINUTES))))
    except ValueError:
        return DEFAULT_TTL_MINUTES


def session_dataset(session_id: str) -> str:
    return f"{SESSION_PREFIX}{session_id}"


@dataclass
class SessionMeta:
    session_id: str
    created_at: str
    expires_at: str
    dataset: str
    item_count: int = 0


@dataclass
class SessionItemPreview:
    index: int
    wellcode: str
    date: str
    summary_preview: str
    from_point: Optional[float] = None
    to_point: Optional[float] = None
    mud_type: Optional[str] = None
    bit_type: Optional[str] = None
    staging_file: str = ""
    status: str = "ingested"

    def as_dict(self) -> Dict[str, Any]:
        return {
            "index": self.index,
            "wellcode": self.wellcode,
            "date": self.date,
            "summaryPreview": self.summary_preview,
            "fromPoint": self.from_point,
            "toPoint": self.to_point,
            "mudType": self.mud_type,
            "bitType": self.bit_type,
            "stagingFile": self.staging_file,
            "status": self.status,
        }


@dataclass
class DemoSession:
    session_id: str
    created_at: datetime
    expires_at: datetime
    temp_dir: Path
    items: List[SessionItemPreview] = field(default_factory=list)

    @property
    def dataset(self) -> str:
        return session_dataset(self.session_id)

    def meta(self) -> SessionMeta:
        return SessionMeta(
            session_id=self.session_id,
            created_at=self.created_at.isoformat(),
            expires_at=self.expires_at.isoformat(),
            dataset=self.dataset,
            item_count=len(self.items),
        )

    def is_expired(self) -> bool:
        return datetime.now(timezone.utc) >= self.expires_at


def _meta_path(session_id: str) -> Path:
    return _sessions_root() / session_id / "session.json"


def _item_from_row(row: dict) -> SessionItemPreview:
    return SessionItemPreview(
        index=row["index"],
        wellcode=row["wellcode"],
        date=row["date"],
        summary_preview=row.get("summary_preview") or row.get("summaryPreview", ""),
        from_point=row.get("from_point", row.get("fromPoint")),
        to_point=row.get("to_point", row.get("toPoint")),
        mud_type=row.get("mud_type", row.get("mudType")),
        bit_type=row.get("bit_type", row.get("bitType")),
        staging_file=row.get("staging_file", row.get("stagingFile", "")),
        status=row.get("status", "ingested"),
    )


def _load_session(session_id: str) -> DemoSession:
    path = _meta_path(session_id)
    if not path.is_file():
        raise KeyError(f"Session {session_id!r} not found")
    data = json.loads(path.read_text(encoding="utf-8"))
    items = [_item_from_row(row) for row in data.get("items", [])]
    return DemoSession(
        session_id=session_id,
        created_at=datetime.fromisoformat(data["created_at"]),
        expires_at=datetime.fromisoformat(data["expires_at"]),
        temp_dir=path.parent,
        items=items,
    )


def _save_session(session: DemoSession) -> None:
    session.temp_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "session_id": session.session_id,
        "created_at": session.created_at.isoformat(),
        "expires_at": session.expires_at.isoformat(),
        "dataset": session.dataset,
        "items": [asdict(item) for item in session.items],
    }
    _meta_path(session.session_id).write_text(json.dumps(payload, indent=2), encoding="utf-8")


def start_session() -> DemoSession:
    cleanup_expired_sessions()
    now = datetime.now(timezone.utc)
    session_id = uuid.uuid4().hex[:12]
    temp_dir = _sessions_root() / session_id
    temp_dir.mkdir(parents=True, exist_ok=True)
    (temp_dir / "staging").mkdir(exist_ok=True)
    (temp_dir / "csv").mkdir(exist_ok=True)

    session = DemoSession(
        session_id=session_id,
        created_at=now,
        expires_at=now + timedelta(minutes=_ttl_minutes()),
        temp_dir=temp_dir,
    )
    _save_session(session)
    logger.info("Started demo session %s (expires %s)", session_id, session.expires_at.isoformat())
    return session


def get_session(session_id: str) -> DemoSession:
    session = _load_session(session_id)
    if session.is_expired():
        end_session(session_id, reason="expired")
        raise KeyError(f"Session {session_id!r} expired")
    return session


def session_state(session_id: str) -> str:
    """Return 'active', 'expired', or 'missing' without raising.

    Expired sessions are cleaned up here so their data is removed promptly.
    """
    try:
        session = _load_session(session_id)
    except KeyError:
        return "missing"
    if session.is_expired():
        end_session(session_id, reason="expired")
        return "expired"
    return "active"


def _summary_preview(text: str, max_len: int = 80) -> str:
    text = (text or "").strip().replace("\n", " ")
    if len(text) <= max_len:
        return text
    return text[: max_len - 1] + "…"


def _write_staging_json(session: DemoSession, submission: IngestSubmission, index: int) -> Path:
    staging = session.temp_dir / "staging" / f"report_{index:03d}.json"
    staging.write_text(submission.model_dump_json(indent=2), encoding="utf-8")
    return staging


def _append_csv_row(session: DemoSession, submission: IngestSubmission, index: int) -> Path:
    csv_path = session.temp_dir / "csv" / "reports.csv"
    row = {
        "index": index,
        "wellcode": submission.well.wellcode,
        "date": submission.report.date,
        "summary": submission.report.summary,
        "fromPoint": submission.report.from_point,
        "toPoint": submission.report.to_point,
        "morningDepth": submission.report.morning_depth,
        "mudTypeName": submission.report.mud_type_name,
        "bitType": submission.report.bit_type,
        "rig": submission.well.rig,
        "area": submission.well.area,
    }
    write_header = not csv_path.exists()
    with csv_path.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(row.keys()))
        if write_header:
            writer.writeheader()
        writer.writerow(row)
    return csv_path


def ingest_session_item(session_id: str, submission: IngestSubmission) -> Dict[str, Any]:
    session = get_session(session_id)
    index = len(session.items) + 1

    staging_path = _write_staging_json(session, submission, index)
    csv_path = _append_csv_row(session, submission, index)

    result = ingest_submission(submission, dataset_override=session.dataset)

    preview = SessionItemPreview(
        index=index,
        wellcode=submission.report.wellcode,
        date=submission.report.date,
        summary_preview=_summary_preview(submission.report.summary),
        from_point=submission.report.from_point,
        to_point=submission.report.to_point,
        mud_type=submission.report.mud_type_name,
        bit_type=submission.report.bit_type,
        staging_file=staging_path.name,
        status="ingested",
    )
    session.items.append(preview)
    _save_session(session)

    return {
        "session": session.meta().__dict__,
        "item": preview.as_dict(),
        "ingest": result.model_dump(),
        "staging": {
            "json": str(staging_path.relative_to(session.temp_dir)),
            "csv": str(csv_path.relative_to(session.temp_dir)),
        },
        "flowStep": "neo4j_committed",
    }


def get_session_preview(session_id: str) -> Dict[str, Any]:
    session = get_session(session_id)
    return {
        "session": session.meta().__dict__,
        "items": [item.as_dict() for item in session.items],
        "gridColumns": ["index", "wellcode", "date", "summaryPreview", "fromPoint", "toPoint", "mudType", "bitType", "status"],
    }


def load_sample_dataset(session_id: str, name: str) -> Dict[str, Any]:
    """Ingest a curated public sample dataset into the session graph."""
    from graph_rag.sample_data import get_sample_files

    files = get_sample_files(name)  # raises KeyError for unknown name
    results: List[Dict[str, Any]] = []
    last: Dict[str, Any] | None = None
    for kind, csv_text in files:
        last = ingest_uploaded_file(session_id, kind, f"sample_{name}_{kind}.csv", csv_text.encode("utf-8"))
        results.append(last["result"])

    if last is None:
        raise ValueError(f"Sample dataset {name!r} is empty")

    total = sum(r.get("recordsIngested", 0) for r in results)
    return {
        "session": last["session"],
        "results": results,
        "graph": last["graph"],
        "preview": last["preview"],
        "message": f"Loaded sample dataset '{name}' — {total} records across {len(results)} object types.",
    }


_NODE_CAPTION = {
    "Well": ("wellcode", "Well"),
    "DailyReport": ("date", "Report"),
    "MudProperties": ("mudTypeName", "Mud"),
    "BitRecord": ("bitType", "Bit"),
    "Area": ("area", "Area"),
    "Rig": ("rigId", "Rig"),
    "Contractor": ("name", "Contractor"),
}

_HIDDEN_PROPS = {"embedding", "dataset"}


def _node_caption(label: str, props: Dict[str, Any]) -> str:
    key, fallback = _NODE_CAPTION.get(label, ("name", label))
    value = props.get(key)
    if value in (None, ""):
        value = props.get("wellcode") or fallback
    return str(value)


def get_session_graph(session_id: str, node_limit: int = 150) -> Dict[str, Any]:
    """Return the actual subgraph created in this session for visualization."""
    session = get_session(session_id)
    driver = get_driver()
    nodes: List[Dict[str, Any]] = []
    edges: List[Dict[str, Any]] = []
    label_counts: Dict[str, int] = {}

    with driver.session() as neo:
        node_rows = neo.run(
            """
            MATCH (n) WHERE n.dataset = $ds
            RETURN elementId(n) AS id, labels(n) AS labels, properties(n) AS props
            LIMIT $limit
            """,
            ds=session.dataset,
            limit=node_limit,
        )
        for rec in node_rows:
            label = (rec["labels"] or ["Node"])[0]
            props = {k: v for k, v in dict(rec["props"]).items() if k not in _HIDDEN_PROPS}
            label_counts[label] = label_counts.get(label, 0) + 1
            nodes.append(
                {
                    "id": rec["id"],
                    "label": label,
                    "caption": _node_caption(label, props),
                    "props": {k: (str(v)[:120] if v is not None else "") for k, v in props.items()},
                }
            )

        edge_rows = neo.run(
            """
            MATCH (a)-[r]->(b)
            WHERE a.dataset = $ds AND b.dataset = $ds
            RETURN elementId(a) AS source, elementId(b) AS target, type(r) AS type
            LIMIT $limit
            """,
            ds=session.dataset,
            limit=node_limit * 5,
        )
        node_ids = {n["id"] for n in nodes}
        for rec in edge_rows:
            if rec["source"] in node_ids and rec["target"] in node_ids:
                edges.append(
                    {"source": rec["source"], "target": rec["target"], "type": rec["type"]}
                )

    return {
        "nodes": nodes,
        "edges": edges,
        "labelCounts": label_counts,
        "truncated": len(nodes) >= node_limit,
    }


SUPPORTED_KINDS = {"wells", "reports", *ENTITY_SPECS.keys()}


def ingest_uploaded_file(session_id: str, kind: str, filename: str, content: bytes) -> Dict[str, Any]:
    """Parse a CSV/Excel upload, ingest into the session graph, return graph + preview."""
    session = get_session(session_id)
    kind = (kind or "").strip().lower()
    if kind not in SUPPORTED_KINDS:
        raise ValueError(f"Unsupported object type '{kind}'. Allowed: {', '.join(sorted(SUPPORTED_KINDS))}")

    uploads_dir = session.temp_dir / "uploads"
    uploads_dir.mkdir(exist_ok=True)
    safe_name = Path(filename or "upload.csv").name
    (uploads_dir / safe_name).write_bytes(content)

    if kind == "wells":
        wells = parse_wells(safe_name, content)
        count = ingest_wells(wells, dataset_override=session.dataset)
        result = {
            "kind": "wells",
            "recordsIngested": count,
            "sample": [w.model_dump(by_alias=True) for w in wells[:5]],
            "message": f"Imported {count} well(s) from {safe_name}.",
        }
    elif kind == "reports":
        reports = parse_reports(safe_name, content)
        res = ingest_reports(reports, dataset_override=session.dataset)
        start = len(session.items)
        for offset, report in enumerate(reports, start=1):
            session.items.append(
                SessionItemPreview(
                    index=start + offset,
                    wellcode=report.wellcode,
                    date=report.date,
                    summary_preview=_summary_preview(report.summary),
                    from_point=report.from_point,
                    to_point=report.to_point,
                    mud_type=report.mud_type_name,
                    bit_type=report.bit_type,
                    staging_file=safe_name,
                    status="ingested",
                )
            )
        _save_session(session)
        result = {
            "kind": "reports",
            "recordsIngested": res.reports_ingested,
            "embeddings": res.embeddings_generated,
            "sample": [
                {"wellcode": r.wellcode, "date": r.date, "summary": _summary_preview(r.summary)}
                for r in reports[:5]
            ],
            "message": res.message,
        }
    else:
        rows = parse_entity(kind, safe_name, content)
        count = ingest_entity_rows(kind, rows, dataset_override=session.dataset)
        label = ENTITY_SPECS[kind]["label"]
        result = {
            "kind": kind,
            "recordsIngested": count,
            "sample": rows[:5],
            "message": f"Imported {count} {label} record(s) from {safe_name}.",
        }

    return {
        "session": session.meta().__dict__,
        "result": result,
        "graph": get_session_graph(session_id),
        "preview": [item.as_dict() for item in session.items],
    }


def _delete_neo4j_dataset(dataset: str) -> int:
    driver = get_driver()
    with driver.session() as neo:
        count_result = neo.run(
            "MATCH (n) WHERE n.dataset = $dataset RETURN count(n) AS c",
            dataset=dataset,
        )
        count = int(count_result.single()["c"])
        if count:
            neo.run(
                "MATCH (n) WHERE n.dataset = $dataset DETACH DELETE n",
                dataset=dataset,
            )
        return count


def end_session(session_id: str, reason: str = "user_requested") -> Dict[str, Any]:
    try:
        session = _load_session(session_id)
    except KeyError:
        return {"sessionId": session_id, "status": "not_found", "message": "Session already removed."}

    deleted_nodes = 0
    try:
        deleted_nodes = _delete_neo4j_dataset(session.dataset)
    except Exception:
        logger.exception("Neo4j cleanup failed for session %s", session_id)

    temp_removed = False
    if session.temp_dir.exists():
        shutil.rmtree(session.temp_dir, ignore_errors=True)
        temp_removed = True

    message = (
        f"Your demo session has ended ({reason}). "
        f"Removed {deleted_nodes} graph nodes and "
        f"{'deleted' if temp_removed else 'cleared'} temporary staging files. "
        "No data was retained."
    )
    logger.info("Ended session %s: %s", session_id, message)
    return {
        "sessionId": session_id,
        "status": "closed",
        "reason": reason,
        "deletedNodes": deleted_nodes,
        "tempVolumeRemoved": temp_removed,
        "message": message,
    }


def cleanup_expired_sessions() -> int:
    root = _sessions_root()
    closed = 0
    for path in root.iterdir():
        if not path.is_dir():
            continue
        meta_file = path / "session.json"
        if not meta_file.is_file():
            continue
        try:
            data = json.loads(meta_file.read_text(encoding="utf-8"))
            expires = datetime.fromisoformat(data["expires_at"])
            if datetime.now(timezone.utc) >= expires:
                end_session(data["session_id"], reason="expired")
                closed += 1
        except Exception:
            logger.exception("Failed cleaning session dir %s", path)
    return closed

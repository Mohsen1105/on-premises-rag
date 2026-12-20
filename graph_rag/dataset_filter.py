"""Optional dataset scoping for public vs private graph data."""

from graph_rag.config import get_settings
from graph_rag.request_context import get_request_dataset


def active_dataset() -> str:
    return get_request_dataset() or get_settings().graph_dataset


def well_dataset_filter(alias: str = "w") -> tuple[str, dict]:
    dataset = active_dataset()
    if not dataset:
        return "", {}
    return f" AND {alias}.dataset = $graph_dataset", {"graph_dataset": dataset}


def report_dataset_filter(alias: str = "node") -> tuple[str, dict]:
    dataset = active_dataset()
    if not dataset:
        return "", {}
    return f" AND {alias}.dataset = $graph_dataset", {"graph_dataset": dataset}

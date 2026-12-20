"""
Generate embeddings for DailyReport nodes flagged with needsEmbedding=true.

Usage:
  python -m pipeline.generate_embeddings
  python -m pipeline.generate_embeddings --batch-size 64 --workers 4
"""

from __future__ import annotations

import argparse
import logging
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

from tqdm import tqdm

from graph_rag.config import get_settings
from graph_rag.embeddings import get_embedding_model
from graph_rag.neo4j_client import get_driver

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

neo4j_lock = threading.Lock()
BATCH_SIZE = 64
WORKERS = 4

FETCH_QUERY = """
MATCH (d:DailyReport)
WHERE d.needsEmbedding = true AND d.summary IS NOT NULL AND trim(d.summary) <> ''
RETURN d.wellcode AS wellcode, toString(d.date) AS date, d.summary AS summary
LIMIT $limit
"""

UPDATE_QUERY = """
UNWIND $rows AS row
MATCH (d:DailyReport {wellcode: row.wellcode})
WHERE toString(d.date) = row.date
SET d.embedding = row.embedding,
    d.needsEmbedding = false,
    d.embeddedAt = datetime()
"""


def fetch_batch(limit: int) -> list[dict]:
    with get_driver().session() as session:
        return [dict(r) for r in session.run(FETCH_QUERY, limit=limit)]


def write_embeddings(rows: list[dict]) -> int:
    with neo4j_lock:
        with get_driver().session() as session:
            session.run(UPDATE_QUERY, rows=rows)
    return len(rows)


def process_batch(records: list[dict], model) -> int:
    if not records:
        return 0
    texts = [r["summary"] for r in records]
    embeddings = model.encode(texts, show_progress_bar=False)
    payload = [
        {
            "wellcode": r["wellcode"],
            "date": r["date"],
            "embedding": emb.tolist(),
        }
        for r, emb in zip(records, embeddings)
    ]
    return write_embeddings(payload)


def run_embedding_job(batch_size: int = BATCH_SIZE, workers: int = WORKERS, max_batches: int | None = None) -> int:
    settings = get_settings()
    get_driver()
    model = get_embedding_model()
    total_written = 0
    batches_done = 0

    with ThreadPoolExecutor(max_workers=workers) as executor:
        while True:
            if max_batches is not None and batches_done >= max_batches:
                break
            records = fetch_batch(batch_size)
            if not records:
                break

            futures = []
            for i in range(0, len(records), batch_size):
                chunk = records[i : i + batch_size]
                futures.append(executor.submit(process_batch, chunk, model))

            for future in tqdm(as_completed(futures), total=len(futures), desc="Embedding batch"):
                total_written += future.result()

            batches_done += 1
            logger.info("Embedded %s reports so far (model=%s, dim=%s)",
                        total_written, settings.embedding_model, settings.embedding_dimensions)

    logger.info("Embedding job complete — %s reports updated", total_written)
    return total_written


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Neo4j embeddings for daily report summaries")
    parser.add_argument("--batch-size", type=int, default=BATCH_SIZE)
    parser.add_argument("--workers", type=int, default=WORKERS)
    parser.add_argument("--max-batches", type=int, default=None)
    args = parser.parse_args()
    run_embedding_job(args.batch_size, args.workers, args.max_batches)


if __name__ == "__main__":
    main()

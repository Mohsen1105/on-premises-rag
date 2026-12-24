"""Shared daily and on-demand scheduling for the Drilling3 graph refresh."""

import asyncio
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from graph_rag.config import get_settings
from graph_rag.neo4j_client import get_driver
from pipeline.sync_drilling3 import sync_drilling3

logger = logging.getLogger(__name__)
TEHRAN = ZoneInfo("Asia/Tehran")
RETRY_AFTER = timedelta(minutes=30)


def due_slot(now):
    local = now.astimezone(TEHRAN)
    return local.date().isoformat() if local.time() >= get_settings().drilling3_sync_time else None


def persisted_status():
    with get_driver().session() as session:
        row = session.run("""
            MATCH (s:Drilling3Snapshot {database: 'Drilling3'})
            RETURN toString(s.last_sync_at) AS last_sync_at,
                   s.last_sync_trigger AS last_trigger, s.last_scheduled_slot AS last_scheduled_slot,
                   s.sync_wells AS wells, s.sync_report_days AS report_days, s.sync_records AS records,
                   s.sync_embeddings_updated AS embeddings_updated
        """).single()
    return dict(row) if row else None


class Drilling3Sync:
    def __init__(self):
        self.job = None
        self.trigger = None
        self.error = False
        self.retry_at = None

    @property
    def running(self):
        return self.job is not None and not self.job.done()

    def start(self, trigger, slot=None):
        if self.running:
            return False
        self.trigger = trigger
        self.error = False
        self.job = asyncio.create_task(self._run(trigger, slot))
        return True

    async def _run(self, trigger, slot):
        try:
            counts = await asyncio.to_thread(sync_drilling3, trigger, slot)
            if counts is not None:
                logger.info("Drilling3 sync complete (%s): %s", trigger, counts)
        except Exception:
            self.error = True
            # Do not read the live database again every 30 seconds while something is wrong.
            self.retry_at = datetime.now(TEHRAN) + RETRY_AFTER
            logger.exception("Drilling3 sync failed (%s)", trigger)

    async def schedule(self):
        while True:
            try:
                now = datetime.now(TEHRAN)
                slot = due_slot(now)
                if slot and not self.running and (self.retry_at is None or now >= self.retry_at):
                    status = await asyncio.to_thread(persisted_status)
                    last_slot = (status or {}).get("last_scheduled_slot") or ""
                    if status is not None and last_slot < slot:
                        self.start("scheduled", slot)
            except Exception:
                logger.exception("Drilling3 scheduler could not check its status")
            await asyncio.sleep(30)

    async def status(self):
        status = await asyncio.to_thread(persisted_status)
        return {
            "available": status is not None,
            "running": self.running,
            "running_trigger": self.trigger if self.running else None,
            "error": self.error,
            **(status or {}),
        }

    async def finish(self):
        if self.running:
            await self.job


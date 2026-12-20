from functools import lru_cache
import logging

from neo4j import GraphDatabase, Driver

from graph_rag.config import get_settings

logger = logging.getLogger(__name__)


@lru_cache
def get_driver() -> Driver:
    settings = get_settings()
    driver = GraphDatabase.driver(
        settings.neo4j_uri,
        auth=(settings.neo4j_user, settings.neo4j_password),
    )
    with driver.session() as session:
        session.run("RETURN 1")
    logger.info("Connected to Neo4j at %s", settings.neo4j_uri)
    return driver


def close_driver() -> None:
    if get_driver.cache_info().currsize:
        get_driver().close()
        get_driver.cache_clear()

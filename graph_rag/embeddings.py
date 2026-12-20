from functools import lru_cache
import logging

from sentence_transformers import SentenceTransformer

from graph_rag.config import get_settings

logger = logging.getLogger(__name__)


@lru_cache
def get_embedding_model() -> SentenceTransformer:
    settings = get_settings()
    model = SentenceTransformer(settings.embedding_model)
    dim = model.get_sentence_embedding_dimension()
    if dim != settings.embedding_dimensions:
        logger.warning(
            "Embedding model dimension %s does not match configured %s",
            dim,
            settings.embedding_dimensions,
        )
    logger.info("Loaded embedding model %s (%s-dim)", settings.embedding_model, dim)
    return model

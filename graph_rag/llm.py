import httpx

from graph_rag.config import get_settings
from graph_rag.prompts import ANSWER_PROMPT_TEMPLATE, build_cypher_prompt

OLLAMA_TIMEOUT = httpx.Timeout(300.0, connect=10.0)


async def warmup_ollama() -> None:
    """Load the LLM into memory so the first user query is not stuck."""
    settings = get_settings()
    try:
        async with httpx.AsyncClient(timeout=OLLAMA_TIMEOUT) as client:
            await client.post(
                f"{settings.ollama_host}/api/generate",
                json={
                    "model": settings.ollama_model,
                    "prompt": "OK",
                    "stream": False,
                    "options": {"num_predict": 1, "num_ctx": 512},
                },
            )
    except Exception as exc:
        import logging
        logging.getLogger(__name__).warning("Ollama warmup skipped: %s", exc)


async def generate_cypher_query(question: str) -> str:
    settings = get_settings()
    async with httpx.AsyncClient(timeout=OLLAMA_TIMEOUT) as client:
        response = await client.post(
            f"{settings.ollama_host}/api/generate",
            json={
                "model": settings.ollama_model,
                "prompt": build_cypher_prompt(question),
                "stream": False,
                "options": {
                    "temperature": 0.1,
                    "num_predict": 1024,
                    "num_ctx": 8192,
                },
            },
        )
        if response.status_code != 200:
            raise RuntimeError(f"Ollama API error: {response.status_code}")
        cypher = response.json().get("response", "").strip()
        return cypher.replace("```cypher", "").replace("```", "").strip()


async def generate_answer_ollama(question: str, context: str) -> str:
    settings = get_settings()
    async with httpx.AsyncClient(timeout=OLLAMA_TIMEOUT) as client:
        response = await client.post(
            f"{settings.ollama_host}/api/generate",
            json={
                "model": settings.ollama_model,
                "prompt": ANSWER_PROMPT_TEMPLATE.format(context=context, question=question),
                "stream": False,
                "options": {
                    "temperature": 0.3,
                    "num_predict": 2048,
                    "num_ctx": 8192,
                },
            },
        )
        if response.status_code != 200:
            raise RuntimeError(f"Ollama API error: {response.status_code}")
        return response.json().get("response", "Unable to generate answer")

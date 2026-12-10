import asyncio
import logging

import httpx

from app.config import settings
from app.prompt_builder import SYSTEM_PROMPT_DEEP, build_user_prompt, parse_ai_response

logger = logging.getLogger(__name__)
_client: httpx.AsyncClient | None = None


def get_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=settings.ai_timeout)
    return _client


async def close_client() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


async def _call_ai(system_prompt: str, user_prompt: str, max_tokens: int) -> tuple[str, str]:
    resp = await get_client().post(
        f"{settings.ai_base_url.rstrip('/')}/chat/completions",
        json={
            "model": settings.ai_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": settings.ai_temperature,
            "max_tokens": max_tokens,
        },
        headers={"Authorization": f"Bearer {settings.ai_api_key}", "Content-Type": "application/json"},
    )
    resp.raise_for_status()
    data = resp.json()
    try:
        choice = data["choices"][0]
        content = choice["message"].get("content") or ""
        if not isinstance(content, str):
            raise ValueError("AI content must be text")
        return content.strip(), choice.get("finish_reason", "unknown")
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError("Invalid AI response structure") from exc


async def _query_ai(title: str, options: str, qtype: str, blank_count: int) -> str:
    search_context = ""
    if settings.web_search:
        try:
            from app.search import search_web
            search_context = await asyncio.wait_for(
                search_web(title[:200]), timeout=settings.web_search_timeout
            )
        except Exception as exc:
            logger.warning("Web search skipped: %s", type(exc).__name__)
    prompt = build_user_prompt(title, qtype, options, search_context, blank_count)
    max_tokens = settings.ai_max_tokens_deep
    last_error = "No usable AI answer"
    for attempt in range(settings.ai_max_retries):
        parse_error = None
        try:
            content, finish = await _call_ai(SYSTEM_PROMPT_DEEP, prompt, max_tokens)
            if finish == "length":
                # Never cache a truncated long answer, even if its prefix looks parseable.
                max_tokens = min(max_tokens * 2, 32768)
                raise ValueError("AI answer was truncated; increase AI_MAX_TOKENS_DEEP")
            if finish == "content_filter":
                raise ValueError("AI declined to answer this question")
            if not content:
                raise ValueError("AI returned an empty answer")
            try:
                return parse_ai_response(content, qtype, options, blank_count)
            except ValueError as exc:
                parse_error = exc
                raise
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            # Do not expose the provider response body, which may contain account data.
            last_error = f"AI API error (status {status})"
            if status not in {408, 429} and status < 500:
                raise RuntimeError(last_error) from exc
        except httpx.RequestError as exc:
            last_error = f"AI API connection error ({type(exc).__name__})"
        except ValueError as exc:
            last_error = str(exc)
        logger.warning("AI attempt %d/%d failed: %s", attempt + 1, settings.ai_max_retries, last_error)
        if attempt + 1 < settings.ai_max_retries:
            await asyncio.sleep(2 * (attempt + 1))
    if parse_error is not None:
        raise parse_error
    raise RuntimeError(last_error)


async def query_ai(title: str, options: str, qtype: str, blank_count: int = 0) -> str:
    if not settings.ai_api_key:
        raise RuntimeError("AI_API_KEY is not configured")
    try:
        return await asyncio.wait_for(
            _query_ai(title, options, qtype, blank_count), timeout=settings.query_timeout
        )
    except asyncio.TimeoutError as exc:
        raise RuntimeError(f"AI question timed out after {settings.query_timeout}s") from exc

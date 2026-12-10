import asyncio

from fastapi import APIRouter, Body, Query

from app.ai_client import query_ai
from app.database import get_question, upsert_question, get_stats
from app.models import QueryRequest, QueryResponse, QueryData, StatsResponse, StatsData
from app.prompt_builder import normalize_answer
from app.question_types import is_text_answer, normalize_question_type
from app.utils import normalize, compute_fingerprint, compute_options_hash

router = APIRouter()
_cache_hits = 0
_cache_misses = 0
_inflight: dict[str, asyncio.Task[str]] = {}


def _data(title: str, answer: str, qtype: str) -> QueryData:
    answer_format = "text" if is_text_answer(qtype, answer) else "json" if answer.startswith("[") else "choice"
    return QueryData(question=title, answer=answer, type=qtype, answer_format=answer_format)


async def _process_question(
    title: str, options: str | None = None, qtype: str | None = None,
    force_refresh: bool = False, question_type: str = "", blank_count: int = 0,
) -> QueryResponse:
    global _cache_hits, _cache_misses
    title, options = normalize(title), normalize(options)
    qtype = normalize_question_type(normalize(qtype), title, question_type)
    if not title:
        return QueryResponse(code=4, msg="Title is required")
    fingerprint = compute_fingerprint(title, qtype, options, blank_count)
    opts_hash = compute_options_hash(options)
    if not force_refresh:
        cached = await get_question(fingerprint)
        if cached is not None:
            _cache_hits += 1
            answer = cached["answer"]
            if qtype == "unknown":
                try:
                    answer = normalize_answer(answer, qtype, options, blank_count)
                except ValueError:
                    # Re-query invalid legacy choices rather than returning them.
                    cached = None
            if cached is not None:
                return QueryResponse(code=0, data=_data(title, answer, qtype), msg="success (cached)")

    async def generate() -> str:
        answer = await query_ai(title, options, qtype, blank_count)
        await upsert_question(fingerprint, title, options, qtype, answer, opts_hash)
        return answer

    task = _inflight.get(fingerprint)
    if task is None:
        _cache_misses += 1
        task = asyncio.create_task(generate())
        _inflight[fingerprint] = task

        def cleanup(finished):
            if _inflight.get(fingerprint) is finished:
                _inflight.pop(fingerprint, None)
            if not finished.cancelled():
                finished.exception()

        task.add_done_callback(cleanup)
    try:
        answer = await asyncio.shield(task)
    except RuntimeError as exc:
        return QueryResponse(code=2, msg=str(exc))
    except ValueError as exc:
        return QueryResponse(code=3, msg=str(exc))
    return QueryResponse(code=0, data=_data(title, answer, qtype), msg="success (ai)")


def _params(body, title, options, qtype, question_type, blank_count):
    if body and body.title:
        return body.title, body.options, body.type, body.question_type, body.blank_count
    return title, options, qtype, question_type, blank_count


@router.get("/query")
async def query_get(
    title: str = "", options: str = "", type: str = "", question_type: str = "",
    blank_count: int = Query(0, ge=0, le=100),
):
    return await _process_question(title, options, type, question_type=question_type, blank_count=blank_count)


@router.post("/query")
async def query_post(
    body: QueryRequest | None = Body(None), title: str = "", options: str = "",
    type: str = "", question_type: str = "", blank_count: int = Query(0, ge=0, le=100),
):
    t, o, ty, qt, bc = _params(body, title, options, type, question_type, blank_count)
    return await _process_question(t, o, ty, question_type=qt, blank_count=bc)


@router.get("/reload")
async def reload_get(
    title: str = "", options: str = "", type: str = "", question_type: str = "",
    blank_count: int = Query(0, ge=0, le=100),
):
    return await _process_question(title, options, type, True, question_type, blank_count)


@router.post("/reload")
async def reload_post(
    body: QueryRequest | None = Body(None), title: str = "", options: str = "",
    type: str = "", question_type: str = "", blank_count: int = Query(0, ge=0, le=100),
):
    t, o, ty, qt, bc = _params(body, title, options, type, question_type, blank_count)
    return await _process_question(t, o, ty, True, qt, bc)


@router.get("/stats")
async def stats():
    stats = await get_stats()
    return StatsResponse(data=StatsData(total=stats["total"], hit_count=_cache_hits, miss_count=_cache_misses))


@router.get("/")
@router.head("/")
async def root():
    return {"service": "OCS AI Question Bank", "version": "1.1.0"}


@router.get("/health")
@router.head("/health")
async def health():
    return {"status": "ok"}

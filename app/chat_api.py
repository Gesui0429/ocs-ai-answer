"""OpenAI-compatible Chat Completions payloads and final-answer extraction."""

import re
from urllib.parse import urlsplit

from app.config import Settings

_MODERN_OPENAI = re.compile(r"^(?:gpt-[5-9](?:[.\-]|$)|o[1-9](?:[.\-]|$))")
_NO_NONE = ("gpt-6-astra", "gpt-6.1-sol", "gpt-6.2-astra", "gpt-6.2-sol")


def chat_url(base_url: str) -> str:
    url = base_url.rstrip("/")
    return url if url.endswith("/chat/completions") else url + "/chat/completions"


def build_chat_payload(config: Settings, system_prompt: str, user_prompt: str, max_tokens: int) -> dict:
    model = config.ai_model.lower()
    modern_openai = bool(_MODERN_OPENAI.match(model))
    deepseek = model.startswith("deepseek") or urlsplit(config.ai_base_url).hostname == "api.deepseek.com"
    kind = config.ai_reasoning_format
    if kind == "auto":
        kind = "deepseek" if deepseek else "openai" if modern_openai else "none"
    effort = config.ai_reasoning_effort
    thinking = config.ai_thinking
    payload = {
        "model": config.ai_model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "stream": False,
    }
    token_key = config.ai_token_parameter
    if token_key == "auto":
        token_key = "max_completion_tokens" if modern_openai and not deepseek else "max_tokens"
    payload[token_key] = max_tokens

    if kind == "deepseek":
        if thinking == "enabled" and effort == "none":
            raise RuntimeError("AI_THINKING=enabled conflicts with AI_REASONING_EFFORT=none")
        disabled = thinking == "disabled" or effort == "none"
        payload["thinking"] = {"type": "disabled" if disabled else "enabled"}
        if disabled:
            payload["reasoning_effort"] = "none"
        elif effort != "default":
            payload["reasoning_effort"] = {
                "minimal": "low", "medium": "high", "xhigh": "high", "ultra": "max"
            }.get(effort, effort)
    elif kind == "openai":
        if thinking == "enabled" and effort == "none":
            raise RuntimeError("AI_THINKING=enabled conflicts with AI_REASONING_EFFORT=none")
        if thinking == "disabled":
            effort = "none"
        if effort != "default":
            payload["reasoning_effort"] = "max" if effort == "ultra" else effort
    elif thinking == "enabled":
        raise RuntimeError("Select AI_REASONING_FORMAT=openai or deepseek to enable thinking for this model")

    protected = {"model", "messages", "stream", "max_tokens", "max_completion_tokens"}
    if protected.intersection(config.ai_extra_body):
        raise RuntimeError("AI_EXTRA_BODY cannot override model/messages/stream/token limits; use their dedicated settings")
    # Extra parameters are top-level HTTP fields, not an SDK extra_body wrapper.
    for key, value in config.ai_extra_body.items():
        if value is None:
            payload.pop(key, None)
        else:
            payload[key] = value

    if payload.get("reasoning_effort") is not None and not isinstance(payload["reasoning_effort"], str):
        raise RuntimeError("reasoning_effort must be a string")
    active_reasoning = payload.get("reasoning_effort") not in {None, "none"}
    active_thinking = isinstance(payload.get("thinking"), dict) and payload["thinking"].get("type") == "enabled"
    blocked_temperature = "temperature" in config.ai_extra_body and config.ai_extra_body["temperature"] is None
    send_temperature = config.ai_temperature_mode == "always" or (
        config.ai_temperature_mode == "auto" and not modern_openai and not active_reasoning and not active_thinking
    )
    if not blocked_temperature and send_temperature:
        payload.setdefault("temperature", config.ai_temperature)
    if config.ai_temperature_mode == "never":
        payload.pop("temperature", None)
    if payload.get("reasoning_effort") == "none" and model.startswith(_NO_NONE):
        raise RuntimeError("This GPT model does not support reasoning_effort=none; choose low or higher")
    if payload.get("reasoning_effort") == "minimal" and model.startswith("gpt-6.1-sol"):
        raise RuntimeError("GPT-6.1 Sol does not support minimal effort; choose low or higher")
    return payload


def extract_chat_answer(data: dict) -> tuple[str, str]:
    try:
        choice = data["choices"][0]
        message = choice["message"]
        finish = choice.get("finish_reason") or "unknown"
        if message.get("refusal"):
            return "", "content_filter"
        content = message.get("content")
        if content is None:
            # reasoning_content/reasoning are internal thoughts, never an answer.
            return "", finish
        if isinstance(content, str):
            return content.strip(), finish
        if isinstance(content, list):
            parts = []
            for part in content:
                if not isinstance(part, dict):
                    raise ValueError("Invalid AI content block")
                if part.get("type") not in {"text", "output_text"}:
                    continue
                value = part.get("text", "")
                if isinstance(value, dict):
                    value = value.get("value", "")
                if not isinstance(value, str):
                    raise ValueError("AI text block must contain text")
                parts.append(value)
            return "".join(parts).strip(), finish
        raise ValueError("AI content must be text or text blocks")
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ValueError("Invalid AI response structure") from exc

"""
Thin wrapper around the Anthropic API, with automatic fallback to Gemini
when Claude is unavailable (e.g. low credit balance, rate limits, outages).
Every agent goes through this single choke point so prompting conventions,
retries, and JSON-parsing stay consistent across the whole pipeline.
"""
import asyncio
import json
import logging
import re
import time
from typing import Type, TypeVar
import anthropic
import httpx
from pydantic import BaseModel
from app.config import get_settings

T = TypeVar("T", bound=BaseModel)
_settings = get_settings()
log = logging.getLogger("amjad.ai")
AI_TIMEOUT_SECONDS = 120

_client = anthropic.Anthropic(api_key=_settings.anthropic_api_key, timeout=AI_TIMEOUT_SECONDS, max_retries=1) if _settings.anthropic_api_key else None

_gemini_model = _settings.gemini_model if _settings.gemini_api_key else None
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"


class AIClientError(Exception):
    pass


_local_on = bool(_settings.local_ai_url and _settings.local_ai_model)


def _post_local(messages: list, max_tokens: int, temperature: float) -> str:
    headers = {"Authorization": f"Bearer {_settings.local_ai_key}"} if _settings.local_ai_key else {}
    r = httpx.post(
        _settings.local_ai_url.rstrip("/") + "/chat/completions",
        headers=headers,
        json={"model": _settings.local_ai_model, "messages": messages,
              "max_tokens": max_tokens, "temperature": temperature},
        # Short connect timeout: if the server is off, move on quickly.
        timeout=httpx.Timeout(AI_TIMEOUT_SECONDS, connect=5),
    )
    if r.status_code != 200:
        raise AIClientError(f"Local model HTTP {r.status_code}: {r.text[:400]}")
    choice = r.json()["choices"][0]
    if choice.get("finish_reason") == "length":
        raise AIClientError("Local model reply was cut off")
    return choice["message"]["content"] or ""


def _call_local(full_system: str, user_prompt: str, max_tokens: int, temperature: float) -> str:
    return _post_local([{"role": "system", "content": full_system},
                        {"role": "user", "content": user_prompt}], max_tokens, temperature)


_XRAY_SECTIONS = ("IMAGE QUALITY", "FINDINGS", "IMPRESSION", "CODING")


async def read_image(prompt: str, image_b64: str, claude_model: str) -> tuple[str, str]:
    """Returns (report, provider). Own model first, then Claude."""
    if _local_on:
        try:
            text = await asyncio.to_thread(_post_local, [{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}},
            ]}], 4000, 0.0)
            # Checks the report's shape only, not whether it is medically right.
            if all(s in text.upper() for s in _XRAY_SECTIONS):
                return text, "local"
            log.warning("xray: local report is missing sections")
        except Exception as e:  # noqa: BLE001
            log.error("xray: local failed: %s: %s", type(e).__name__, str(e)[:500])

    if not _settings.allow_cloud_fallback or _client is None:
        raise AIClientError("No provider could read the image")

    response = await asyncio.to_thread(
        _client.messages.create, model=claude_model, max_tokens=4000,
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": image_b64}},
            {"type": "text", "text": prompt},
        ]}],
    )
    return "".join(b.text for b in response.content if b.type == "text"), "claude"


def _strip_code_fences(text: str) -> str:
    text = text.strip()
    text = re.sub(r"^```(json)?", "", text).strip()
    text = re.sub(r"```$", "", text).strip()
    return text


def _call_claude(full_system: str, user_prompt: str, max_tokens: int, temperature: float) -> str:
    response = _client.messages.create(
        model=_settings.ai_model,
        max_tokens=max_tokens,
        temperature=temperature,
        system=full_system,
        messages=[{"role": "user", "content": user_prompt}],
    )
    return "".join(
        block.text for block in response.content if getattr(block, "type", None) == "text"
    )


def _call_gemini(full_system: str, user_prompt: str, max_tokens: int, temperature: float) -> str:
    # Plain REST call. Newer Gemini models ignore sampling settings, so temperature is not sent.
    response = httpx.post(
        GEMINI_URL.format(_gemini_model),
        headers={"x-goog-api-key": _settings.gemini_api_key},
        json={
            "systemInstruction": {"parts": [{"text": full_system}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                # The limit also covers the model's thinking, so leave plenty of room.
                "maxOutputTokens": max(max_tokens * 4, 8192),
                "responseMimeType": "application/json",
            },
        },
        timeout=AI_TIMEOUT_SECONDS,
    )
    if response.status_code != 200:
        raise AIClientError(f"Gemini HTTP {response.status_code}: {response.text[:400]}")
    candidate = (response.json().get("candidates") or [{}])[0]
    parts = candidate.get("content", {}).get("parts", [])
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    if not text:
        raise AIClientError(f"Gemini returned no text (finishReason={candidate.get('finishReason')})")
    return text


_PROVIDER_ERRORS = (
    anthropic.APIStatusError,
    anthropic.APIConnectionError,
    anthropic.RateLimitError,
)


async def generate_structured(
    system_prompt: str,
    user_prompt: str,
    schema: Type[T],
    max_tokens: int = 4096,
    temperature: float = 0.0,
) -> T:
    """
    Calls the model, forcing pure-JSON output that validates against `schema`.
    Tries Claude first; if Claude is unavailable (credit, rate limit, outage),
    falls back to Gemini automatically. Raises AIClientError only if every
    configured provider fails.
    """
    cloud = _settings.allow_cloud_fallback
    if not _local_on and not (cloud and (_client or _gemini_model)):
        raise AIClientError(
            "No AI provider configured. Set LOCAL_AI_URL, ANTHROPIC_API_KEY or GEMINI_API_KEY."
        )

    schema_hint = json.dumps(schema.model_json_schema(), indent=2)
    full_system = (
        f"{system_prompt}\n\n"
        "You must respond with ONLY valid JSON matching this JSON Schema. "
        "No prose, no markdown fences, no commentary before or after.\n\n"
        f"JSON Schema:\n{schema_hint}\n\n"
        "CRITICAL RULES:\n"
        "- Never invent clinical facts, diagnoses, procedures, or evidence that is not present "
        "in the supplied documents.\n"
        "- If information is not present, leave the field empty/null or mark evidence_found=false.\n"
        "- Every code you output must cite the exact supporting text/finding from the documents."
    )

    providers = []
    if _local_on:
        providers.append(("local", _call_local))
    if cloud and _client is not None:
        providers.append(("claude", _call_claude))
    if cloud and _gemini_model is not None:
        providers.append(("gemini", _call_gemini))

    last_error = None
    prompt = user_prompt

    for provider_name, call_fn in providers:
        for attempt in range(3):
            log.info("%s: calling %s (attempt %d)", schema.__name__, provider_name, attempt + 1)
            started = time.monotonic()
            try:
                # The SDKs are blocking: run them in a thread so the server stays responsive.
                raw_text = await asyncio.to_thread(call_fn, full_system, prompt, max_tokens, temperature)
            except Exception as e:  # noqa: BLE001
                log.error("%s: %s failed after %.0fs: %s: %s", schema.__name__, provider_name,
                          time.monotonic() - started, type(e).__name__, str(e)[:500])
                last_error = e
                break
            log.info("%s: %s answered in %.0fs", schema.__name__, provider_name, time.monotonic() - started)

            cleaned = _strip_code_fences(raw_text)
            try:
                data = json.loads(cleaned)
                return schema.model_validate(data)
            except Exception as e:  # noqa: BLE001
                log.warning("%s: invalid JSON from %s: %s", schema.__name__, provider_name, str(e)[:300])
                last_error = e
                prompt = (
                    f"{prompt}\n\nYour previous response failed to parse as valid JSON "
                    f"matching the schema ({e}). Return ONLY corrected valid JSON."
                )
        prompt = user_prompt

    raise AIClientError(f"All configured AI providers failed. Last error: {last_error}")

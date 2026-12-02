"""OpenAI-compatible chat provider adapter."""

from __future__ import annotations

import json
from typing import Any

from openai import AsyncOpenAI
from openai import APIError, APIConnectionError, APITimeoutError

from backend.app.core.config import settings
from backend.app.ai.security import decrypt_api_key, validate_provider_url
from backend.app.models import AISettings


async def load_provider_settings(db) -> dict[str, Any]:
    row = await db.get(AISettings, 1)
    if row is None:
        row = AISettings(id=1, provider_base_url=settings.AI_PROVIDER_BASE_URL, model=settings.AI_PROVIDER_MODEL)
        db.add(row)
        await db.flush()
    key = decrypt_api_key(row.encrypted_api_key) if row.encrypted_api_key else "ollama"
    return {
        "base_url": validate_provider_url(row.provider_base_url),
        "model": row.model,
        "api_key": key,
        "temperature": float(row.temperature),
        "max_tokens": int(row.max_tokens),
        "timeout_seconds": int(row.timeout_seconds),
        "streaming_enabled": bool(row.streaming_enabled),
        "tool_calling_enabled": bool(row.tool_calling_enabled),
        "tool_probe_passed": bool(row.tool_probe_passed),
        "custom_instructions": row.custom_instructions or "",
        "permissions": row.permissions or {},
    }


def create_client(config: dict[str, Any]) -> AsyncOpenAI:
    return AsyncOpenAI(
        base_url=config["base_url"],
        api_key=config["api_key"] or "ollama",
        timeout=config["timeout_seconds"],
        max_retries=1,
    )


def provider_error_message(error: Exception, secrets: list[str] | None = None) -> str:
    message = str(error)
    for secret in secrets or []:
        if secret:
            message = message.replace(secret, "[redacted]")
    if isinstance(error, (APIConnectionError, APITimeoutError)):
        return "Could not connect to the configured OpenAI-compatible provider. Verify the base URL, model server, and timeout."
    if isinstance(error, APIError):
        return f"Provider request failed: {message[:500]}"
    return f"AI provider error: {message[:500]}"


async def list_models(config: dict[str, Any]) -> list[str]:
    client = create_client(config)
    try:
        response = await client.models.list()
        return sorted({item.id for item in response.data})
    finally:
        await client.close()


async def probe_tool_call(config: dict[str, Any]) -> dict[str, Any]:
    client = create_client(config)
    tool = {
        "type": "function",
        "function": {
            "name": "capability_probe",
            "description": "Return the exact string probe_ok.",
            "parameters": {
                "type": "object",
                "properties": {"value": {"type": "string", "const": "probe_ok"}},
                "required": ["value"],
                "additionalProperties": False,
            },
        },
    }
    try:
        response = await client.chat.completions.create(
            model=config["model"],
            messages=[{"role": "user", "content": "Call the capability_probe tool with value probe_ok."}],
            tools=[tool],
            tool_choice={"type": "function", "function": {"name": "capability_probe"}},
            temperature=0,
            max_tokens=64,
        )
        calls = response.choices[0].message.tool_calls or []
        passed = any(
            call.function.name == "capability_probe"
            and json.loads(call.function.arguments or "{}").get("value") == "probe_ok"
            for call in calls
        )
        return {"supported": passed, "message": "Tool call returned." if passed else "The model did not return the required tool call."}
    except Exception as exc:
        return {"supported": False, "message": provider_error_message(exc, [config.get("api_key", "")])}
    finally:
        await client.close()

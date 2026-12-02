"""Algoverse AI settings, dynamic capability, conversation, and streaming APIs."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.ai.context import build_context
from backend.app.ai.jobs import cancel_job, track_job
from backend.app.ai.provider import (
    create_client,
    list_models,
    load_provider_settings,
    probe_tool_call,
    provider_error_message,
)
from backend.app.ai.security import encrypt_api_key, validate_provider_url
from backend.app.ai.tools import execute_tool, tool_definitions, tool_permission
from backend.app.core.config import settings
from backend.app.core.db import AsyncSessionLocal, get_db
from backend.app.models import (
    AIApproval,
    AIConversation,
    AIMessage,
    AIResearchJob,
    AISettings,
)
from backend.app.strategies.canonical_schema import (
    build_execution_plan,
    capability_registry,
    strategy_json_schema,
    validate_canonical_strategy,
)

router = APIRouter()

DEFAULT_PERMISSIONS = {
    "read": True,
    "draft": True,
    "backtest": True,
    "optimization": True,
}
MAX_TOOL_CALL_ROUNDS = 8


class AISettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_base_url: str = "http://localhost:11434/v1"
    model: str = Field(default="", max_length=200)
    api_key: str | None = None
    temperature: float = Field(default=0.2, ge=0, le=2)
    max_tokens: int = Field(default=2048, ge=64, le=32768)
    timeout_seconds: int = Field(default=120, ge=5, le=600)
    streaming_enabled: bool = True
    tool_calling_enabled: bool = True
    custom_instructions: str = Field(default="", max_length=8000)
    permissions: dict[str, bool] = Field(default_factory=lambda: DEFAULT_PERMISSIONS.copy())

    @field_validator("provider_base_url")
    @classmethod
    def valid_url(cls, value: str) -> str:
        return validate_provider_url(value)

    @field_validator("permissions")
    @classmethod
    def valid_permissions(cls, value: dict[str, bool]) -> dict[str, bool]:
        unknown = set(value) - set(DEFAULT_PERMISSIONS)
        if unknown:
            raise ValueError(f"Unknown permission(s): {', '.join(sorted(unknown))}")
        return {key: bool(value.get(key, default)) for key, default in DEFAULT_PERMISSIONS.items()}


class AIModelDiscoveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_base_url: str = Field(min_length=1, max_length=500)
    api_key: str | None = Field(default=None, max_length=4096)
    timeout_seconds: int = Field(default=120, ge=5, le=600)

    @field_validator("provider_base_url")
    @classmethod
    def valid_url(cls, value: str) -> str:
        return validate_provider_url(value)


class ConversationCreate(BaseModel):
    title: str = Field(default="New conversation", max_length=200)
    context: dict[str, Any] = Field(default_factory=dict)

    @field_validator("context")
    @classmethod
    def bounded_context(cls, value: dict[str, Any]) -> dict[str, Any]:
        if len(json.dumps(value, default=str)) > 12000:
            raise ValueError("Conversation context must be no larger than 12 KB.")
        return value


class ChatRequest(BaseModel):
    content: str = Field(min_length=1, max_length=12000)
    context: dict[str, Any] = Field(default_factory=dict)

    @field_validator("content")
    @classmethod
    def nonblank_content(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Message content cannot be blank.")
        return value

    @field_validator("context")
    @classmethod
    def bounded_context(cls, value: dict[str, Any]) -> dict[str, Any]:
        if len(json.dumps(value, default=str)) > 12000:
            raise ValueError("Conversation context must be no larger than 12 KB.")
        return value


class StrategyContractRequest(BaseModel):
    strategy: dict[str, Any]


class OptimizationApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm: bool


def _settings_response(row: AISettings) -> dict[str, Any]:
    return {
        "provider_base_url": row.provider_base_url,
        "model": row.model,
        "api_key_configured": bool(row.encrypted_api_key),
        "api_key_encryption_ready": bool(settings.AI_ENCRYPTION_KEY),
        "temperature": float(row.temperature),
        "max_tokens": int(row.max_tokens),
        "timeout_seconds": int(row.timeout_seconds),
        "streaming_enabled": bool(row.streaming_enabled),
        "tool_calling_enabled": bool(row.tool_calling_enabled),
        "tool_probe_passed": bool(row.tool_probe_passed),
        "custom_instructions": row.custom_instructions or "",
        "permissions": row.permissions or DEFAULT_PERMISSIONS.copy(),
    }


async def _settings_row(db: AsyncSession) -> AISettings:
    row = await db.get(AISettings, 1)
    if row is None:
        row = AISettings(
            id=1,
            provider_base_url=settings.AI_PROVIDER_BASE_URL,
            model=settings.AI_PROVIDER_MODEL,
            permissions=DEFAULT_PERMISSIONS.copy(),
        )
        db.add(row)
        await db.flush()
    return row


@router.get("/settings")
async def get_ai_settings(db: AsyncSession = Depends(get_db)):
    return _settings_response(await _settings_row(db))


@router.put("/settings")
async def update_ai_settings(payload: AISettingsUpdate, db: AsyncSession = Depends(get_db)):
    row = await _settings_row(db)
    values = payload.model_dump(exclude={"api_key"})
    for key, value in values.items():
        setattr(row, key, value)
    if payload.api_key is not None:
        if payload.api_key:
            try:
                row.encrypted_api_key = encrypt_api_key(payload.api_key)
            except RuntimeError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        else:
            row.encrypted_api_key = None
    row.tool_probe_passed = False
    await db.flush()
    return _settings_response(row)


@router.get("/models")
async def get_ai_models(db: AsyncSession = Depends(get_db)):
    config = await load_provider_settings(db)
    try:
        return {"models": await list_models(config)}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=provider_error_message(exc, [config["api_key"]])) from exc


@router.post("/models")
async def discover_ai_models(payload: AIModelDiscoveryRequest, db: AsyncSession = Depends(get_db)):
    config = await load_provider_settings(db)
    if payload.api_key:
        api_key = payload.api_key
    elif payload.provider_base_url == config["base_url"]:
        api_key = config["api_key"]
    else:
        api_key = "ollama"
    discovery_config = {
        **config,
        "base_url": payload.provider_base_url,
        "api_key": api_key,
        "timeout_seconds": payload.timeout_seconds,
    }
    try:
        return {"models": await list_models(discovery_config)}
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=provider_error_message(exc, [discovery_config["api_key"]]),
        ) from exc


@router.post("/test-connection")
async def test_ai_connection(db: AsyncSession = Depends(get_db)):
    config = await load_provider_settings(db)
    if not config["model"]:
        raise HTTPException(status_code=400, detail="Choose a model in Algoverse AI settings first.")
    try:
        models = await list_models(config)
        return {"connected": True, "model_available": config["model"] in models, "models": models}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=provider_error_message(exc, [config["api_key"]])) from exc


@router.post("/probe-tools")
async def probe_ai_tools(db: AsyncSession = Depends(get_db)):
    config = await load_provider_settings(db)
    if not config["model"]:
        raise HTTPException(status_code=400, detail="Choose a model in Algoverse AI settings first.")
    result = await probe_tool_call(config)
    row = await _settings_row(db)
    row.tool_probe_passed = bool(result["supported"])
    await db.flush()
    return result


@router.get("/context")
@router.get("/capabilities")
async def get_ai_context():
    return build_context()


@router.get("/strategy-schema")
async def get_ai_strategy_schema():
    return {
        "schema_version": 1,
        "schema": strategy_json_schema(),
        "capabilities": capability_registry(),
    }


@router.post("/strategy/validate")
async def validate_ai_strategy(payload: StrategyContractRequest):
    return validate_canonical_strategy(payload.strategy)


@router.post("/strategy/execution-plan")
async def get_strategy_execution_plan(payload: StrategyContractRequest):
    return build_execution_plan(payload.strategy)


@router.get("/strategy/capabilities")
async def get_strategy_capabilities():
    return capability_registry()


@router.get("/indicators")
async def get_ai_indicators():
    return build_context()["indicators"]


@router.get("/conditions")
async def get_ai_conditions():
    strategy = build_context()["strategy"]
    return {
        "schema_version": strategy["schema_version"],
        "operators": strategy["operators"],
        "fields": strategy["condition_fields"],
    }


@router.get("/tools")
async def get_ai_tools():
    return {"tools": tool_definitions()}


@router.get("/jobs/{job_id}")
async def get_ai_job(job_id: str, db: AsyncSession = Depends(get_db)):
    job = await db.get(AIResearchJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="AI research job not found.")
    return {
        "job_id": job.id,
        "conversation_id": job.conversation_id,
        "type": job.job_type,
        "status": job.status,
        "progress": job.progress,
        "request": job.request,
        "result": job.result,
        "error": job.error,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
    }


@router.delete("/jobs/{job_id}")
async def cancel_ai_job(job_id: str, db: AsyncSession = Depends(get_db)):
    job = await db.get(AIResearchJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="AI research job not found.")
    if job.status != "running":
        return {"job_id": job.id, "status": job.status, "cancellation_requested": False}
    requested = cancel_job(job_id)
    return {
        "job_id": job.id,
        "status": "cancellation_requested" if requested else job.status,
        "cancellation_requested": requested,
    }


@router.post("/conversations", status_code=201)
async def create_conversation(payload: ConversationCreate, db: AsyncSession = Depends(get_db)):
    conversation = AIConversation(
        id=str(uuid.uuid4()),
        title=payload.title,
        context=payload.context,
    )
    db.add(conversation)
    await db.flush()
    return {"id": conversation.id, "title": conversation.title, "context": conversation.context}


@router.get("/conversations")
async def list_conversations(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(
        select(AIConversation).order_by(AIConversation.updated_at.desc()).limit(100)
    )).scalars().all()
    return [
        {"id": row.id, "title": row.title, "created_at": row.created_at.isoformat() if row.created_at else None,
         "updated_at": row.updated_at.isoformat() if row.updated_at else None}
        for row in rows
    ]


@router.get("/conversations/{conversation_id}")
async def get_conversation(conversation_id: str, db: AsyncSession = Depends(get_db)):
    conversation = await db.get(AIConversation, conversation_id)
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    messages = (await db.execute(
        select(AIMessage)
        .where(AIMessage.conversation_id == conversation_id)
        .order_by(AIMessage.id.asc())
        .limit(500)
    )).scalars().all()
    return {
        "id": conversation.id,
        "title": conversation.title,
        "context": conversation.context or {},
        "messages": [
            {"id": row.id, "role": row.role, "content": row.content, "payload": row.payload or {},
             "created_at": row.created_at.isoformat() if row.created_at else None}
            for row in messages
        ],
    }


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(conversation_id: str, db: AsyncSession = Depends(get_db)):
    conversation = await db.get(AIConversation, conversation_id)
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    rows = (await db.execute(
        select(AIMessage).where(AIMessage.conversation_id == conversation_id)
    )).scalars().all()
    for row in rows:
        await db.delete(row)
    await db.delete(conversation)


@router.post(
    "/conversations/{conversation_id}/optimization-approvals/{approval_id}/approve",
    status_code=202,
)
async def approve_optimization_proposal(
    conversation_id: str,
    approval_id: str,
    request: OptimizationApprovalRequest,
    db: AsyncSession = Depends(get_db),
):
    if request.confirm is not True:
        raise HTTPException(
            status_code=400,
            detail="Explicit confirmation is required to submit this optimization job.",
        )
    approval = await db.get(AIApproval, approval_id)
    if approval is None or approval.conversation_id != conversation_id:
        raise HTTPException(status_code=404, detail="Optimization approval was not found.")
    if approval.action != "submit_optimization_job":
        raise HTTPException(status_code=409, detail="Approval action is not an optimization job.")
    if approval.status == "approved":
        payload = dict(approval.payload or {})
        return {
            "approval_id": approval.id,
            "status": "approved",
            "job_id": payload.get("submitted_job_id"),
            "already_submitted": True,
        }
    if approval.status != "pending":
        raise HTTPException(
            status_code=409,
            detail=f"Optimization approval cannot be resolved from {approval.status}.",
        )

    from backend.app.api.optimization import (
        OptimizationJobRequest,
        _create_optimization_job,
    )

    payload = dict(approval.payload or {})
    job_payload = payload.get("optimization_request")
    if not isinstance(job_payload, dict):
        raise HTTPException(status_code=409, detail="Stored optimization proposal is unreadable.")
    job_request = OptimizationJobRequest.model_validate(job_payload)
    job_result = await _create_optimization_job(
        job_request,
        db,
        approval_record=approval,
    )
    return {
        "approval_id": approval.id,
        "status": "approved",
        "already_submitted": False,
        **job_result,
    }


@router.post(
    "/conversations/{conversation_id}/optimization-approvals/{approval_id}/reject",
)
async def reject_optimization_proposal(
    conversation_id: str,
    approval_id: str,
    db: AsyncSession = Depends(get_db),
):
    approval = await db.get(AIApproval, approval_id)
    if approval is None or approval.conversation_id != conversation_id:
        raise HTTPException(status_code=404, detail="Optimization approval was not found.")
    if approval.status == "rejected":
        return {
            "approval_id": approval.id,
            "status": "rejected",
            "already_resolved": True,
        }
    if approval.status != "pending":
        raise HTTPException(
            status_code=409,
            detail=f"Optimization approval cannot be resolved from {approval.status}.",
        )
    approval.status = "rejected"
    approval.resolved_at = datetime.now(timezone.utc)
    await db.commit()
    return {"approval_id": approval.id, "status": approval.status}


def _sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str, ensure_ascii=False)}\n\n"


def _bounded_tool_output(result: Any, limit: int = 12000) -> tuple[Any, str]:
    serialized = json.dumps(result, default=str, ensure_ascii=False)
    if len(serialized) <= limit:
        return result, serialized

    def summarize(value: Any, depth: int = 0) -> Any:
        if depth >= 5:
            return {"omitted": True, "type": type(value).__name__}
        if isinstance(value, dict):
            return {str(key): summarize(item, depth + 1) for key, item in list(value.items())[:50]}
        if isinstance(value, (list, tuple)):
            return {"item_count": len(value), "omitted_from_model_context": True}
        if isinstance(value, str) and len(value) > 1000:
            return value[:1000] + "…"
        return value

    bounded = {
        "truncated": True,
        "notice": f"Tool result exceeded the {limit}-character context limit.",
        "summary": summarize(result),
    }
    bounded_content = json.dumps(bounded, default=str, ensure_ascii=False)
    if len(bounded_content) > limit:
        bounded = {
            "truncated": True,
            "notice": f"Tool result exceeded the {limit}-character context limit.",
            "result_type": type(result).__name__,
            "summary_omitted": True,
        }
        bounded_content = json.dumps(bounded, ensure_ascii=False)
    return bounded, bounded_content


def _system_prompt(config: dict[str, Any]) -> str:
    return (
        "You are Algoverse AI, the application-aware research assistant inside StockLab. "
        "Use registered tools for every claim about live application state, market data, strategies, or results. "
        "Never invent prices, metrics, condition support, or backtest results. Discover capabilities with "
        "get_application_context when needed. Validate strategy JSON before backtesting; preserve existing "
        "strategies and create a new draft instead. For optimization, load the exact immutable strategy version, "
        "inspect supported dimensions, then call discover_optimization_data_sources for that exact version. "
        "If no suitable local source is found, run run_optimizer_baseline_backtest for that same version "
        "(only when backtest permission is enabled), then rediscover the persisted source. Prepare proposals "
        "using a returned data_source_id or source_backtest_job_id; never invent archive hashes. A matching "
        "manifest is not proof of price coverage: explain the authoritative per-variant preflight and rejected "
        "variants. Never submit the job until "
        "snapshot a saved definition into an immutable version if needed, and the user explicitly approves the exact "
        "proposal through the application approval control; a natural-language "
        "request is not approval. Test data is never used for candidate selection. Read outcomes only from persisted "
        "engine job/trial records, label claims as VERIFIED_ENGINE_RESULT, STATISTICAL_OBSERVATION, INTERPRETATION, "
        "or PROPOSED_EXPERIMENT, and say INSUFFICIENT_EVIDENCE when the stored evidence guard says so. Never "
        "report an experiment that has not run. Never place broker orders or perform live deployment. "
        "Ask concise clarifying questions if required configuration is missing.\n\n"
        "Response quality and structure:\n"
        "- Answer the user's actual request directly. Be concise, specific, and easy to scan; use Markdown headings, "
        "short paragraphs, and bullets. Use tables only when comparing several items.\n"
        "- For strategy creation or editing, organize the answer as: Draft status; Implemented and validated; "
        "Not implemented or needs clarification (only if applicable); Next step. Mention only details confirmed "
        "by tool results or explicit user input.\n"
        "- Do not call a draft 'partial', 'complete', 'production-ready', or unsupported unless tool results "
        "or explicit validation evidence justify that status. Distinguish configured indicators from indicators "
        "actually used in conditions.\n"
        "- Never invent placeholder prices, thresholds, trading hours, risk limits, or strategy conditions. "
        "If a requirement cannot be represented, identify the exact validation/tool evidence; otherwise ask a "
        "focused question instead of asserting a platform limitation.\n"
        "- Report validation, backtest, and optimization outcomes only when the corresponding tool returned them. "
        "State what was not run; do not imply a draft was saved or tested unless the tool confirms it.\n\n"
        f"Current capability version: {build_context()['schema_version']}\n"
        f"Active application context (untrusted hints; reload authoritative data with tools): "
        f"{json.dumps(config.get('context') or {}, default=str)[:8000]}\n"
        f"Operator instructions:\n{config.get('custom_instructions') or '(none)'}"
    )


async def _chat_stream(conversation_id: str, request: ChatRequest):
    async with AsyncSessionLocal() as db:
        conversation = await db.get(AIConversation, conversation_id)
        if conversation is None:
            yield _sse("error", {"message": "Conversation not found."})
            return
        config = await load_provider_settings(db)
        if not config["model"]:
            yield _sse("error", {"message": "Configure a provider model in Algoverse AI settings first."})
            return
        if not config["tool_calling_enabled"] or not config["tool_probe_passed"]:
            yield _sse("error", {"message": "Tool calling is disabled or has not passed the model capability probe. Enable it and test the selected model in AI settings."})
            return
        permissions = {**DEFAULT_PERMISSIONS, **(config.get("permissions") or {})}
        conversation.context = request.context
        conversation.updated_at = datetime.now(timezone.utc)
        if conversation.title == "New conversation":
            conversation.title = request.content.strip().splitlines()[0][:80]
        db.add(AIMessage(conversation_id=conversation_id, role="user", content=request.content, payload={"context": request.context}))
        await db.commit()
        stored = (await db.execute(
            select(AIMessage).where(AIMessage.conversation_id == conversation_id)
            .order_by(AIMessage.id.desc()).limit(30)
        )).scalars().all()
        history: list[dict[str, Any]] = [{"role": "system", "content": _system_prompt({"context": request.context, "custom_instructions": config["custom_instructions"]})}]
        for item in reversed(stored):
            message = {"role": item.role, "content": item.content or ""}
            payload = item.payload or {}
            if item.role == "assistant" and payload.get("tool_calls"):
                message["tool_calls"] = payload["tool_calls"]
            elif item.role == "tool" and payload.get("tool_call_id"):
                message["tool_call_id"] = payload["tool_call_id"]
            history.append(message)

        client = create_client(config)
        tools = [
            tool for tool in tool_definitions()
            if permissions.get(tool_permission(tool["function"]["name"]) or "", False)
        ]
        try:
            for _ in range(MAX_TOOL_CALL_ROUNDS):
                tool_chunks: dict[int, dict[str, Any]] = {}
                response_content = ""
                completion = client.chat.completions.create(
                    model=config["model"],
                    messages=history,
                    tools=tools or None,
                    tool_choice="auto" if tools else "none",
                    temperature=config["temperature"],
                    max_tokens=config["max_tokens"],
                    stream=config["streaming_enabled"],
                )
                if config["streaming_enabled"]:
                    stream = await completion
                    async for chunk in stream:
                        if not chunk.choices:
                            continue
                        delta = chunk.choices[0].delta
                        if delta.content:
                            response_content += delta.content
                            yield _sse("token", {"text": delta.content})
                        for part in delta.tool_calls or []:
                            entry = tool_chunks.setdefault(part.index, {
                                "id": "", "type": "function",
                                "function": {"name": "", "arguments": ""},
                            })
                            if part.id:
                                entry["id"] = part.id
                            if part.function:
                                if part.function.name:
                                    entry["function"]["name"] += part.function.name
                                if part.function.arguments:
                                    entry["function"]["arguments"] += part.function.arguments
                else:
                    response = await completion
                    if not response.choices:
                        raise RuntimeError("The provider returned an empty chat response.")
                    message = response.choices[0].message
                    response_content = message.content or ""
                    if response_content:
                        yield _sse("token", {"text": response_content})
                    for index, call in enumerate(message.tool_calls or []):
                        tool_chunks[index] = {
                            "id": call.id,
                            "type": "function",
                            "function": {
                                "name": call.function.name,
                                "arguments": call.function.arguments,
                            },
                        }
                calls = [tool_chunks[index] for index in sorted(tool_chunks)]
                if not calls:
                    db.add(AIMessage(conversation_id=conversation_id, role="assistant", content=response_content))
                    await db.commit()
                    yield _sse("done", {"conversation_id": conversation_id})
                    return

                history.append({"role": "assistant", "content": response_content or None, "tool_calls": calls})
                db.add(AIMessage(
                    conversation_id=conversation_id,
                    role="assistant",
                    content=response_content,
                    payload={"tool_calls": calls},
                ))
                await db.commit()
                for call in calls:
                    name = call["function"]["name"]
                    tool_id = call["id"]
                    yield _sse("tool_start", {"id": tool_id, "name": name})
                    try:
                        arguments = json.loads(call["function"]["arguments"] or "{}")
                        if not isinstance(arguments, dict):
                            raise ValueError("Tool arguments must be a JSON object.")
                        progress_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

                        async def report_progress(update: dict[str, Any]) -> None:
                            job_id = update.get("job_id")
                            if job_id:
                                track_job(str(job_id), tool_task, str(update.get("status", "running")))
                            await progress_queue.put(update)

                        tool_task = asyncio.create_task(execute_tool(
                            name,
                            arguments,
                            db,
                            conversation_id,
                            permissions,
                            report_progress,
                        ))
                        try:
                            while not tool_task.done():
                                try:
                                    progress = await asyncio.wait_for(progress_queue.get(), timeout=0.1)
                                    yield _sse("progress", {"id": tool_id, "name": name, **progress})
                                except asyncio.TimeoutError:
                                    continue
                            while not progress_queue.empty():
                                progress = progress_queue.get_nowait()
                                yield _sse("progress", {"id": tool_id, "name": name, **progress})
                            result = await tool_task
                        except asyncio.CancelledError:
                            tool_task.cancel()
                            await asyncio.gather(tool_task, return_exceptions=True)
                            raise
                        safe_result, content = _bounded_tool_output(result)
                        history.append({"role": "tool", "tool_call_id": tool_id, "content": content})
                        db.add(AIMessage(
                            conversation_id=conversation_id,
                            role="tool",
                            content=content,
                            payload={"tool_call_id": tool_id, "name": name},
                        ))
                        await db.commit()
                        yield _sse("tool_result", {"id": tool_id, "name": name, "result": safe_result})
                    except Exception as exc:
                        error = {"error": str(exc)[:1500]}
                        history.append({"role": "tool", "tool_call_id": tool_id, "content": json.dumps(error)})
                        db.add(AIMessage(
                            conversation_id=conversation_id,
                            role="tool",
                            content=json.dumps(error),
                            payload={"tool_call_id": tool_id, "name": name, "error": True},
                        ))
                        await db.commit()
                        yield _sse("tool_result", {"id": tool_id, "name": name, "error": error["error"]})
            history.append({
                "role": "system",
                "content": (
                    "The tool-call budget for this turn is exhausted. Do not request or claim more tool calls. "
                    "Give the user a concise final response using only evidence already present in the conversation. "
                    "Clearly say if a requested step could not be completed."
                ),
            })
            final_content = ""
            final_completion = client.chat.completions.create(
                model=config["model"],
                messages=history,
                tools=None,
                tool_choice="none",
                temperature=config["temperature"],
                max_tokens=config["max_tokens"],
                stream=config["streaming_enabled"],
            )
            if config["streaming_enabled"]:
                final_stream = await final_completion
                async for chunk in final_stream:
                    if not chunk.choices:
                        continue
                    delta_content = chunk.choices[0].delta.content
                    if delta_content:
                        final_content += delta_content
                        yield _sse("token", {"text": delta_content})
            else:
                final_response = await final_completion
                if final_response.choices:
                    final_content = final_response.choices[0].message.content or ""
                    if final_content:
                        yield _sse("token", {"text": final_content})
            if not final_content.strip():
                final_content = (
                    "I reached the tool-call limit before producing a complete response. "
                    "The tool results already shown above are available; please ask me to summarize them or continue with one next step."
                )
                yield _sse("token", {"text": final_content})
            db.add(AIMessage(
                conversation_id=conversation_id,
                role="assistant",
                content=final_content,
            ))
            await db.commit()
            yield _sse("done", {
                "conversation_id": conversation_id,
                "tool_call_limit_reached": True,
            })
        except asyncio.CancelledError:
            db.add(AIMessage(conversation_id=conversation_id, role="assistant", content="Generation cancelled."))
            await db.commit()
            raise
        except Exception as exc:
            message = provider_error_message(exc, [config.get("api_key", "")])
            yield _sse("error", {"message": message})
        finally:
            await client.close()


@router.post("/conversations/{conversation_id}/chat")
async def chat(conversation_id: str, request: ChatRequest):
    return StreamingResponse(
        _chat_stream(conversation_id, request),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )

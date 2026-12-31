"""HTTP route handlers for the helpdesk service."""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse

from agent.graph import HelpdeskAgent
from api.schemas import (
    ChatRequest,
    ChatResponse,
    CustomerInquiryDraftRequest,
    CustomerInquiryDraftResponse,
    EmailDraftApprovalRequest,
    EmailDraftCreateRequest,
    EmailDraftRejectionRequest,
    EmailDraftSendRequest,
    EngineerAssignmentRequest,
    HealthCheckResponse,
    JobCreateRequest,
    JobLockRequest,
    TicketClassificationResponse,
    TicketIntakeRequest,
    TicketJobCreateRequest,
)
from auth.dependencies import (
    require_permission,
)
from auth.rbac import Permission, Role
from db.models import User
from rules.escalation_engine import EscalationEngine
from services.operations import (
    AuthorizationError,
    BusinessRuleError,
    CustomerIdentity,
    HelpdeskOperationsService,
)
from workers.tasks import process_ticket_async

router = APIRouter()

logger = logging.getLogger(__name__)

_RequireTicketRead = Depends(require_permission(Permission.TICKET_READ.value))
_RequireJobRead = Depends(require_permission(Permission.JOB_READ.value))
_RequireCustomerRead = Depends(require_permission(Permission.CUSTOMER_READ.value))
_RequireTicketCreate = Depends(require_permission(Permission.TICKET_CREATE.value))
_RequireTicketUpdate = Depends(require_permission(Permission.TICKET_UPDATE.value))
_RequireJobCreate = Depends(require_permission(Permission.JOB_CREATE.value))
_RequireJobUpdate = Depends(require_permission(Permission.JOB_UPDATE.value))
_RequireJobAssign = Depends(require_permission(Permission.JOB_ASSIGN.value))
_RequireAgentExecute = Depends(require_permission(Permission.AGENT_EXECUTE.value))
_RequireConversationRead = Depends(
    require_permission(Permission.CONVERSATION_READ.value)
)


def _resolve_customer_id(current_user: User, requested: str | None) -> str:
    """Return the customer id a request is allowed to act on.

    Legacy payloads carry ``customer_id`` in the body. Trusting it would let any
    authenticated caller act as a different customer, because the authorization
    layer downstream validates against whatever id it is handed. For a
    ``CUSTOMER`` the id therefore comes from the authenticated account and a
    mismatching body value is rejected. Staff roles legitimately act on behalf
    of a customer, so their requested id is used.
    """

    if (current_user.role or "").upper() == Role.CUSTOMER.value:
        own_id = getattr(current_user, "customer_id", None)
        if not own_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Account is not linked to a customer record.",
            )
        if requested and requested != own_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cannot act on behalf of another customer.",
            )
        return own_id

    if not requested:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="customer_id is required.",
        )
    return requested


def _extract_sources(result: dict[str, Any]) -> list[str]:
    sources: list[str] = []
    tool_result = result.get("tool_result") or None
    if result.get("rag_result"):
        rag_res = result["rag_result"]
        sources = [
            str(doc.metadata["source"])
            for doc in getattr(rag_res, "retrieved_chunks", [])
            if hasattr(doc, "metadata") and "source" in doc.metadata
        ]
    elif tool_result and isinstance(tool_result, dict):
        if "sources" in tool_result and isinstance(tool_result["sources"], list):
            sources = [str(s) for s in tool_result["sources"]]
        elif "source" in tool_result:
            sources = [str(tool_result["source"])]
    return sources


@router.get("/dashboard")
async def dashboard() -> FileResponse:
    """Serve the dashboard HTML user interface."""
    html_path = Path(__file__).resolve().parents[2] / "static" / "index.html"
    return FileResponse(html_path)


@router.get("/")
async def root() -> dict[str, str]:
    """Root health and service status endpoint."""
    return {
        "status": "ok",
        "message": "Helpdesk AI Agent API",
        "version": "0.1.0",
    }


@router.post("/chat", response_model=ChatResponse)
async def chat(
    payload: ChatRequest,
    request: Request,
    current_user: User = _RequireAgentExecute,
) -> ChatResponse:
    """Process a support question asynchronously via the LangGraph agent."""
    if not payload.message.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Message cannot be empty or whitespace only",
        )

    agent = getattr(request.app.state, "agent", None)
    if agent is None:
        agent = HelpdeskAgent()

    try:
        result = await asyncio.to_thread(agent.invoke, payload.message)
    except Exception as err:
        # The underlying error may contain connection strings, prompts, or
        # stack detail, so the client gets a generic message and the detail
        # stays in the server log.
        logger.exception("Agent execution failed on POST /chat")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The assistant could not process this request.",
        ) from err

    response_text = result.get("final_response") or result.get("response") or ""
    tool_name = result.get("tool_name") or None
    tool_result = result.get("tool_result") or None
    route = result.get("route") or None

    return ChatResponse(
        response=response_text,
        route=route,
        tool_name=tool_name,
        tool_result=tool_result,
        sources=_extract_sources(result),
        refused=bool(result.get("guardrail_refused")),
        refusal_reason=result.get("guardrail_reason") or None,
    )


@router.post("/api/v1/tickets/{ticket_id}/process-async", status_code=202)
async def process_ticket(
    ticket_id: str,
    current_user: User = _RequireTicketUpdate,
) -> dict[str, str]:
    """Queue asynchronous classification and escalation processing."""
    task = process_ticket_async.delay(ticket_id)
    return {"task_id": task.id, "status": "queued"}


@router.get("/health", response_model=HealthCheckResponse)
async def health(request: Request) -> HealthCheckResponse:
    """Report whether the classifier is ready to serve requests."""
    classifier = getattr(request.app.state, "classifier", None)
    return HealthCheckResponse(
        status="ok" if classifier is not None else "degraded",
        version=request.app.version,
        models_loaded=classifier is not None,
    )


@router.get("/api/v1/tickets")
async def list_tickets(
    request: Request,
    current_user: User = _RequireTicketRead,
) -> dict[str, Any]:
    """Return tickets for the support-desk dashboard."""
    repository = getattr(request.app.state, "repository", None)
    if repository is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Repository not ready")
    return {"tickets": repository.list_tickets()}


@router.get("/api/v1/jobs")
async def list_jobs(
    request: Request,
    current_user: User = _RequireJobRead,
) -> dict[str, Any]:
    """Return jobs for the support-desk dashboard."""
    repository = getattr(request.app.state, "repository", None)
    if repository is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Repository not ready")
    return {"jobs": repository.list_jobs()}


@router.get("/api/v1/customers")
async def list_customers(
    request: Request,
    current_user: User = _RequireCustomerRead,
) -> dict[str, Any]:
    """Return customers for the dashboard and test simulator."""
    repository = getattr(request.app.state, "repository", None)
    if repository is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Repository not ready")
    return {"customers": repository.list_customers()}


@router.get("/api/v1/support/email-drafts")
async def list_email_drafts(
    request: Request,
    status: str | None = None,
    current_user: User = _RequireTicketRead,
) -> dict[str, Any]:
    """Return email drafts, optionally filtered by review status."""
    repository = getattr(request.app.state, "repository", None)
    if repository is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Repository not ready")
    return {"drafts": repository.list_email_drafts(status=status)}


@router.get("/api/v1/simulator/conversations")
async def simulator_conversations(
    customer_id: str,
    request: Request,
    current_user: User = _RequireConversationRead,
) -> dict[str, Any]:
    """Return stored simulator conversations for a customer."""
    # The simulator store has no company column, so company staff can't use it.
    if current_user.role.upper() in (Role.TENANT_ADMIN.value, Role.SUPPORT_AGENT.value):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not available to staff.")
    customer_id = _resolve_customer_id(current_user, customer_id)
    conv_repo = getattr(request.app.state, "conv_repository", None)
    if conv_repo is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Conversation repository not ready"
        )
    threads = conv_repo.list_threads(customer_id=customer_id)
    return {
        "conversations": [
            {
                "thread_id": thread.thread_id,
                "ticket_id": thread.ticket_id,
                "subject": thread.subject,
                "updated_at": thread.updated_at,
                "messages": [
                    {
                        "sender_type": message.sender_type,
                        "content": message.content,
                        "created_at": message.created_at,
                    }
                    for message in conv_repo.get_messages(
                        thread.thread_id, customer_id=customer_id
                    )
                ],
            }
            for thread in threads
        ]
    }


@router.get("/api/v1/support/sent-emails")
async def list_sent_emails(
    customer_id: str,
    request: Request,
    current_user: User = _RequireTicketRead,
) -> dict[str, Any]:
    """Return sent customer replies for simulator synchronization."""
    customer_id = _resolve_customer_id(current_user, customer_id)
    repository = getattr(request.app.state, "repository", None)
    if repository is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Repository not ready")
    rows = repository.sql_connection.execute(
        "SELECT id, ticket_id, customer_id, body, created_at FROM sent_emails "
        "WHERE customer_id = ? ORDER BY created_at DESC LIMIT 100",
        (customer_id,),
    ).fetchall()
    return {"sent_emails": [dict(row) for row in rows]}


@router.post("/api/v1/tickets/classify", response_model=TicketClassificationResponse)
async def classify_ticket(
    payload: TicketIntakeRequest,
    request: Request,
    current_user: User = _RequireTicketCreate,
) -> TicketClassificationResponse:
    """Classify and route a newly submitted ticket."""
    classifier = getattr(request.app.state, "classifier", None)
    if classifier is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Model not ready")
    prediction = classifier.predict(f"{payload.title}. {payload.description}")
    result = EscalationEngine().evaluate_ticket_rules(
        {"ticket": payload.model_dump(), "open_invoices": []},
        {
            "category": prediction.category,
            "priority": prediction.priority,
            "confidence_score": prediction.confidence_score,
        },
    )
    return TicketClassificationResponse(
        predicted_category=prediction.category,
        predicted_priority=prediction.priority,
        confidence_score=prediction.confidence_score,
        should_escalate=result.should_escalate,
        assigned_queue=result.target_queue,
        requires_human_handoff=result.requires_human_handoff,
        reasons=result.reasons,
    )


@router.get("/api/v1/tickets/{ticket_id}/context")
async def ticket_context(
    ticket_id: str,
    request: Request,
    current_user: User = _RequireTicketRead,
) -> dict[str, Any]:
    """Return the complete SQL and transcript context for a ticket."""
    repository = getattr(request.app.state, "repository", None)
    if repository is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Repository not ready")
    context = repository.get_complete_ticket_context(ticket_id)
    if context is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Ticket not found")
    return context


def _operations(request: Request) -> HelpdeskOperationsService:
    repository = getattr(request.app.state, "repository", None)
    if repository is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Repository not ready")
    return HelpdeskOperationsService(repository.sql_connection)


def _handle_operation_error(err: Exception) -> None:
    if isinstance(err, AuthorizationError):
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(err)) from err
    if isinstance(err, LookupError):
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(err)) from err
    if isinstance(err, BusinessRuleError):
        raise HTTPException(status.HTTP_409_CONFLICT, str(err)) from err
    raise err


@router.post("/api/v1/jobs", status_code=201)
async def create_job(
    payload: JobCreateRequest,
    request: Request,
    current_user: User = _RequireJobCreate,
) -> dict[str, Any]:
    """Create a job for an authenticated customer."""
    try:
        return _operations(request).create_job(
            CustomerIdentity(
                customer_id=_resolve_customer_id(current_user, payload.customer_id)
            ),
            title=payload.title,
            description=payload.description,
            required_skill=payload.required_skill,
            service_area=payload.service_area,
            priority=payload.priority,
            scheduled_at=payload.scheduled_at,
        )
    except Exception as err:
        _handle_operation_error(err)
        raise


@router.post("/api/v1/tickets/{ticket_id}/create-job", status_code=201)
async def create_job_for_ticket(
    ticket_id: str,
    payload: TicketJobCreateRequest,
    request: Request,
    current_user: User = _RequireJobCreate,
) -> dict[str, Any]:
    """Create a job for a customer ticket, auto-assign an engineer, or escalate."""
    try:
        return _operations(request).create_job_for_ticket(
            CustomerIdentity(
                customer_id=_resolve_customer_id(current_user, payload.customer_id)
            ),
            ticket_id=ticket_id,
            title=payload.title,
            description=payload.description,
            required_skill=payload.required_skill,
            service_area=payload.service_area,
            priority=payload.priority,
            scheduled_at=payload.scheduled_at,
        )
    except Exception as err:
        _handle_operation_error(err)
        raise


@router.post("/api/v1/jobs/{job_id}/lock")
async def lock_job(
    job_id: str,
    payload: JobLockRequest,
    request: Request,
    current_user: User = _RequireJobUpdate,
) -> dict[str, Any]:
    """Lock a customer-owned job in a validated backend operation."""
    try:
        return _operations(request).lock_job(
            CustomerIdentity(
                customer_id=_resolve_customer_id(current_user, payload.customer_id)
            ),
            job_id=job_id,
        )
    except Exception as err:
        _handle_operation_error(err)
        raise


@router.post("/api/v1/support/jobs/{job_id}/assign-engineer")
async def assign_engineer(
    job_id: str,
    payload: EngineerAssignmentRequest,
    request: Request,
    current_user: User = _RequireJobAssign,
) -> dict[str, Any]:
    """Assign an eligible engineer through a human support operation."""
    try:
        return _operations(request).assign_engineer(
            job_id=job_id,
            engineer_id=payload.engineer_id,
            reviewer=payload.reviewer,
        )
    except Exception as err:
        _handle_operation_error(err)
        raise


@router.post("/api/v1/support/email-drafts", status_code=201)
async def create_email_draft(
    payload: EmailDraftCreateRequest,
    request: Request,
    current_user: User = _RequireTicketUpdate,
) -> dict[str, Any]:
    """Create an AI email draft that must be reviewed by a human."""
    try:
        return _operations(request).create_email_draft(
            ticket_id=payload.ticket_id,
            customer_id=_resolve_customer_id(current_user, payload.customer_id),
            ai_draft=payload.ai_draft,
        )
    except Exception as err:
        _handle_operation_error(err)
        raise


@router.post(
    "/api/v1/customer-inquiries/draft-reply",
    response_model=CustomerInquiryDraftResponse,
    status_code=201,
)
async def draft_customer_inquiry_reply(
    payload: CustomerInquiryDraftRequest,
    request: Request,
    current_user: User = _RequireAgentExecute,
) -> CustomerInquiryDraftResponse:
    """Generate an AI draft reply and store it for human review."""
    if not payload.message.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Message cannot be empty or whitespace only",
        )

    customer_id = _resolve_customer_id(current_user, payload.customer_id)
    agent = getattr(request.app.state, "agent", None)
    if agent is None:
        agent = HelpdeskAgent()

    ticket_id = payload.ticket_id
    if not ticket_id:
        title = payload.title or (
            payload.message[:40] + ("..." if len(payload.message) > 40 else "")
        )
        try:
            new_ticket = _operations(request).create_ticket(
                CustomerIdentity(customer_id=customer_id),
                title=title,
                description=payload.message,
            )
            ticket_id = new_ticket["id"]
        except Exception as err:
            _handle_operation_error(err)
            raise

    job_context_str: str | None = None
    lowered_msg = payload.message.lower()
    cancel_keywords = ("cancel", "cancellation", "abort", "drop service")
    if any(k in lowered_msg for k in cancel_keywords):
        target_job_match = re.search(
            r"\b(job-[a-f0-9-]+|job-\d+|\bjob\s+#?(\d+))\b",
            payload.message,
            re.IGNORECASE,
        )
        target_job_id = target_job_match.group(1).strip() if target_job_match else None
        if not target_job_id:
            job_context_str = (
                "No cancellation action has been taken yet. The customer asked to "
                "cancel a job but did not provide a job ID. Ask which job ID "
                "they want to cancel and show their active job IDs if available."
            )

    result: dict[str, Any] = {
        "route": "handoff",
        "tool_name": None,
        "tool_result": {},
    }
    context_parts: list[str] = [
        f"Customer ID: {customer_id}",
        f"Ticket ID: {ticket_id}",
        f"Message: {payload.message}",
    ]
    if job_context_str:
        context_parts.append(job_context_str)
    prompt = "\n".join(context_parts)

    try:
        thread_key = payload.email_thread_id or (
            f"thread-{ticket_id}" if ticket_id else None
        )
        result = await asyncio.to_thread(
            agent.invoke,
            prompt,
            customer_id=customer_id,
            email_thread_id=thread_key,
        )
        response_text = result.get("final_response") or result.get("response") or ""
        if not response_text.strip():
            raise BusinessRuleError("agent did not produce a draft response")
    except Exception as err:
        if isinstance(err, AuthorizationError | LookupError | BusinessRuleError):
            _handle_operation_error(err)
            raise
        response_text = (
            "Thanks for your message. I need a human support teammate to review "
            "this request before we reply with details."
        )
        result["handoff_reason"] = f"Agent draft generation failed: {err}"

    try:
        draft = _operations(request).create_email_draft(
            ticket_id=ticket_id,
            customer_id=customer_id,
            ai_draft=response_text,
        )
    except Exception as err:
        _handle_operation_error(err)
        raise

    return CustomerInquiryDraftResponse(
        draft=draft,
        agent_response=response_text,
        route=result.get("route") or None,
        tool_name=result.get("tool_name") or None,
        sources=_extract_sources(result),
    )


@router.post("/api/v1/support/email-drafts/{draft_id}/approve")
async def approve_email_draft(
    draft_id: str,
    payload: EmailDraftApprovalRequest,
    request: Request,
    current_user: User = _RequireTicketUpdate,
) -> dict[str, Any]:
    """Approve an AI email draft after human review and automatically send it."""
    try:
        _operations(request).approve_email_draft(
            draft_id=draft_id,
            reviewer=payload.reviewer,
            edited_body=payload.edited_body,
        )
        return _operations(request).send_approved_email(
            draft_id=draft_id, sender=payload.reviewer
        )
    except Exception as err:
        _handle_operation_error(err)
        raise


@router.post("/api/v1/support/email-drafts/{draft_id}/reject")
async def reject_email_draft(
    draft_id: str,
    payload: EmailDraftRejectionRequest,
    request: Request,
    current_user: User = _RequireTicketUpdate,
) -> dict[str, Any]:
    """Reject an AI email draft and keep it from being sent."""
    try:
        return _operations(request).reject_email_draft(
            draft_id=draft_id, reviewer=payload.reviewer, reason=payload.reason
        )
    except Exception as err:
        _handle_operation_error(err)
        raise


@router.post("/api/v1/support/email-drafts/{draft_id}/send")
async def send_email_draft(
    draft_id: str,
    payload: EmailDraftSendRequest,
    request: Request,
    current_user: User = _RequireTicketUpdate,
) -> dict[str, Any]:
    """Send only an approved email draft."""
    try:
        return _operations(request).send_approved_email(
            draft_id=draft_id, sender=payload.sender
        )
    except Exception as err:
        _handle_operation_error(err)
        raise

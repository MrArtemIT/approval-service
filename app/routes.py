import hashlib
import json

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models
from app.auth import AuthContext, authorize, get_auth
from app.db import get_db
from app.models import (
    STATUS_APPROVED,
    STATUS_CANCELLED,
    STATUS_PENDING,
    STATUS_REJECTED,
    STATUSES,
    ApprovalRequest,
    AuditLog,
    IdempotencyKey,
    OutboxEvent,
    new_id,
    utcnow,
)
from app.schemas import (
    ApprovalRequestCreate,
    ApprovalRequestListOut,
    ApprovalRequestOut,
    ApproveBody,
    CancelBody,
    RejectBody,
)

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}/approval-requests")


def _request_hash(path: str, payload: dict | None) -> str:
    canonical = json.dumps(
        {"path": path, "payload": payload}, sort_keys=True, ensure_ascii=False
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _find_replay(
    db: Session, workspace_id: str, key: str, request_hash: str
) -> JSONResponse | None:
    row = db.execute(
        select(IdempotencyKey).where(
            IdempotencyKey.workspace_id == workspace_id, IdempotencyKey.key == key
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    if row.request_hash != request_hash:
        raise HTTPException(
            status_code=409,
            detail="Idempotency-Key was already used with a different request",
        )
    return JSONResponse(content=row.response_body, status_code=row.response_status)


def _get_request_or_404(
    db: Session, workspace_id: str, request_id: str
) -> ApprovalRequest:
    req = db.execute(
        select(ApprovalRequest).where(
            ApprovalRequest.id == request_id,
            ApprovalRequest.workspace_id == workspace_id,
        )
    ).scalar_one_or_none()
    if req is None:
        raise HTTPException(status_code=404, detail="Approval request not found")
    return req


def _serialize(req: ApprovalRequest) -> dict:
    return jsonable_encoder(ApprovalRequestOut.model_validate(req), by_alias=True)


def _event_payload(req: ApprovalRequest, actor_user_id: str) -> dict:
    # в событие кладём только идентификаторы и статус, никакого свободного текста
    return {
        "requestId": req.id,
        "workspaceId": req.workspace_id,
        "sourceType": req.source_type,
        "sourceId": req.source_id,
        "status": req.status,
        "actorUserId": actor_user_id,
        "occurredAt": utcnow().isoformat(),
    }


@router.post("", response_model=ApprovalRequestOut, status_code=201)
def create_request(
    workspace_id: str,
    body: ApprovalRequestCreate,
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=1, max_length=255),
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    authorize(auth, workspace_id, "approval:create")

    path = f"POST:{workspace_id}/approval-requests"
    request_hash = _request_hash(path, body.model_dump())
    replay = _find_replay(db, workspace_id, idempotency_key, request_hash)
    if replay is not None:
        return replay

    req = ApprovalRequest(
        id=new_id("apr"),
        workspace_id=workspace_id,
        source_type=body.source_type,
        source_id=body.source_id,
        title=body.title,
        description=body.description,
        reviewer_user_ids=body.reviewer_user_ids,
        status=STATUS_PENDING,
        created_by=auth.user_id,
    )
    db.add(req)
    db.flush()
    response_body = _serialize(req)

    db.add(
        AuditLog(
            workspace_id=workspace_id,
            request_id=req.id,
            actor_user_id=auth.user_id,
            action="created",
            details={"title": req.title, "sourceType": req.source_type},
        )
    )
    db.add(
        OutboxEvent(
            workspace_id=workspace_id,
            event_type="approval_request.created",
            payload=_event_payload(req, auth.user_id),
        )
    )
    db.add(
        IdempotencyKey(
            workspace_id=workspace_id,
            key=idempotency_key,
            request_hash=request_hash,
            response_status=201,
            response_body=response_body,
        )
    )
    try:
        db.commit()
    except IntegrityError:
        # параллельный запрос с тем же ключом успел первым - отдаём его результат
        db.rollback()
        replay = _find_replay(db, workspace_id, idempotency_key, request_hash)
        if replay is not None:
            return replay
        raise
    return JSONResponse(content=response_body, status_code=201)


@router.get("", response_model=ApprovalRequestListOut)
def list_requests(
    workspace_id: str,
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    authorize(auth, workspace_id, "approval:read")
    if status is not None and status not in STATUSES:
        raise HTTPException(status_code=422, detail=f"Unknown status: {status}")

    conditions = [ApprovalRequest.workspace_id == workspace_id]
    if status is not None:
        conditions.append(ApprovalRequest.status == status)

    total = db.execute(
        select(func.count()).select_from(ApprovalRequest).where(*conditions)
    ).scalar_one()
    items = (
        db.execute(
            select(ApprovalRequest)
            .where(*conditions)
            .order_by(ApprovalRequest.created_at.desc(), ApprovalRequest.id)
            .limit(limit)
            .offset(offset)
        )
        .scalars()
        .all()
    )
    return ApprovalRequestListOut(
        items=[ApprovalRequestOut.model_validate(r) for r in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{request_id}", response_model=ApprovalRequestOut)
def get_request(
    workspace_id: str,
    request_id: str,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    authorize(auth, workspace_id, "approval:read")
    return ApprovalRequestOut.model_validate(
        _get_request_or_404(db, workspace_id, request_id)
    )


def _decide(
    db: Session,
    auth: AuthContext,
    workspace_id: str,
    request_id: str,
    new_status: str,
    action: str,
    idempotency_key: str | None,
    *,
    comment: str | None = None,
    reason: str | None = None,
) -> JSONResponse:
    path = f"POST:{workspace_id}/approval-requests/{request_id}/{new_status}"
    request_hash = _request_hash(path, {"comment": comment, "reason": reason})
    if idempotency_key is not None:
        replay = _find_replay(db, workspace_id, idempotency_key, request_hash)
        if replay is not None:
            return replay

    req = _get_request_or_404(db, workspace_id, request_id)
    if req.status != STATUS_PENDING:
        raise HTTPException(
            status_code=409, detail=f"Request is already {req.status}"
        )

    # update с условием по статусу, чтобы два конкурирующих решения не прошли оба
    result = db.execute(
        update(ApprovalRequest)
        .where(
            ApprovalRequest.id == request_id,
            ApprovalRequest.status == STATUS_PENDING,
        )
        .values(
            status=new_status,
            decided_by=auth.user_id,
            decision_comment=comment,
            decision_reason=reason,
            updated_at=utcnow(),
        )
    )
    if result.rowcount == 0:
        db.rollback()
        raise HTTPException(status_code=409, detail="Request is already decided")

    db.refresh(req)
    response_body = _serialize(req)

    details: dict = {}
    if comment is not None:
        details["comment"] = comment
    if reason is not None:
        details["reason"] = reason
    db.add(
        AuditLog(
            workspace_id=workspace_id,
            request_id=req.id,
            actor_user_id=auth.user_id,
            action=action,
            details=details,
        )
    )
    db.add(
        OutboxEvent(
            workspace_id=workspace_id,
            event_type=f"approval_request.{new_status}",
            payload=_event_payload(req, auth.user_id),
        )
    )
    if idempotency_key is not None:
        db.add(
            IdempotencyKey(
                workspace_id=workspace_id,
                key=idempotency_key,
                request_hash=request_hash,
                response_status=200,
                response_body=response_body,
            )
        )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if idempotency_key is not None:
            replay = _find_replay(db, workspace_id, idempotency_key, request_hash)
            if replay is not None:
                return replay
        raise
    return JSONResponse(content=response_body, status_code=200)


@router.post("/{request_id}/approve", response_model=ApprovalRequestOut)
def approve_request(
    workspace_id: str,
    request_id: str,
    body: ApproveBody | None = None,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    authorize(auth, workspace_id, "approval:decide")
    return _decide(
        db, auth, workspace_id, request_id, STATUS_APPROVED, "approved",
        idempotency_key, comment=body.comment if body else None,
    )


@router.post("/{request_id}/reject", response_model=ApprovalRequestOut)
def reject_request(
    workspace_id: str,
    request_id: str,
    body: RejectBody,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    authorize(auth, workspace_id, "approval:decide")
    return _decide(
        db, auth, workspace_id, request_id, STATUS_REJECTED, "rejected",
        idempotency_key, reason=body.reason,
    )


@router.post("/{request_id}/cancel", response_model=ApprovalRequestOut)
def cancel_request(
    workspace_id: str,
    request_id: str,
    body: CancelBody,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    authorize(auth, workspace_id, "approval:cancel")
    return _decide(
        db, auth, workspace_id, request_id, STATUS_CANCELLED, "cancelled",
        idempotency_key, reason=body.reason,
    )

import uuid

from tests.conftest import auth_headers, create_payload


def _create(client, ws="ws_1", key=None, **overrides):
    key = key or f"key-{uuid.uuid4().hex}"
    resp = client.post(
        f"/api/v1/workspaces/{ws}/approval-requests",
        json=create_payload(**overrides),
        headers=auth_headers(workspace=ws, idempotency_key=key),
    )
    return resp, key


def test_health_and_ready(client):
    assert client.get("/health").status_code == 200
    assert client.get("/ready").status_code == 200


def test_create_request(client):
    resp, _ = _create(client)
    assert resp.status_code == 201
    body = resp.json()
    assert body["id"].startswith("apr_")
    assert body["status"] == "pending"
    assert body["workspaceId"] == "ws_1"
    assert body["reviewerUserIds"] == ["usr_1", "usr_2"]
    assert body["createdBy"] == "usr_boss"


def test_create_is_idempotent(client):
    resp1, key = _create(client, ws="ws_idem")
    resp2 = client.post(
        "/api/v1/workspaces/ws_idem/approval-requests",
        json=create_payload(),
        headers=auth_headers(workspace="ws_idem", idempotency_key=key),
    )
    assert resp2.status_code == 201
    assert resp2.json()["id"] == resp1.json()["id"]

    listing = client.get(
        "/api/v1/workspaces/ws_idem/approval-requests",
        headers=auth_headers(workspace="ws_idem"),
    )
    assert listing.json()["total"] == 1


def test_same_key_different_payload_conflicts(client):
    _, key = _create(client, ws="ws_idem2")
    resp = client.post(
        "/api/v1/workspaces/ws_idem2/approval-requests",
        json=create_payload(title="Another title"),
        headers=auth_headers(workspace="ws_idem2", idempotency_key=key),
    )
    assert resp.status_code == 409


def test_create_requires_idempotency_key(client):
    resp = client.post(
        "/api/v1/workspaces/ws_1/approval-requests",
        json=create_payload(),
        headers=auth_headers(),
    )
    assert resp.status_code == 422


def test_create_validates_source_type(client):
    resp, _ = _create(client, sourceType="unknown")
    assert resp.status_code == 422


def test_workspace_isolation(client):
    resp, _ = _create(client, ws="ws_a")
    request_id = resp.json()["id"]

    # заявка ws_a не видна из ws_b ни списком, ни напрямую
    listing = client.get(
        "/api/v1/workspaces/ws_b/approval-requests",
        headers=auth_headers(workspace="ws_b"),
    )
    assert request_id not in [item["id"] for item in listing.json()["items"]]

    direct = client.get(
        f"/api/v1/workspaces/ws_b/approval-requests/{request_id}",
        headers=auth_headers(workspace="ws_b"),
    )
    assert direct.status_code == 404

    # и токен ws_b не пускает в пути ws_a
    cross = client.get(
        f"/api/v1/workspaces/ws_a/approval-requests/{request_id}",
        headers=auth_headers(workspace="ws_b"),
    )
    assert cross.status_code == 403


def test_auth_required(client):
    resp = client.get("/api/v1/workspaces/ws_1/approval-requests")
    assert resp.status_code == 401


def test_action_required(client):
    resp = client.get(
        "/api/v1/workspaces/ws_1/approval-requests",
        headers=auth_headers(actions="approval:create"),
    )
    assert resp.status_code == 403

    resp, _ = _create(client, ws="ws_perm")
    request_id = resp.json()["id"]
    resp = client.post(
        f"/api/v1/workspaces/ws_perm/approval-requests/{request_id}/approve",
        json={"comment": "ok"},
        headers=auth_headers(workspace="ws_perm", actions="approval:read"),
    )
    assert resp.status_code == 403


def test_approve_flow(client):
    resp, _ = _create(client, ws="ws_flow")
    request_id = resp.json()["id"]

    approved = client.post(
        f"/api/v1/workspaces/ws_flow/approval-requests/{request_id}/approve",
        json={"comment": "Approved"},
        headers=auth_headers(workspace="ws_flow", user="usr_reviewer"),
    )
    assert approved.status_code == 200
    body = approved.json()
    assert body["status"] == "approved"
    assert body["decidedBy"] == "usr_reviewer"
    assert body["decisionComment"] == "Approved"


def test_reject_requires_reason(client):
    resp, _ = _create(client, ws="ws_flow")
    request_id = resp.json()["id"]
    rejected = client.post(
        f"/api/v1/workspaces/ws_flow/approval-requests/{request_id}/reject",
        json={},
        headers=auth_headers(workspace="ws_flow"),
    )
    assert rejected.status_code == 422


def test_final_state_is_immutable(client):
    resp, _ = _create(client, ws="ws_final")
    request_id = resp.json()["id"]
    base = f"/api/v1/workspaces/ws_final/approval-requests/{request_id}"
    headers = auth_headers(workspace="ws_final")

    assert client.post(
        f"{base}/reject", json={"reason": "Brand tone is wrong"}, headers=headers
    ).status_code == 200

    # из финального состояния нельзя уйти в другое финальное
    assert client.post(
        f"{base}/approve", json={"comment": "oops"}, headers=headers
    ).status_code == 409
    assert client.post(
        f"{base}/cancel", json={"reason": "too late"}, headers=headers
    ).status_code == 409
    # повторный reject без идемпотентного ключа - тоже конфликт
    assert client.post(
        f"{base}/reject", json={"reason": "Brand tone is wrong"}, headers=headers
    ).status_code == 409


def test_decision_replay_with_idempotency_key(client):
    resp, _ = _create(client, ws="ws_replay")
    request_id = resp.json()["id"]
    url = f"/api/v1/workspaces/ws_replay/approval-requests/{request_id}/approve"
    headers = auth_headers(workspace="ws_replay", idempotency_key=f"k-{uuid.uuid4().hex}")

    first = client.post(url, json={"comment": "ok"}, headers=headers)
    assert first.status_code == 200
    replay = client.post(url, json={"comment": "ok"}, headers=headers)
    assert replay.status_code == 200
    assert replay.json() == first.json()


def test_cancel_flow(client):
    resp, _ = _create(client, ws="ws_cancel")
    request_id = resp.json()["id"]
    cancelled = client.post(
        f"/api/v1/workspaces/ws_cancel/approval-requests/{request_id}/cancel",
        json={"reason": "Draft was removed"},
        headers=auth_headers(workspace="ws_cancel"),
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["decisionReason"] == "Draft was removed"


def test_list_filter_and_pagination(client):
    ws = "ws_list"
    for _ in range(3):
        _create(client, ws=ws)
    resp, _ = _create(client, ws=ws)
    client.post(
        f"/api/v1/workspaces/{ws}/approval-requests/{resp.json()['id']}/approve",
        json={},
        headers=auth_headers(workspace=ws),
    )

    pending = client.get(
        f"/api/v1/workspaces/{ws}/approval-requests?status=pending",
        headers=auth_headers(workspace=ws),
    ).json()
    assert pending["total"] == 3
    assert all(i["status"] == "pending" for i in pending["items"])

    page = client.get(
        f"/api/v1/workspaces/{ws}/approval-requests?limit=2&offset=0",
        headers=auth_headers(workspace=ws),
    ).json()
    assert page["total"] == 4
    assert len(page["items"]) == 2


def test_audit_and_outbox_records(client):
    resp, _ = _create(client, ws="ws_audit")
    request_id = resp.json()["id"]
    client.post(
        f"/api/v1/workspaces/ws_audit/approval-requests/{request_id}/approve",
        json={"comment": "fine"},
        headers=auth_headers(workspace="ws_audit", user="usr_rev"),
    )

    from sqlalchemy import select

    from app.db import SessionLocal
    from app.models import AuditLog, OutboxEvent

    with SessionLocal() as db:
        audit = db.execute(
            select(AuditLog).where(AuditLog.request_id == request_id)
        ).scalars().all()
        actions = {(a.action, a.actor_user_id) for a in audit}
        assert ("created", "usr_boss") in actions
        assert ("approved", "usr_rev") in actions

        events = db.execute(
            select(OutboxEvent).where(OutboxEvent.workspace_id == "ws_audit")
        ).scalars().all()
        types = {e.event_type for e in events}
        assert {"approval_request.created", "approval_request.approved"} <= types
        # в событиях нет свободного текста, только идентификаторы и статус
        for e in events:
            assert set(e.payload) <= {
                "requestId", "workspaceId", "sourceType", "sourceId",
                "status", "actorUserId", "occurredAt",
            }

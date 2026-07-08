import os
import sys
import tempfile
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

_tmpdir = tempfile.mkdtemp(prefix="approval-test-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmpdir}/test.db"

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402


@pytest.fixture(scope="session")
def client():
    # схему накатываем миграциями - заодно проверяем, что они вообще рабочие
    cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    command.upgrade(cfg, "head")

    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c


def auth_headers(
    workspace="ws_1",
    user="usr_boss",
    actions="approval:read,approval:create,approval:decide,approval:cancel",
    idempotency_key=None,
):
    headers = {
        "X-User-Id": user,
        "X-Workspace-Id": workspace,
        "X-Actions": actions,
    }
    if idempotency_key is not None:
        headers["Idempotency-Key"] = idempotency_key
    return headers


def create_payload(**overrides):
    payload = {
        "sourceType": "publication",
        "sourceId": "pub_123",
        "title": "Instagram reel draft",
        "description": "Needs final approval",
        "reviewerUserIds": ["usr_1", "usr_2"],
    }
    payload.update(overrides)
    return payload

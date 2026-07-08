"""Auth-заглушка: контекст берём из заголовков X-User-Id, X-Workspace-Id, X-Actions.

X-Actions - список действий через запятую (approval:read, approval:create,
approval:decide, approval:cancel).
"""

from dataclasses import dataclass

from fastapi import Header, HTTPException


@dataclass(frozen=True)
class AuthContext:
    user_id: str
    workspace_id: str
    actions: frozenset[str]


def get_auth(
    x_user_id: str | None = Header(default=None, alias="X-User-Id"),
    x_workspace_id: str | None = Header(default=None, alias="X-Workspace-Id"),
    x_actions: str | None = Header(default=None, alias="X-Actions"),
) -> AuthContext:
    if not (x_user_id and x_workspace_id and x_actions):
        raise HTTPException(
            status_code=401,
            detail="Missing auth headers: X-User-Id, X-Workspace-Id, X-Actions",
        )
    actions = frozenset(a.strip() for a in x_actions.split(",") if a.strip())
    return AuthContext(user_id=x_user_id, workspace_id=x_workspace_id, actions=actions)


def authorize(auth: AuthContext, workspace_id: str, action: str) -> None:
    if auth.workspace_id != workspace_id:
        raise HTTPException(status_code=403, detail="Workspace access denied")
    if action not in auth.actions:
        raise HTTPException(status_code=403, detail=f"Missing required action: {action}")

"""
Middleware & Dependency Autentikasi Bearer Token untuk FastAPI Hub.
"""

from __future__ import annotations

from typing import Any, Callable

from fastapi import Depends, Header, HTTPException, Query, Request, status

from .db import HubDatabase


def get_db(request: Request) -> HubDatabase:
    return request.app.state.db  # type: ignore[no-any-return]


def extract_bearer_token(
    authorization: str | None = Header(default=None),
    token_query: str | None = Query(default=None, alias="token"),
) -> str:
    if authorization and authorization.startswith("Bearer "):
        return authorization[len("Bearer ") :].strip()
    if token_query:
        return token_query.strip()
    return ""


def require_authenticated_device(
    raw_token: str = Depends(extract_bearer_token),
    db: HubDatabase = Depends(get_db),
) -> dict[str, Any]:
    device = db.authenticate_token(raw_token)
    if not device:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing Bearer token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return device


def require_roles(*allowed_roles: str) -> Callable[..., dict[str, Any]]:
    allowed_set = frozenset(allowed_roles)

    def _checker(device: dict[str, Any] = Depends(require_authenticated_device)) -> dict[str, Any]:
        if device.get("role") not in allowed_set:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{device.get('role')}' is not authorized for this endpoint.",
            )
        return device

    return _checker

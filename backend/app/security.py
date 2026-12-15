"""API key authentication.

On first start, if no ``AMY_API_KEY`` is configured, a key is generated, stored in
``<data_dir>/secrets/api_key`` and printed once to the logs. Every request to ``/api``
must send it as ``Authorization: Bearer <key>``.
"""

import hmac
import logging
import os
import secrets
from pathlib import Path

from amy_common.identity import use
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import Settings

log = logging.getLogger(__name__)

_bearer = HTTPBearer(auto_error=False)


def load_or_create_api_key(settings: Settings) -> str:
    if settings.api_key:
        return settings.api_key

    key_file = settings.data_dir / "secrets" / "api_key"
    if key_file.exists():
        return key_file.read_text(encoding="utf-8").strip()

    key = "amy-" + secrets.token_urlsafe(32)
    _write_private(key_file, key)
    log.warning(
        "\n\n  No AMY_API_KEY set. Generated a Docs API key and saved it to %s\n"
        "  Your API key (shown once): %s\n",
        key_file,
        key,
    )
    return key


def _write_private(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(content)


async def require_api_key(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> None:
    expected: str = request.app.state.api_key
    token = credentials.credentials if credentials else ""
    if token and hmac.compare_digest(token.encode(), expected.encode()):
        request.state.scopes = None  # the main key: no limit
        return
    people = getattr(request.app.state, "people", None)
    person = people.actor(token) if people is not None else None
    if person is not None:  # signed in through the hub: what they own or was shared with them
        request.state.scopes = None
        request.state.actor = person
        use(person)  # for code without the request (the files API)
        return
    accounts = getattr(request.app.state, "hub_accounts", None)
    if accounts is None or not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid API key",
            headers={"WWW-Authenticate": "Bearer"},
        )
    accounts.authorize(request, token)  # a hub service account: only what its scopes allow

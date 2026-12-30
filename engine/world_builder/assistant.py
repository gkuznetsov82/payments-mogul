"""In-app design assistant with a session-only user key (spec 97 §Design
assistant, ADR-0012 decisions 11 and 12).

CONTRACT:

    router: fastapi.APIRouter with
        GET  /session/{session_id}/assistant              status, never the key
        POST /session/{session_id}/assistant/connect      {provider_kind, base_url, api_key, model}
        POST /session/{session_id}/assistant/message      {text}
        POST /session/{session_id}/assistant/disconnect   drops the key

    The connection object is stored on `EditorSession.assistant`; it exposes
    `status() -> dict` (no key) and `disconnect()`.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter()

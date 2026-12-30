"""Saved local drafts (spec 97 §Document model, ADR-0012 decisions 16 and 20).

A draft file holds the current document, valid or not, and optionally the
undo history. It lives outside the repository by default
(`~/.payments-mogul/world-builder/drafts/`); `PAYMENTS_MOGUL_WB_DRAFTS_DIR`
names another directory. A saved draft is not an export.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from engine.world_builder.editor.errors import EditorError

DRAFTS_DIR_ENV = "PAYMENTS_MOGUL_WB_DRAFTS_DIR"
_DRAFT_SUFFIX = ".draft.json"
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


def drafts_dir() -> Path:
    override = os.environ.get(DRAFTS_DIR_ENV)
    if override:
        return Path(override).expanduser()
    return Path.home() / ".payments-mogul" / "world-builder" / "drafts"


def new_draft_id() -> str:
    return "draft_" + uuid.uuid4().hex[:12]


def _path_for(draft_id: str) -> Path:
    if not _ID_RE.match(draft_id or ""):
        raise EditorError(400, "invalid_draft_id", f"'{draft_id}' is not a draft id")
    return drafts_dir() / f"{draft_id}{_DRAFT_SUFFIX}"


def write_draft(
    *,
    draft_id: Optional[str],
    label: str,
    yaml_text: str,
    valid: bool,
    error_codes: list[str],
    undo: Optional[list[dict[str, Any]]] = None,
    redo: Optional[list[dict[str, Any]]] = None,
    autosave: bool = False,
) -> dict[str, Any]:
    """Write one draft file. Returns its listing entry plus `path`."""
    draft_id = draft_id or new_draft_id()
    path = _path_for(draft_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "draft_id": draft_id,
        "label": label,
        "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "valid": bool(valid),
        "error_codes": list(error_codes),
        "autosave": bool(autosave),
        "yaml_text": yaml_text,
        "undo": undo if undo is not None else [],
        "redo": redo if redo is not None else [],
        "includes_history": undo is not None,
    }
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)
    return {**_listing(record), "path": str(path)}


def _listing(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "draft_id": record.get("draft_id"),
        "label": record.get("label"),
        "saved_at": record.get("saved_at"),
        "valid": bool(record.get("valid")),
        "error_codes": list(record.get("error_codes") or []),
        "autosave": bool(record.get("autosave")),
        "includes_history": bool(record.get("includes_history")),
    }


def read_draft(draft_id: str) -> dict[str, Any]:
    path = _path_for(draft_id)
    if not path.exists():
        raise EditorError(404, "draft_not_found", f"no saved draft '{draft_id}'")
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise EditorError(500, "draft_unreadable", f"draft '{draft_id}' cannot be read: {exc}")
    if not isinstance(record, dict) or not isinstance(record.get("yaml_text"), str):
        raise EditorError(500, "draft_unreadable", f"draft '{draft_id}' is not a draft file")
    record["path"] = str(path)
    return record


def list_drafts() -> list[dict[str, Any]]:
    """Saved drafts, newest first: id, label, saved-at, valid flag."""
    directory = drafts_dir()
    if not directory.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for path in directory.glob(f"*{_DRAFT_SUFFIX}"):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(record, dict) and record.get("draft_id"):
            out.append(_listing(record))
    out.sort(key=lambda d: (d.get("saved_at") or "", d.get("draft_id") or ""), reverse=True)
    return out

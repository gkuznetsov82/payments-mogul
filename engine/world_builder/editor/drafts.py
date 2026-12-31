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
    """Write one draft file. Returns its listing entry plus `path`.

    A draft that cannot be written (the directory cannot be created or
    written, or the record cannot be encoded) is `EditorError(500,
    "draft_write_failed")` naming the directory; no partial file is left."""
    draft_id = draft_id or new_draft_id()
    path = _path_for(draft_id)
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
    try:
        # Encoded before anything touches the disk, so a record that cannot be
        # written as UTF-8 JSON leaves no file behind.
        data = json.dumps(record, ensure_ascii=False, indent=1).encode("utf-8")
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_bytes(data)
        tmp.replace(path)
    except (OSError, ValueError, TypeError) as exc:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise EditorError(
            500, "draft_write_failed",
            f"the draft could not be written to the drafts directory '{path.parent}': "
            f"{type(exc).__name__}: {exc}. The draft stays open and unsaved; "
            f"{DRAFTS_DIR_ENV} names another directory.",
            directory=str(path.parent)) from exc
    return {**_listing(record, draft_id), "path": str(path)}


def _listing(record: dict[str, Any], draft_id: str) -> dict[str, Any]:
    """The listing entry of a draft record. `draft_id` is the file's own id
    (its name), the one `read_draft` opens; a field of another type than the
    one `write_draft` writes reads as absent."""
    label = record.get("label")
    saved_at = record.get("saved_at")
    codes = record.get("error_codes")
    return {
        "draft_id": draft_id,
        "label": label if isinstance(label, str) and label else draft_id,
        "saved_at": saved_at if isinstance(saved_at, str) else None,
        "valid": bool(record.get("valid")),
        "error_codes": [c for c in codes if isinstance(c, str)] if isinstance(codes, list) else [],
        "autosave": bool(record.get("autosave")),
        "includes_history": bool(record.get("includes_history")),
    }


def _load(path: Path) -> Optional[dict[str, Any]]:
    """The record of a draft file, or None when the file is not a draft: not
    readable, not JSON, not an object, or without a `yaml_text` string."""
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(record, dict) or not isinstance(record.get("yaml_text"), str):
        return None
    return record


def _history(entries: Any) -> tuple[list[dict[str, Any]], int]:
    """The usable entries of a saved undo or redo stack, and how many were
    dropped. An entry is `{yaml_text: str, label: str or absent, operations:
    list or absent}`; anything else cannot be restored and is left out."""
    if entries is None:
        return [], 0
    if not isinstance(entries, list):
        return [], 1
    kept: list[dict[str, Any]] = []
    for entry in entries:
        if (not isinstance(entry, dict) or not isinstance(entry.get("yaml_text"), str)
                or not isinstance(entry.get("label"), (str, type(None)))):
            continue
        operations = entry.get("operations")
        kept.append({
            "yaml_text": entry["yaml_text"],
            "label": entry.get("label"),
            "operations": operations if isinstance(operations, list) else [],
        })
    return kept, len(entries) - len(kept)


def read_draft(draft_id: str) -> dict[str, Any]:
    """The record of one saved draft, with the fields a session reads in the
    types `write_draft` writes. `dropped_history` counts the undo and redo
    entries that were malformed and left out."""
    path = _path_for(draft_id)
    if not path.exists():
        raise EditorError(404, "draft_not_found", f"no saved draft '{draft_id}'")
    record = _load(path)
    if record is None:
        raise EditorError(
            422, "draft_unreadable",
            f"draft '{draft_id}' is not a draft file: '{path}' cannot be read as a saved draft")
    undo, dropped_undo = _history(record.get("undo"))
    redo, dropped_redo = _history(record.get("redo"))
    label = record.get("label")
    record.update(
        draft_id=draft_id,
        label=label if isinstance(label, str) and label else None,
        undo=undo, redo=redo,
        dropped_history={"undo": dropped_undo, "redo": dropped_redo},
        path=str(path),
    )
    return record


def list_drafts() -> list[dict[str, Any]]:
    """Saved drafts, newest first: id, label, saved-at, valid flag. A file
    that is not a draft is left out; it never hides the others."""
    directory = drafts_dir()
    out: list[dict[str, Any]] = []
    try:
        paths = sorted(directory.glob(f"*{_DRAFT_SUFFIX}")) if directory.is_dir() else []
    except OSError:
        paths = []
    for path in paths:
        draft_id = path.name[: -len(_DRAFT_SUFFIX)]
        if not _ID_RE.match(draft_id):
            continue
        record = _load(path)
        if record is not None:
            out.append(_listing(record, draft_id))
    out.sort(key=lambda d: (d["saved_at"] or "", d["draft_id"]), reverse=True)
    return out

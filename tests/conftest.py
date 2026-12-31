"""Shared test setup.

World Builder drafts (spec 97 §Document model) default to a directory under
the user's home. No test may write there: the whole test session points the
drafts directory at a temporary one. A test that needs its own directory
overrides the variable with `monkeypatch.setenv`.
"""

from __future__ import annotations

import os

import pytest

from engine.world_builder.editor.drafts import DRAFTS_DIR_ENV


@pytest.fixture(scope="session", autouse=True)
def _world_builder_drafts_in_tmp(tmp_path_factory: pytest.TempPathFactory):
    previous = os.environ.get(DRAFTS_DIR_ENV)
    os.environ[DRAFTS_DIR_ENV] = str(tmp_path_factory.mktemp("wb_drafts"))
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop(DRAFTS_DIR_ENV, None)
        else:
            os.environ[DRAFTS_DIR_ENV] = previous

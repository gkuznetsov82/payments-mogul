"""Web client serving by the simulation server (handoff 93 criteria 1, 2 and
the pytest part of 19; ADR-0009 decisions 5, 9, 16; spec 51 §Web client
serving; spec 70 §Web client).

The build directory is replaced by a temporary one, so the tests do not depend
on `frontend/dist` (git-ignored) being present or absent.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import engine.api.server as server

REPO_ROOT = Path(__file__).parent.parent

INDEX_HTML = (
    "<!doctype html><html><head><title>built-ui-marker</title>"
    '<script type="module" src="/ui/assets/app.js"></script></head>'
    '<body><div id="root"></div></body></html>'
)
APP_JS = "console.log('built-asset-marker')\n"
APP_CSS = "body{margin:0}\n"
OUTSIDE_MARKER = "outside-the-build-directory"


# ---------------------------------------------------------------- fixtures

@pytest.fixture(scope="module")
def client():
    """One app lifespan for the module: the engine of the default world,
    paused. The module globals other test modules set by hand are put back."""
    saved_engine = server._engine
    saved_warnings = list(server._config_warnings)
    with TestClient(server.app) as c:
        yield c
    server._engine = saved_engine
    server._config_warnings[:] = saved_warnings


@pytest.fixture
def built(tmp_path, monkeypatch) -> Path:
    """A build at `<tmp>/frontend/dist`, laid out like the repository so that
    `../../requirements.txt` from the build names a real file outside it."""
    dist = tmp_path / "frontend" / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(INDEX_HTML, encoding="utf-8")
    (dist / "assets" / "app.js").write_text(APP_JS, encoding="utf-8")
    (dist / "assets" / "app.css").write_text(APP_CSS, encoding="utf-8")
    (tmp_path / "requirements.txt").write_text(OUTSIDE_MARKER, encoding="utf-8")
    (tmp_path / "frontend" / "secret.txt").write_text(OUTSIDE_MARKER, encoding="utf-8")
    monkeypatch.setattr(server, "WEB_UI_DIR", dist)
    return dist


@pytest.fixture
def not_built(tmp_path, monkeypatch) -> Path:
    dist = tmp_path / "frontend" / "dist"
    monkeypatch.setattr(server, "WEB_UI_DIR", dist)
    return dist


@pytest.fixture(params=["built", "not_built"])
def either(request) -> str:
    request.getfixturevalue(request.param)
    return request.param


# ---------------------------------------------------------------- criterion 1: build present

def test_build_directory_is_the_vite_output():
    """`frontend/vite.config.ts` builds to `frontend/dist`, with asset URLs
    under the `/ui/` prefix the server serves them at."""
    assert server.WEB_UI_DIR == REPO_ROOT / "frontend" / "dist"
    vite_config = (REPO_ROOT / "frontend" / "vite.config.ts").read_text(encoding="utf-8")
    assert re.search(r"""\bbase:\s*['"]/ui/['"]""", vite_config)
    out_dir = re.search(r"""\boutDir:\s*['"]([^'"]*)['"]""", vite_config)
    assert out_dir is None or out_dir.group(1) == "dist"


def test_the_real_build_loads_its_assets_from_ui(client):
    """Criterion 1 on the build `npm run build` produced: every `/ui/` URL
    the entry page names is served. Skipped while the build is absent."""
    index_path = server.WEB_UI_DIR / "index.html"
    if not index_path.is_file():
        pytest.skip("frontend/dist is not built")
    r = client.get("/")
    assert r.status_code == 200
    assert r.text == index_path.read_text(encoding="utf-8")
    urls = re.findall(r"""(?:src|href)=["'](/ui/[^"']+)["']""", r.text)
    assert any(url.endswith(".js") for url in urls)
    for url in urls:
        asset = client.get(url)
        assert asset.status_code == 200, url
        assert asset.content, url
        if url.endswith(".js"):
            assert "javascript" in asset.headers["content-type"], url


@pytest.mark.parametrize("url", ["/", "/ui", "/ui/"])
def test_index_is_served_when_built(client, built, url):
    r = client.get(url)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert r.text == INDEX_HTML
    # A rebuild changes the hashed asset names the page refers to.
    assert r.headers["cache-control"] == "no-cache"


def test_assets_are_served_under_ui(client, built):
    r = client.get("/ui/assets/app.js")
    assert r.status_code == 200
    assert "javascript" in r.headers["content-type"]
    assert r.text == APP_JS

    r = client.get("/ui/assets/app.css")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/css")
    assert r.text == APP_CSS

    r = client.get("/ui/index.html")
    assert r.status_code == 200
    assert r.text == INDEX_HTML
    # The same page as `GET /`, so it is revalidated the same way.
    assert r.headers["cache-control"] == "no-cache"


@pytest.mark.parametrize("url", ["/ui/missing.js", "/ui/assets/missing.js", "/ui/assets", "/ui/assets/"])
def test_missing_asset_is_404(client, built, url):
    assert client.get(url).status_code == 404


@pytest.mark.parametrize("url", [
    "/ui/..%2F..%2Frequirements.txt",
    "/ui/%2e%2e/%2e%2e/requirements.txt",
    "/ui/%2e%2e/requirements.txt",
    "/ui/..%2Fsecret.txt",
    "/ui/assets/..%2F..%2F..%2Fsecret.txt",
    "/ui/..%5C..%5Crequirements.txt",
    "/ui/%00",
])
def test_path_traversal_returns_no_file(client, built, url):
    r = client.get(url)
    assert r.status_code == 404
    assert OUTSIDE_MARKER not in r.text


async def test_asset_handler_refuses_paths_outside_the_build(built):
    """The same check without an HTTP client, which may normalize a URL
    before the server sees it."""
    outside = built.parent / "secret.txt"
    assert outside.is_file()
    for path in ("../secret.txt", "../../requirements.txt", "assets/../../secret.txt",
                 str(outside), "", "."):
        with pytest.raises(HTTPException) as exc:
            await server.web_ui_asset(path)
        assert exc.value.status_code == 404, path

    inside = await server.web_ui_asset("assets/../assets/app.js")
    assert Path(inside.path) == (built / "assets" / "app.js").resolve()


async def test_asset_handler_refuses_a_link_that_leaves_the_build(built):
    link = built / "assets" / "linked.txt"
    try:
        os.symlink(built.parent / "secret.txt", link)
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links are not available here")
    with pytest.raises(HTTPException) as exc:
        await server.web_ui_asset("assets/linked.txt")
    assert exc.value.status_code == 404


# ---------------------------------------------------------------- criterion 2: build absent

@pytest.mark.parametrize("url", ["/", "/ui", "/ui/"])
def test_missing_build_page_names_the_build_command(client, not_built, url):
    assert not not_built.exists()
    r = client.get(url)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert r.headers["cache-control"] == "no-cache"
    assert "npm install" in r.text
    assert "npm run build" in r.text
    assert "frontend" in r.text
    assert "API" in r.text
    # Self-contained: nothing to run and nothing to fetch.
    lowered = r.text.lower()
    for forbidden in ("<script", "<link", "<img", "http://", "https://", "/ui/"):
        assert forbidden not in lowered


def test_missing_build_serves_no_asset(client, not_built):
    assert client.get("/ui/app.js").status_code == 404
    assert client.get("/ui/index.html").status_code == 404


def test_build_made_while_the_server_runs_is_served(client, not_built):
    """The directory is read per request: no restart after `npm run build`."""
    assert "npm run build" in client.get("/").text
    not_built.mkdir(parents=True)
    (not_built / "index.html").write_text(INDEX_HTML, encoding="utf-8")
    assert client.get("/").text == INDEX_HTML


# ---------------------------------------------------------------- API unchanged, both cases

def test_api_routes_keep_their_shapes(client, either):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    assert set(r.json()) == {"status", "tick_id", "engine_state", "run_mode"}

    r = client.get("/snapshot")
    assert r.status_code == 200
    snap = r.json()
    for key in ("tick_id", "run_mode", "config"):
        assert key in snap

    r = client.get("/history/events")
    assert r.status_code == 200
    assert set(r.json()) == {"world_generation", "retained_from_tick", "retained_to_tick",
                             "events", "next_after_seq"}
    assert isinstance(r.json()["events"], list)

    r = client.get("/config/warnings")
    assert r.status_code == 200
    assert isinstance(r.json()["warnings"], list)

    r = client.post("/control/pause")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and body["accepted"] is True
    for key in ("effect", "run_mode", "command_scope"):
        assert key in body


def test_unknown_api_path_is_still_404_json(client, either):
    """The UI routes catch `/` and `/ui/...` only, not every unknown path."""
    r = client.get("/no_such_route")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/json")


def test_no_cors_headers(client, either):
    """Same origin is the contract (ADR-0009 decision 16)."""
    origin = {"Origin": "http://other.example"}
    responses = [client.get(url, headers=origin)
                 for url in ("/", "/ui/", "/ui/assets/app.js", "/snapshot", "/health")]
    responses.append(client.options("/snapshot", headers={
        **origin, "Access-Control-Request-Method": "GET"}))
    for r in responses:
        assert not [h for h in r.headers if h.lower().startswith("access-control-")], r.url


def test_ui_routes_are_not_in_the_openapi_schema(client):
    paths = server.app.openapi()["paths"]
    assert not [p for p in paths if p == "/" or p == "/ui" or p.startswith("/ui/")]
    for api_path in ("/health", "/snapshot", "/history/events", "/command", "/events"):
        assert api_path in paths

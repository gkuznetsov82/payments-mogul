"""Web client serving by the simulation server (handoff 93 criteria 1, 2 and
the pytest part of 19; ADR-0009 decisions 5, 9, 16; spec 51 §Web client
serving; spec 70 §Web client).

The build directory is replaced by a temporary one, so the tests do not depend
on `frontend/dist` (git-ignored) being present or absent.
"""

from __future__ import annotations

import os
import re
from pathlib import Path, PurePosixPath, PureWindowsPath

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
    assert inside.status_code == 200
    assert inside.body == APP_JS.encode("utf-8")
    assert "javascript" in inside.media_type


async def test_asset_handler_refuses_a_link_that_leaves_the_build(built):
    link = built / "assets" / "linked.txt"
    try:
        os.symlink(built.parent / "secret.txt", link)
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links are not available here")
    with pytest.raises(HTTPException) as exc:
        await server.web_ui_asset("assets/linked.txt")
    assert exc.value.status_code == 404


# ---------------------------------------------------------------- lexical refusal before the filesystem

# A UNC path, a drive path and a rooted path replace the build root when
# joined to it on Windows, and resolving one opens it (a UNC path is a network
# connection). They are refused on the text alone, on every platform.
REFUSED_PATHS = [
    "//host/share/x",
    "\\\\host\\share\\x",
    "\\\\?\\UNC\\host\\share\\x",
    "/x",
    "C:/x",
    "c:x",
    "a\x00b",
    "",
]
ACCEPTED_PATHS = ["assets/app.js", "assets/../assets/app.js", "index.html"]


@pytest.mark.parametrize("path", REFUSED_PATHS)
def test_lexical_rule_refuses(path):
    assert server._is_plain_relative(path) is False


@pytest.mark.parametrize("path", ACCEPTED_PATHS)
def test_lexical_rule_accepts(path):
    # `..` is left to the containment check after the resolve.
    assert server._is_plain_relative(path) is True


@pytest.mark.parametrize("path", REFUSED_PATHS + ACCEPTED_PATHS + [
    "//?/UNC/host/share/x", "//./pipe/x", "\\x", "assets\\app.js", "assets/app.js:stream",
    "D:", "assets/C:/x", "..", "a/b/c.woff2",
])
def test_lexical_rule_leaves_no_windows_anchor(path):
    """Platform-independent: a path with a drive or a root by Windows or
    POSIX path rules is refused, so joining an accepted path to the build
    root keeps the root."""
    accepted = server._is_plain_relative(path)
    if PureWindowsPath(path).anchor or PurePosixPath(path).anchor:
        assert not accepted
    if accepted:
        for root in (PureWindowsPath("C:/repo/frontend/dist"), PurePosixPath("/repo/frontend/dist")):
            assert (root / path).parts[:len(root.parts)] == root.parts


@pytest.fixture
def filesystem_calls(monkeypatch) -> list:
    """Records every `Path.resolve` and every build-file read."""
    calls: list = []
    real_resolve = Path.resolve
    real_read = server._read_web_ui_file

    def resolve(self, *args, **kwargs):
        calls.append(("resolve", str(self)))
        return real_resolve(self, *args, **kwargs)

    def read(path):
        calls.append(("read", str(path)))
        return real_read(path)

    monkeypatch.setattr(Path, "resolve", resolve)
    monkeypatch.setattr(server, "_read_web_ui_file", read)
    return calls


@pytest.mark.parametrize("url, asset_path", [
    ("/ui///host/share/x", "//host/share/x"),
    ("/ui//host/share/x", "/host/share/x"),
    ("/ui/%5C%5Chost%5Cshare%5Cx", "\\\\host\\share\\x"),
    ("/ui/%5C%5C%3F%5CUNC%5Chost%5Cshare%5Cx", "\\\\?\\UNC\\host\\share\\x"),
    ("/ui/%2Fx", "/x"),
    ("/ui/C:/x", "C:/x"),
    ("/ui/C%3A/x", "C:/x"),
    ("/ui/c:x", "c:x"),
    ("/ui/a%00b", "a\x00b"),
])
def test_refused_path_is_404_before_any_filesystem_call(
        client, built, filesystem_calls, monkeypatch, url, asset_path):
    seen: list = []
    real_asset = server._web_ui_asset

    def asset(path):
        seen.append(path)
        return real_asset(path)

    monkeypatch.setattr(server, "_web_ui_asset", asset)
    r = client.get(url)
    assert r.status_code == 404
    # The handler received the hostile form: the client did not normalize it.
    assert seen == [asset_path]
    assert filesystem_calls == []


async def test_refused_paths_reach_no_filesystem_call_in_the_handler(built, filesystem_calls):
    """Every refused form, the empty path included, without an HTTP client."""
    for path in REFUSED_PATHS:
        with pytest.raises(HTTPException) as exc:
            await server.web_ui_asset(path)
        assert exc.value.status_code == 404, path
    assert filesystem_calls == []


def test_accepted_path_is_resolved_then_read(client, built, filesystem_calls):
    """The spy of the two tests above is live: a plain path is resolved,
    checked against the root, then read."""
    root = os.path.realpath(built)
    target = os.path.join(root, "assets", "app.js")
    assert client.get("/ui/assets/app.js").status_code == 200
    assert filesystem_calls == [("resolve", str(built)), ("resolve", target), ("read", target)]


# ---------------------------------------------------------------- a build that is replaced while serving

@pytest.fixture
def vanishing(built, monkeypatch) -> list:
    """`npm run build` empties the build directory (Vite `emptyOutDir`)
    between the existence check and the read: `Path.is_file` answers for the
    file as it was, then the file is gone. Returns the removed paths."""
    removed: list = []
    real_is_file = Path.is_file
    root = built.resolve()

    def is_file(self, *args, **kwargs):
        found = real_is_file(self, *args, **kwargs)
        resolved = self.resolve()
        if found and resolved.is_relative_to(root):
            os.unlink(self)
            removed.append(resolved)
        return found

    monkeypatch.setattr(Path, "is_file", is_file)
    return removed


def test_asset_removed_after_the_check_is_404(client, built, vanishing):
    r = client.get("/ui/assets/app.js")
    assert r.status_code == 404
    assert vanishing == [(built / "assets" / "app.js").resolve()]
    assert not os.path.exists(built / "assets" / "app.js")


@pytest.mark.parametrize("url", ["/", "/ui", "/ui/"])
def test_index_removed_after_the_check_is_the_build_command_page(client, built, vanishing, url):
    r = client.get(url)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert r.headers["cache-control"] == "no-cache"
    assert "npm run build" in r.text
    assert "built-ui-marker" not in r.text
    assert vanishing == [(built / "index.html").resolve()]


def test_page_asset_removed_after_the_check_is_404(client, built, vanishing):
    """`/ui/index.html` is an asset URL: a missing file, not the build page."""
    assert client.get("/ui/index.html").status_code == 404
    assert vanishing == [(built / "index.html").resolve()]


def test_read_helper_answers_none_for_what_it_cannot_read(built):
    assert server._read_web_ui_file(built / "assets" / "app.js") == APP_JS.encode("utf-8")
    assert server._read_web_ui_file(built / "assets" / "missing.js") is None
    assert server._read_web_ui_file(built / "assets") is None
    assert server._read_web_ui_file(built / "a\x00b") is None


def test_file_removed_at_the_read_itself_is_not_an_error(client, built, monkeypatch):
    """The other side of the same race: the read fails, whatever the check said."""
    def read_bytes(self):
        raise FileNotFoundError(str(self))

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    assert client.get("/ui/assets/app.js").status_code == 404
    r = client.get("/")
    assert r.status_code == 200
    assert "npm run build" in r.text


# ---------------------------------------------------------------- media types and headers of a served file

def test_media_types_of_build_files(client, built):
    (built / "assets" / "font.woff2").write_bytes(b"wOF2\x00\x01")
    (built / "assets" / "logo.svg").write_text("<svg/>", encoding="utf-8")
    (built / "assets" / "app.js.map").write_text("{}", encoding="utf-8")
    (built / "assets" / "notes.txt").write_text("plain", encoding="utf-8")
    (built / "assets" / "blob.zzunknown").write_bytes(b"\x00\x01\x02")
    (built / "other.HTML").write_text("<p>page</p>", encoding="utf-8")

    r = client.get("/ui/assets/font.woff2")
    assert r.headers["content-type"] == "font/woff2"
    assert r.content == b"wOF2\x00\x01"
    assert r.headers["content-length"] == "6"
    assert client.get("/ui/assets/logo.svg").headers["content-type"] == "image/svg+xml"
    assert client.get("/ui/assets/app.js.map").headers["content-type"] == "application/json"
    assert client.get("/ui/assets/app.js").headers["content-type"] == "text/javascript; charset=utf-8"
    assert client.get("/ui/assets/app.css").headers["content-type"] == "text/css; charset=utf-8"
    # Outside the table: the platform guess, then the binary default.
    assert client.get("/ui/assets/notes.txt").headers["content-type"].startswith("text/plain")
    r = client.get("/ui/assets/blob.zzunknown")
    assert r.headers["content-type"] == "application/octet-stream"
    assert r.content == b"\x00\x01\x02"

    # Only a page is marked for revalidation.
    r = client.get("/ui/other.HTML")
    assert r.headers["content-type"] == "text/html; charset=utf-8"
    assert r.headers["cache-control"] == "no-cache"
    for url in ("/ui/assets/app.js", "/ui/assets/app.css", "/ui/assets/font.woff2"):
        assert "cache-control" not in client.get(url).headers, url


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

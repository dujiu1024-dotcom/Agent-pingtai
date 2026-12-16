import re

from fastapi import FastAPI
from fastapi.testclient import TestClient

from agent_platform.web.app import create_platform_web_router


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(create_platform_web_router())
    return TestClient(app)


def test_platform_web_serves_agent_platform_workbench_by_default():
    client = _client()
    response = client.get("/app/")
    assert response.status_code == 200
    assert '<div id="root"></div>' in response.text
    assert "<title>Agent 平台</title>" in response.text
    assert response.headers["cache-control"] == "no-store"

    # The checked-in production bundle must expose the appended menu too;
    # source-only navigation changes are not sufficient for the served UI.
    script_path = re.search(r'<script type="module" crossorigin src="([^"]+\.js)"', response.text)
    stylesheet_path = re.search(r'href="([^"]+\.css)"', response.text)
    assert script_path is not None
    assert stylesheet_path is not None
    bundle = client.get(script_path.group(1))
    stylesheet = client.get(stylesheet_path.group(1))
    assert bundle.status_code == 200
    assert "Agent 运行态" in bundle.text
    assert stylesheet.status_code == 200
    assert ".prototype-nav-section-label" in stylesheet.text


def test_platform_web_keeps_workbench_available_with_explicit_modern_flag():
    response = _client().get("/app/?modern=1")
    assert response.status_code == 200
    assert '<div id="root"></div>' in response.text
    assert response.headers["cache-control"] == "no-store"


def test_platform_web_spa_fallback_serves_workbench_index():
    response = _client().get("/app/workbench/batch")
    assert response.status_code == 200
    assert '<div id="root"></div>' in response.text
    assert response.headers["cache-control"] == "no-store"


def test_platform_web_returns_503_when_workbench_build_is_missing(tmp_path, monkeypatch):
    from agent_platform.web import app as web_app

    monkeypatch.setattr(web_app, "STATIC", tmp_path)
    client = _client()
    assert client.get("/app/").status_code == 503
    assert client.get("/app/workbench/batch").status_code == 503


def test_platform_web_root_redirects_to_app():
    response = _client().get("/", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == "/app/"


def test_platform_web_rejects_unknown_and_traversal_assets():
    client = _client()
    assert client.get("/app/assets/not-allowed.js").status_code == 404
    assert client.get("/app/assets/%2e%2e%2findex.html").status_code == 404

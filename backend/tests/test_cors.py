"""Cross-origin SPA (GitHub Pages): CORS only for listed origins and only under /api/."""
import pytest
from django.test import Client, override_settings

PAGES = "https://example.github.io"


def preflight(path, origin):
    return Client().options(path, HTTP_ORIGIN=origin, HTTP_ACCESS_CONTROL_REQUEST_METHOD="GET",
                            HTTP_ACCESS_CONTROL_REQUEST_HEADERS="authorization,x-organization-id")


@pytest.mark.django_db
@override_settings(CORS_ALLOWED_ORIGINS=[PAGES])
def test_allowed_origin_gets_cors_headers():
    r = preflight("/api/health/", PAGES)
    assert r.headers["Access-Control-Allow-Origin"] == PAGES
    allowed = r.headers["Access-Control-Allow-Headers"].lower()
    assert "authorization" in allowed and "x-organization-id" in allowed
    assert "Access-Control-Allow-Credentials" not in r.headers
    r = Client().get("/api/health/", HTTP_ORIGIN=PAGES)
    assert r.headers["Access-Control-Expose-Headers"] == "Content-Disposition"


@pytest.mark.django_db
@override_settings(CORS_ALLOWED_ORIGINS=[PAGES])
def test_other_origins_and_non_api_paths_get_none():
    assert "Access-Control-Allow-Origin" not in preflight("/api/health/", "https://evil.example").headers
    assert "Access-Control-Allow-Origin" not in preflight("/admin/login/", PAGES).headers


@pytest.mark.django_db
def test_no_cors_by_default():
    assert "Access-Control-Allow-Origin" not in preflight("/api/health/", PAGES).headers


@pytest.mark.django_db(transaction=True)
@override_settings(CORS_ALLOWED_ORIGINS=[PAGES])
def test_websocket_accepts_cors_origin_only(org, owner):
    import asyncio

    from channels.testing import WebsocketCommunicator

    from config.asgi import application

    from .conftest import client_for

    def ticket():
        return client_for(owner, org).post("/api/realtime/ticket/").data["ticket"]

    async def connect(origin, t):
        ws = WebsocketCommunicator(application, f"/ws/live/?ticket={t}", headers=[(b"host", b"localhost"), (b"origin", origin)])
        ok, _ = await ws.connect()
        await ws.disconnect()
        return ok

    assert asyncio.run(connect(PAGES.encode(), ticket()))
    assert not asyncio.run(connect(b"https://evil.example", ticket()))

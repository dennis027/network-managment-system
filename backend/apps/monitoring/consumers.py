"""Live dashboard feed.

Browsers cannot set Authorization headers on WebSocket upgrades, and JWTs in URLs end up in logs. So the
client first POSTs /api/realtime/ticket/ (JWT-authenticated, org-scoped) and receives a random single-use
ticket valid for 30 s, then connects to /ws/live/?ticket=<ticket>. Membership is re-checked at connect.
"""
from urllib.parse import parse_qs

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.core.cache import cache

from apps.organizations.models import Membership

from .realtime import group_name


@database_sync_to_async
def _redeem(ticket: str):
    key = f"ws-ticket:{ticket}"
    data = cache.get(key)
    if not data:
        return None
    cache.delete(key)  # single use
    ok = Membership.objects.filter(
        user_id=data["user"], organization_id=data["org"], user__is_active=True, organization__is_active=True
    ).exists()
    return data if ok else None


class LiveConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        params = parse_qs(self.scope.get("query_string", b"").decode())
        ticket = (params.get("ticket") or [""])[0]
        data = await _redeem(ticket) if ticket else None
        if data is None:
            await self.close(code=4401)
            return
        self.group = group_name(data["org"])
        await self.channel_layer.group_add(self.group, self.channel_name)
        await self.accept()
        await self.send_json({"event": "hello", "data": {"organization": data["org"]}})

    async def disconnect(self, code):
        if getattr(self, "group", None):
            await self.channel_layer.group_discard(self.group, self.channel_name)

    async def receive_json(self, content, **kwargs):
        if content.get("type") == "ping":
            await self.send_json({"event": "pong"})

    async def push(self, message):
        await self.send_json({"event": message["event"], "data": message["data"]})

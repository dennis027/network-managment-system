"""Push live updates to dashboards of one organisation over Channels."""
import logging

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.core.serializers.json import DjangoJSONEncoder
import json

log = logging.getLogger(__name__)


def group_name(organization_id) -> str:
    return f"org.{organization_id}"


def broadcast(organization_id, event: str, data: dict) -> None:
    layer = get_channel_layer()
    if layer is None:
        return
    try:
        payload = json.loads(json.dumps(data, cls=DjangoJSONEncoder))
        async_to_sync(layer.group_send)(group_name(organization_id), {"type": "push", "event": event, "data": payload})
    except Exception:  # live updates are best-effort; never break ingestion
        log.warning("realtime broadcast failed for %s", event, exc_info=True)

from celery import shared_task
from django.utils import timezone

from . import engine
from .channels import DeliveryError, send
from .models import Notification, NotificationChannel


@shared_task(name="alerts.deliver", bind=True, ignore_result=True, max_retries=4, soft_time_limit=30, time_limit=40)
def deliver(self, notification_id):
    n = Notification.objects.select_related("incident__device", "channel").filter(pk=notification_id).first()
    if n is None or n.channel is None or n.status == Notification.Status.SENT:
        return
    n.attempts += 1
    try:
        send(n.channel, n.incident, n.reason)
    except DeliveryError as exc:
        n.error = str(exc)[:300]
        NotificationChannel.objects.filter(pk=n.channel_id).update(last_error=n.error)
        if self.request.retries < self.max_retries and not self.request.is_eager:
            n.save(update_fields=["attempts", "error"])
            raise self.retry(countdown=30 * 2 ** self.request.retries)
        n.status = Notification.Status.FAILED
        n.save(update_fields=["attempts", "error", "status"])
        return
    n.status, n.sent_at, n.error = Notification.Status.SENT, timezone.now(), ""
    n.save(update_fields=["attempts", "status", "sent_at", "error"])
    NotificationChannel.objects.filter(pk=n.channel_id).update(last_used_at=n.sent_at, last_error="")


@shared_task(name="alerts.evaluate", ignore_result=True, soft_time_limit=120, time_limit=150)
def evaluate():
    engine.evaluate_metric_rules()
    engine.housekeeping()

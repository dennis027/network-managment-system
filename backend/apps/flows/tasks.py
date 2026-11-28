from datetime import timedelta

from celery import shared_task
from django.utils import timezone

from .models import FlowSummary, FlowTalker


@shared_task(name="flows.enforce_retention", ignore_result=True)
def enforce_retention(days=14):
    cutoff = timezone.now() - timedelta(days=days)
    FlowTalker.objects.filter(bucket__lt=cutoff).delete()
    FlowSummary.objects.filter(bucket__lt=cutoff).delete()

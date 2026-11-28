import calendar
from datetime import datetime, time, timedelta, timezone as dt_tz

from celery import shared_task
from django.core.mail import EmailMessage
from django.utils import timezone

from . import data, render
from .models import Report, ReportSchedule

MAX_REPORT_BYTES = 20 * 1024 * 1024


@shared_task(name="reports.generate", ignore_result=True, soft_time_limit=600, time_limit=660)
def generate(report_id):
    report = Report.objects.select_related("organization").filter(pk=report_id).first()
    if report is None or report.status not in (Report.Status.QUEUED, Report.Status.FAILED):
        return
    report.status = Report.Status.RUNNING
    report.save(update_fields=["status"])
    try:
        dataset = data.BUILDERS[report.kind](report.organization, report.period_start, report.period_end, report.params or {})
        period = f"{report.period_start:%Y-%m-%d %H:%M} – {report.period_end:%Y-%m-%d %H:%M} UTC"
        if report.format == "csv":
            content = render.to_csv(dataset)
        else:
            content = render.to_pdf(dataset, report.organization.name, period)
        if len(content) > MAX_REPORT_BYTES:
            raise ValueError("Report exceeds 20 MB; narrow the scope")
        report.content, report.size = content, len(content)
        report.filename = f"{report.organization.slug}-{report.kind}-{report.period_start:%Y%m%d}-{report.period_end:%Y%m%d}.{report.format}"
        report.status, report.error = Report.Status.DONE, ""
    except Exception as exc:  # surface the failure on the report instead of losing it in a worker log
        report.status, report.error = Report.Status.FAILED, f"{exc.__class__.__name__}: {exc}"[:300]
    report.save()
    return report.status


def previous_period(frequency, now=None):
    now = now or timezone.now()
    today = datetime.combine(now.date(), time.min, tzinfo=dt_tz.utc)
    if frequency == "daily":
        return today - timedelta(days=1), today
    if frequency == "weekly":
        monday = today - timedelta(days=today.weekday())
        return monday - timedelta(days=7), monday
    first = today.replace(day=1)
    prev_last = first - timedelta(days=1)
    return prev_last.replace(day=1), first


def next_run(frequency, now=None):
    now = now or timezone.now()
    today = datetime.combine(now.date(), time(hour=1), tzinfo=dt_tz.utc)  # 01:00 UTC, after the last hourly rollup
    if frequency == "daily":
        return today + timedelta(days=1)
    if frequency == "weekly":
        return today + timedelta(days=7 - today.weekday())
    days = calendar.monthrange(today.year, today.month)[1]
    return today.replace(day=1) + timedelta(days=days)


@shared_task(name="reports.run_schedules", ignore_result=True)
def run_schedules():
    now = timezone.now()
    for s in ReportSchedule.objects.filter(enabled=True, next_run_at__lte=now, organization__is_active=True):
        start, end = previous_period(s.frequency, now)
        r = Report.objects.create(organization_id=s.organization_id, kind=s.kind, format=s.format, period_start=start, period_end=end,
                                  params=s.params, schedule=s)
        generate(r.pk)
        r.refresh_from_db()
        if r.status == Report.Status.DONE and s.recipients:
            mail = EmailMessage(f"[DEN NMS] {r.get_kind_display()} — {start:%Y-%m-%d} to {end:%Y-%m-%d}",
                                f"Attached: {r.get_kind_display()} for {start:%Y-%m-%d} – {end:%Y-%m-%d} (UTC).", to=s.recipients)
            mail.attach(r.filename, bytes(r.content), "application/pdf" if r.format == "pdf" else "text/csv")
            mail.send(fail_silently=True)
        s.last_run_at, s.next_run_at = now, next_run(s.frequency, now)
        s.save(update_fields=["last_run_at", "next_run_at"])

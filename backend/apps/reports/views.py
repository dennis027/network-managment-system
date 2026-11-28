import re
from datetime import timedelta

from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action

from apps.audit.service import record
from apps.core.tenancy import TenantQuerysetMixin, allowed_device_ids
from apps.organizations.models import Role

from .models import Report, ReportSchedule
from .tasks import generate, next_run

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _clean_params(params):
    if not isinstance(params, dict):
        raise serializers.ValidationError({"params": "Must be an object"})
    allowed = {"group", "site", "devices", "sla_policy", "target_pct"}
    return {k: v for k, v in params.items() if k in allowed}


class ReportSerializer(serializers.ModelSerializer):
    class Meta:
        model = Report
        fields = ["id", "kind", "format", "period_start", "period_end", "params", "status", "error", "filename", "size", "schedule", "created_at"]
        read_only_fields = ["status", "error", "filename", "size", "schedule", "created_at"]

    def validate(self, attrs):
        if attrs["kind"] == "sla":
            from apps.billing.limits import require_feature

            require_feature(self.context["organization"], "sla")
        if attrs["period_end"] <= attrs["period_start"]:
            raise serializers.ValidationError({"period_end": "Must be after period_start"})
        if attrs["period_end"] - attrs["period_start"] > timedelta(days=400):
            raise serializers.ValidationError("Maximum period is 400 days")
        attrs["params"] = _clean_params(attrs.get("params", {}))
        return attrs


class ReportViewSet(TenantQuerysetMixin, mixins.CreateModelMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin,
                    mixins.DestroyModelMixin, viewsets.GenericViewSet):
    queryset = Report.objects.defer("content")
    serializer_class = ReportSerializer
    write_role = Role.VIEWER  # reports are read-only views of data the member can already see
    action_roles = {"destroy": Role.ADMIN}
    customer_ok = True
    filterset_fields = ["kind", "status", "schedule"]

    def perform_create(self, serializer):
        params = serializer.validated_data["params"]
        allowed = allowed_device_ids(self.request)
        if allowed is not None:
            params["allowed_devices"] = [str(x) for x in allowed]
        report = serializer.save(organization=self.request.organization, created_by=self.request.user, params=params)
        record("report.requested", request=self.request, target=report, metadata={"kind": report.kind})
        transaction.on_commit(lambda: generate.delay(report.pk))

    def get_queryset(self):
        qs = super().get_queryset()
        if allowed_device_ids(self.request) is not None:
            qs = qs.filter(created_by=self.request.user)  # customers only see their own reports
        return qs

    @action(detail=True, methods=["get"])
    def download(self, request, pk=None):
        r = Report.objects.get(pk=self.get_object().pk)
        if r.status != Report.Status.DONE:
            return HttpResponse(status=409)
        resp = HttpResponse(bytes(r.content), content_type="application/pdf" if r.format == "pdf" else "text/csv; charset=utf-8")
        resp["Content-Disposition"] = f'attachment; filename="{r.filename}"'
        return resp


class ScheduleSerializer(serializers.ModelSerializer):
    class Meta:
        model = ReportSchedule
        exclude = ["organization"]
        read_only_fields = ["next_run_at", "last_run_at", "created_at", "updated_at"]

    def validate_recipients(self, value):
        if not isinstance(value, list) or len(value) > 50 or not all(isinstance(v, str) and EMAIL_RE.match(v) for v in value):
            raise serializers.ValidationError("A list of up to 50 email addresses")
        return value

    def validate_params(self, value):
        return _clean_params(value)

    def validate(self, attrs):
        from apps.billing.limits import require_feature

        require_feature(self.context["organization"], "scheduled_reports")
        return attrs


class ScheduleViewSet(TenantQuerysetMixin, viewsets.ModelViewSet):
    queryset = ReportSchedule.objects.all()
    serializer_class = ScheduleSerializer

    def perform_create(self, serializer):
        s = serializer.save(organization=self.request.organization, next_run_at=next_run(serializer.validated_data["frequency"]))
        record("report_schedule.created", request=self.request, target=s)

    def perform_update(self, serializer):
        s = serializer.save()
        s.next_run_at = next_run(s.frequency)
        s.save(update_fields=["next_run_at"])

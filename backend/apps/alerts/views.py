from django.utils import timezone
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.audit.service import record
from apps.core.tenancy import TenantQuerysetMixin
from apps.devices.models import Device, DeviceGroup, Site
from apps.devices.serializers import OrgScopedPrimaryKeyRelatedField
from apps.organizations.models import Role

from . import channels as channel_lib
from . import engine
from .models import AlertRule, Incident, IncidentActivity, MaintenanceWindow, Notification, NotificationChannel, UserNotification


class ChannelSerializer(serializers.ModelSerializer):
    secret = serializers.DictField(write_only=True, required=False)
    secret_fields_set = serializers.SerializerMethodField()

    class Meta:
        model = NotificationChannel
        exclude = ["organization"]
        read_only_fields = ["last_used_at", "last_error", "created_at", "updated_at"]

    def get_secret_fields_set(self, obj):
        return sorted(k for k, v in (obj.secret or {}).items() if v)

    def validate(self, attrs):
        kind = attrs.get("kind", getattr(self.instance, "kind", None))
        if self.instance and "kind" in attrs and attrs["kind"] != self.instance.kind:
            raise serializers.ValidationError({"kind": "Kind cannot be changed"})
        from apps.devices.credentials import merge_secret

        secret = merge_secret(self.instance.secret if self.instance else {}, attrs.pop("secret", None) or {})
        config = attrs.get("config", self.instance.config if self.instance else {})
        try:
            attrs["config"], attrs["secret"] = channel_lib.validate(kind, config, secret)
        except ValueError as exc:
            raise serializers.ValidationError(exc.args[0])
        if kind == "sms":
            from apps.billing.limits import require_feature

            require_feature(self.context["organization"], "sms")
        return attrs


class RuleSerializer(serializers.ModelSerializer):
    devices = OrgScopedPrimaryKeyRelatedField(queryset=Device.objects.all(), many=True, required=False)
    groups = OrgScopedPrimaryKeyRelatedField(queryset=DeviceGroup.objects.all(), many=True, required=False)
    sites = OrgScopedPrimaryKeyRelatedField(queryset=Site.objects.all(), many=True, required=False)
    channels = OrgScopedPrimaryKeyRelatedField(queryset=NotificationChannel.objects.all(), many=True, required=False)
    escalation_channels = OrgScopedPrimaryKeyRelatedField(queryset=NotificationChannel.objects.all(), many=True, required=False)

    class Meta:
        model = AlertRule
        exclude = ["organization"]

    def validate(self, attrs):
        trigger = attrs.get("trigger", getattr(self.instance, "trigger", None))
        get = lambda k: attrs.get(k, getattr(self.instance, k, None))  # noqa: E731
        if trigger == AlertRule.Trigger.METRIC and (not get("metric") or get("threshold") is None):
            raise serializers.ValidationError("Metric rules need metric and threshold")
        if trigger == AlertRule.Trigger.EVENT and not get("event_kinds"):
            raise serializers.ValidationError("Event rules need event_kinds")
        if trigger == AlertRule.Trigger.DEVICE_STATUS and not set(get("statuses") or ["down"]) <= {"down", "warning"}:
            raise serializers.ValidationError({"statuses": "down and/or warning"})
        from apps.devices.models import DeviceEvent

        bad = set(get("event_kinds") or []) - set(DeviceEvent.Kind.values)
        if bad:
            raise serializers.ValidationError({"event_kinds": f"Unknown: {sorted(bad)}"})
        return attrs


class ActivitySerializer(serializers.ModelSerializer):
    actor_email = serializers.EmailField(source="actor.email", default=None, read_only=True)

    class Meta:
        model = IncidentActivity
        fields = ["action", "message", "actor_email", "created_at"]


class IncidentSerializer(serializers.ModelSerializer):
    device_name = serializers.CharField(source="device.name", default=None, read_only=True)
    interface_name = serializers.CharField(source="interface.name", default=None, read_only=True)
    rule_name = serializers.CharField(source="rule.name", default=None, read_only=True)
    acknowledged_by_email = serializers.EmailField(source="acknowledged_by.email", default=None, read_only=True)
    children_count = serializers.IntegerField(source="children.count", read_only=True)
    duration_seconds = serializers.SerializerMethodField()

    class Meta:
        model = Incident
        exclude = ["organization", "fingerprint"]

    def get_duration_seconds(self, obj):
        return int(((obj.resolved_at or timezone.now()) - obj.first_seen).total_seconds())


class IncidentDetailSerializer(IncidentSerializer):
    activity = ActivitySerializer(many=True, read_only=True)


class NoteSerializer(serializers.Serializer):
    message = serializers.CharField(max_length=2000, required=False, allow_blank=True)


class ChannelViewSet(TenantQuerysetMixin, viewsets.ModelViewSet):
    queryset = NotificationChannel.objects.all()
    serializer_class = ChannelSerializer
    read_role = Role.ADMIN

    def perform_create(self, serializer):
        ch = serializer.save(organization=self.request.organization)
        record("channel.created", request=self.request, target=ch, metadata={"kind": ch.kind})

    def perform_destroy(self, instance):
        record("channel.deleted", request=self.request, target=instance)
        instance.delete()

    @action(detail=True, methods=["post"])
    def test(self, request, pk=None):
        ch = self.get_object()
        fake = Incident(organization=request.organization, severity="info", title=f"Test notification from DEN NMS ({ch.name})",
                        detail="If you can read this, the channel works.", first_seen=timezone.now(), last_seen=timezone.now())
        try:
            channel_lib.send(ch, fake, "test")
        except channel_lib.DeliveryError as exc:
            return Response({"ok": False, "error": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)
        return Response({"ok": True})


class RuleViewSet(TenantQuerysetMixin, viewsets.ModelViewSet):
    queryset = AlertRule.objects.prefetch_related("channels")
    serializer_class = RuleSerializer
    filterset_fields = ["trigger", "enabled"]

    def perform_create(self, serializer):
        r = serializer.save(organization=self.request.organization)
        record("alert_rule.created", request=self.request, target=r)


class IncidentViewSet(TenantQuerysetMixin, viewsets.ReadOnlyModelViewSet):
    queryset = Incident.objects.select_related("device", "interface", "rule", "acknowledged_by")
    filterset_fields = ["status", "severity", "device", "rule", "parent", "suppressed"]
    search_fields = ["title"]
    ordering_fields = ["first_seen", "last_seen", "severity"]
    device_lookup = "device"
    action_roles = {"acknowledge": Role.OPERATOR, "resolve_incident": Role.OPERATOR, "note": Role.OPERATOR}

    def get_serializer_class(self):
        return IncidentDetailSerializer if self.action == "retrieve" else IncidentSerializer

    @action(detail=True, methods=["post"])
    def acknowledge(self, request, pk=None):
        inc = engine.acknowledge(self.get_object(), request.user, str((request.data or {}).get("message", ""))[:2000])
        return Response(IncidentSerializer(inc).data)

    @action(detail=True, methods=["post"], url_path="resolve")
    def resolve_incident(self, request, pk=None):
        inc = engine.resolve(self.get_object(), request.user, (request.data or {}).get("message", "")[:2000])
        return Response(IncidentSerializer(inc).data)

    @action(detail=True, methods=["post"])
    def note(self, request, pk=None):
        s = NoteSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        IncidentActivity.objects.create(incident=self.get_object(), actor=request.user, action="note", message=s.validated_data.get("message", ""))
        return Response(status=status.HTTP_201_CREATED)


class MaintenanceSerializer(serializers.ModelSerializer):
    devices = OrgScopedPrimaryKeyRelatedField(queryset=Device.objects.all(), many=True, required=False)
    groups = OrgScopedPrimaryKeyRelatedField(queryset=DeviceGroup.objects.all(), many=True, required=False)
    sites = OrgScopedPrimaryKeyRelatedField(queryset=Site.objects.all(), many=True, required=False)
    active = serializers.SerializerMethodField()

    class Meta:
        model = MaintenanceWindow
        exclude = ["organization", "created_by"]

    def get_active(self, obj):
        return obj.starts_at <= timezone.now() < obj.ends_at

    def validate(self, attrs):
        s, e = attrs.get("starts_at", getattr(self.instance, "starts_at", None)), attrs.get("ends_at", getattr(self.instance, "ends_at", None))
        if s and e and e <= s:
            raise serializers.ValidationError({"ends_at": "Must be after starts_at"})
        return attrs


class MaintenanceViewSet(TenantQuerysetMixin, viewsets.ModelViewSet):
    queryset = MaintenanceWindow.objects.all()
    serializer_class = MaintenanceSerializer
    write_role = Role.OPERATOR

    def perform_create(self, serializer):
        w = serializer.save(organization=self.request.organization, created_by=self.request.user)
        record("maintenance.created", request=self.request, target=w, metadata={"starts": str(w.starts_at), "ends": str(w.ends_at)})


class NotificationLogSerializer(serializers.ModelSerializer):
    channel_name = serializers.CharField(source="channel.name", default=None, read_only=True)

    class Meta:
        model = Notification
        exclude = ["organization"]


class NotificationLogViewSet(TenantQuerysetMixin, viewsets.ReadOnlyModelViewSet):
    queryset = Notification.objects.select_related("channel")
    serializer_class = NotificationLogSerializer
    read_role = Role.ADMIN
    filterset_fields = ["status", "channel", "incident"]


class InboxSerializer(serializers.ModelSerializer):
    class Meta:
        model = UserNotification
        fields = ["id", "incident", "title", "severity", "read_at", "created_at"]


class InboxViewSet(TenantQuerysetMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    queryset = UserNotification.objects.all()
    serializer_class = InboxSerializer
    customer_ok = True

    def get_queryset(self):
        return super().get_queryset().filter(user=self.request.user)

    @action(detail=False, methods=["post"], url_path="mark-read")
    def mark_read(self, request):
        ids = request.data.get("ids")
        qs = self.get_queryset().filter(read_at__isnull=True)
        if isinstance(ids, list):
            qs = qs.filter(pk__in=ids)
        return Response({"marked": qs.update(read_at=timezone.now())})

    @action(detail=False, methods=["get"], url_path="unread-count")
    def unread_count(self, request):
        return Response({"unread": self.get_queryset().filter(read_at__isnull=True).count()})

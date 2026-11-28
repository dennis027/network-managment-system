from rest_framework import serializers

from apps.accounts.models import User
from apps.core import netscope
from apps.devices.models import DeviceGroup

from .models import AuthorisedNetwork, Membership, Organization, Role


class OrganizationSerializer(serializers.ModelSerializer):
    device_count = serializers.SerializerMethodField()

    class Meta:
        model = Organization
        fields = ["id", "name", "slug", "kind", "plan", "max_devices", "timezone", "device_count", "parent", "subscription_status", "created_at"]
        read_only_fields = ["id", "slug", "plan", "max_devices", "device_count", "parent", "subscription_status", "created_at"]

    def get_device_count(self, obj):
        from apps.devices.models import Device

        return Device.objects.filter(organization=obj).count()


class MembershipSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(write_only=True, required=False)
    user_email = serializers.EmailField(source="user.email", read_only=True)
    user_name = serializers.CharField(source="user.full_name", read_only=True)

    device_groups = serializers.PrimaryKeyRelatedField(many=True, required=False, queryset=DeviceGroup.objects.all())

    class Meta:
        model = Membership
        fields = ["id", "email", "user_email", "user_name", "role", "device_groups", "created_at"]
        read_only_fields = ["id", "user_email", "user_name", "created_at"]

    def validate_device_groups(self, groups):
        org = self.context["organization"]
        if any(g.organization_id != org.pk for g in groups):
            raise serializers.ValidationError("Unknown group")
        if groups:
            from apps.billing.limits import require_feature

            require_feature(org, "customer_portal")
        return groups

    def validate_role(self, role):
        request = self.context["request"]
        actor = request._membership
        if role == Role.OWNER and actor.role != Role.OWNER:
            raise serializers.ValidationError("Only owners can grant the owner role")
        return role

    def validate(self, attrs):
        groups = attrs.get("device_groups", list(self.instance.device_groups.all()) if self.instance else [])
        if groups and attrs.get("role", getattr(self.instance, "role", Role.VIEWER)) != Role.VIEWER:
            raise serializers.ValidationError({"role": "Customer-portal members (restricted to device groups) must be viewers"})
        if self.instance is None:
            from apps.billing.limits import check_user_quota

            check_user_quota(self.context["organization"])
            email = (attrs.pop("email", "") or "").lower()
            user = User.objects.filter(email=email, is_active=True).first()
            if user is None:
                raise serializers.ValidationError({"email": "No active user with that email. Ask them to register first."})
            if Membership.objects.filter(organization=self.context["organization"], user=user).exists():
                raise serializers.ValidationError({"email": "Already a member"})
            attrs["user"] = user
        else:
            attrs.pop("email", None)
        return attrs


class AuthorisedNetworkSerializer(serializers.ModelSerializer):
    attested_by_email = serializers.EmailField(source="attested_by.email", read_only=True)
    attestation = serializers.BooleanField(
        write_only=True,
        help_text="Must be true: you confirm the organisation is authorised to monitor and scan this range.",
    )

    class Meta:
        model = AuthorisedNetwork
        fields = ["id", "cidr", "description", "allow_discovery", "attestation", "attested_by_email", "created_at"]
        read_only_fields = ["id", "attested_by_email", "created_at"]

    def validate_cidr(self, value):
        try:
            return str(netscope.validate_authorised_network(value))
        except netscope.ScopeError as exc:
            raise serializers.ValidationError(str(exc))

    def validate_attestation(self, value):
        if value is not True:
            raise serializers.ValidationError("You must attest that you are authorised to monitor this range")
        return value

    def create(self, validated):
        validated.pop("attestation", None)
        return super().create(validated)

    def update(self, instance, validated):
        validated.pop("attestation", None)
        return super().update(instance, validated)

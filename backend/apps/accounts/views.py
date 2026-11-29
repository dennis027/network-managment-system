from django.conf import settings
from django.contrib.auth import authenticate
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken

from apps.audit.service import record

from . import mfa
from .models import User
from .serializers import (
    CodeSerializer,
    LoginSerializer,
    MfaVerifySerializer,
    PasswordConfirmSerializer,
    RegisterSerializer,
    UserSerializer,
)


def _tokens(user):
    refresh = RefreshToken.for_user(user)
    return {"access": str(refresh.access_token), "refresh": str(refresh), "user": UserSerializer(user).data}


class LoginThrottled(APIView):
    permission_classes = [permissions.AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"


class LoginView(LoginThrottled):
    """Step 1: password. Returns tokens, or `mfa_required` + a 5-minute `mfa_token`."""

    def post(self, request):
        s = LoginSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        user = authenticate(request, email=s.validated_data["email"].lower(), password=s.validated_data["password"])
        if user is None or not user.is_active:
            record("auth.login_failed", request=request, metadata={"email": s.validated_data["email"].lower()})
            return Response({"detail": "Invalid credentials"}, status=status.HTTP_401_UNAUTHORIZED)
        if user.mfa_enabled:
            return Response({"mfa_required": True, "mfa_token": mfa.issue_pending_token(user)})
        record("auth.login", request=request, actor=user)
        return Response(_tokens(user))


class MfaLoginView(LoginThrottled):
    """Step 2: TOTP code + mfa_token from step 1."""

    def post(self, request):
        s = MfaVerifySerializer(data=request.data)
        s.is_valid(raise_exception=True)
        uid = mfa.read_pending_token(s.validated_data["mfa_token"])
        user = User.objects.filter(pk=uid, is_active=True).first() if uid else None
        if user is None or not mfa.verify(user, s.validated_data["code"]):
            record("auth.mfa_failed", request=request, actor=user)
            return Response({"detail": "Invalid or expired code"}, status=status.HTTP_401_UNAUTHORIZED)
        record("auth.login", request=request, actor=user, metadata={"mfa": True})
        return Response(_tokens(user))


class RegisterView(LoginThrottled):
    def post(self, request):
        if not settings.ALLOW_SELF_REGISTRATION:
            return Response({"detail": "Self-registration is disabled"}, status=status.HTTP_403_FORBIDDEN)
        s = RegisterSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        user = s.save()
        org = user.memberships.first().organization
        record("org.registered", request=request, actor=user, organization=org, target=org)
        return Response(_tokens(user), status=status.HTTP_201_CREATED)


class LogoutView(APIView):
    def post(self, request):
        try:
            RefreshToken(request.data.get("refresh", "")).blacklist()
        except TokenError:
            pass
        record("auth.logout", request=request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    def get(self, request):
        data = UserSerializer(request.user).data
        from apps.organizations.models import ROLE_RANK, Organization

        orgs = {}
        for m in request.user.memberships.select_related("organization").filter(organization__is_active=True):
            restricted = m.device_groups.exists()
            orgs[str(m.organization_id)] = {"id": str(m.organization_id), "name": m.organization.name, "slug": m.organization.slug,
                                            "role": m.role, "restricted": restricted, "plan": m.organization.plan, "via_msp": None}
            if ROLE_RANK[m.role] >= ROLE_RANK["admin"]:
                for child in Organization.objects.filter(parent=m.organization, is_active=True):
                    orgs.setdefault(str(child.pk), {"id": str(child.pk), "name": child.name, "slug": child.slug, "role": m.role,
                                                    "restricted": False, "plan": child.plan, "via_msp": m.organization.name})
        data["organizations"] = sorted(orgs.values(), key=lambda o: (o["via_msp"] is not None, o["name"].lower()))
        return Response(data)


class MfaSetupView(APIView):
    """Generate a pending seed (not active until confirmed)."""

    def post(self, request):
        user = request.user
        if user.mfa_enabled:
            return Response({"detail": "MFA already enabled"}, status=status.HTTP_400_BAD_REQUEST)
        secret = mfa.new_secret()
        user.mfa_secret = {"pending": secret}
        user.save(update_fields=["mfa_secret"])
        uri, qr = mfa.provisioning(user, secret)
        return Response({"otpauth_uri": uri, "qr_svg": qr, "secret": secret})


class MfaConfirmView(APIView):
    def post(self, request):
        s = CodeSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        user = request.user
        pending = (user.mfa_secret or {}).get("pending")
        if not pending or not mfa.verify(user, s.validated_data["code"], secret=pending):
            return Response({"detail": "Invalid code"}, status=status.HTTP_400_BAD_REQUEST)
        user.mfa_secret = {"seed": pending}
        user.mfa_enabled = True
        user.save(update_fields=["mfa_secret", "mfa_enabled"])
        record("auth.mfa_enabled", request=request)
        return Response({"mfa_enabled": True})


class MfaDisableView(APIView):
    def post(self, request):
        s = PasswordConfirmSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        user = request.user
        if not user.check_password(s.validated_data["password"]) or not mfa.verify(user, s.validated_data["code"]):
            return Response({"detail": "Invalid password or code"}, status=status.HTTP_400_BAD_REQUEST)
        user.mfa_enabled = False
        user.mfa_secret = {}
        user.save(update_fields=["mfa_enabled", "mfa_secret"])
        record("auth.mfa_disabled", request=request)
        return Response({"mfa_enabled": False})

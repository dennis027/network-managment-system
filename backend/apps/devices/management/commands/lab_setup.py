"""Register the docker-compose.lab.yml simulators as devices in an organisation — LAB USE ONLY.

    docker compose -f docker-compose.yml -f docker-compose.lab.yml exec backend \
        python manage.py lab_setup --email you@example.com --routeros-password "$LAB_ROUTEROS_PASSWORD"
"""
import os

from django.core.management.base import BaseCommand, CommandError

from apps.devices.models import CredentialProfile, Device, MonitoringProfile
from apps.devices.services import sync_poll_states
from apps.organizations.models import AuthorisedNetwork, Membership, Role

LAB_NET = "172.31.250.0/24"


class Command(BaseCommand):
    help = "Create lab credentials and devices for the SNMP/RouterOS simulators"

    def add_arguments(self, parser):
        parser.add_argument("--email", required=True, help="An owner of the target organisation")
        parser.add_argument("--routeros-password", default=os.environ.get("LAB_ROUTEROS_PASSWORD"))

    def handle(self, *args, email, routeros_password, **opts):
        m = Membership.objects.select_related("organization", "user").filter(user__email=email.lower(), role=Role.OWNER).first()
        if m is None:
            raise CommandError("No organisation owned by that user")
        if not routeros_password:
            raise CommandError("--routeros-password or LAB_ROUTEROS_PASSWORD is required")
        org = m.organization
        AuthorisedNetwork.objects.get_or_create(organization=org, cidr=LAB_NET, defaults={"description": "Docker lab simulators", "attested_by": m.user})
        profile = MonitoringProfile.objects.filter(organization=org, is_default=True).first() or MonitoringProfile.create_default(org)
        snmp_cred, _ = CredentialProfile.objects.get_or_create(
            organization=org, name="Lab SNMP v2c", kind="snmp_v2c", defaults={"options": {"port": 1161}, "secret": {"community": "mikrotik-lab"}}
        )
        ros_cred, _ = CredentialProfile.objects.get_or_create(
            organization=org, name="Lab RouterOS (plain)", kind="routeros",
            defaults={"options": {"transport": "plain", "port": 8728, "tls_verify": None, "tls_fingerprint": "", "ca_pem": ""},
                      "secret": {"username": "nms", "password": routeros_password}},
        )
        ssh_cred, _ = CredentialProfile.objects.get_or_create(
            organization=org, name="Lab SSH", kind="ssh",
            defaults={"options": {"port": 2222, "host_key_sha256": ""}, "secret": {"username": "nms", "password": routeros_password}},
        )
        for name, ip, kwargs in [
            ("LAB snmpsim CCR (simulated)", "172.31.250.10", {"snmp_credential": snmp_cred}),
            ("LAB RouterOS API (simulated)", "172.31.250.11",
             {"routeros_credential": ros_cred, "ssh_credential": ssh_cred, "vendor": "mikrotik", "flow_enabled": True}),
        ]:
            device, created = Device.objects.update_or_create(
                organization=org, management_ip=ip,
                defaults={"name": name, "monitoring_profile": profile, "tags": ["lab", "simulated"], **kwargs},
            )
            sync_poll_states(device)
            self.stdout.write(f"{'created' if created else 'exists '} {device}")
        self.stdout.write(self.style.SUCCESS("Lab devices ready. They are simulators and are tagged 'simulated'."))

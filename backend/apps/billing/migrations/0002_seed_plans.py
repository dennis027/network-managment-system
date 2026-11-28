from django.db import migrations

PLANS = [
    dict(code="free", name="Free", max_devices=25, max_users=3, min_poll_interval=60, price_monthly=0, sort=0, features=[]),
    dict(code="pro", name="Professional", max_devices=500, max_users=25, min_poll_interval=30, price_monthly=149, sort=1,
         features=["flows", "config_backups", "service_checks", "sms", "sla", "scheduled_reports"]),
    dict(code="enterprise", name="Enterprise", max_devices=0, max_users=0, min_poll_interval=30, price_monthly=0, sort=2,
         features=["flows", "config_backups", "service_checks", "sms", "sla", "scheduled_reports", "customer_portal"]),
    dict(code="msp", name="MSP / ISP", max_devices=0, max_users=0, min_poll_interval=30, price_monthly=0, sort=3,
         features=["flows", "config_backups", "service_checks", "sms", "sla", "scheduled_reports", "customer_portal", "msp"]),
]


def seed(apps, schema_editor):
    Plan = apps.get_model("billing", "Plan")
    for p in PLANS:
        Plan.objects.update_or_create(code=p["code"], defaults=p)


class Migration(migrations.Migration):
    dependencies = [("billing", "0001_initial")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]

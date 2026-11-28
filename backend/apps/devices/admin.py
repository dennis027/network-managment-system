from django.contrib import admin

from .models import CredentialProfile, Device, DeviceEvent, DeviceGroup, Interface, MonitoringProfile, Site


@admin.register(Device)
class DeviceAdmin(admin.ModelAdmin):
    list_display = ["name", "management_ip", "organization", "vendor", "status", "last_seen_at"]
    list_filter = ["status", "vendor", "device_type"]
    search_fields = ["name", "management_ip"]


@admin.register(CredentialProfile)
class CredentialProfileAdmin(admin.ModelAdmin):
    list_display = ["name", "kind", "organization"]
    exclude = ["secret"]  # never render secrets in admin


for model in (Site, DeviceGroup, MonitoringProfile, Interface, DeviceEvent):
    admin.site.register(model)

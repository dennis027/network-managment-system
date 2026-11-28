from django.contrib import admin

from .models import AuthorisedNetwork, Membership, Organization


class MembershipInline(admin.TabularInline):
    model = Membership
    extra = 0
    raw_id_fields = ["user"]


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    list_display = ["name", "slug", "kind", "plan", "max_devices", "is_active"]
    list_filter = ["kind", "plan", "is_active"]
    search_fields = ["name", "slug"]
    inlines = [MembershipInline]


admin.site.register(AuthorisedNetwork)

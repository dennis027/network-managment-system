from django.contrib import admin

from .models import User


@admin.register(User)
class UserAdmin(admin.ModelAdmin):
    list_display = ["email", "full_name", "is_active", "is_staff", "mfa_enabled", "date_joined"]
    search_fields = ["email", "full_name"]
    exclude = ["password", "mfa_secret", "mfa_last_counter"]
    readonly_fields = ["mfa_enabled", "last_login", "date_joined"]

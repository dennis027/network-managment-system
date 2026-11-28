from django.db import models

from .crypto import decrypt_json, encrypt_json


class EncryptedJSONField(models.TextField):
    """Stores a JSON-serialisable value encrypted with Fernet. Never filter/order on it."""

    description = "Encrypted JSON"

    def from_db_value(self, value, expression, connection):
        if value in (None, ""):
            return {}
        return decrypt_json(value)

    def to_python(self, value):
        if isinstance(value, (dict, list)) or value is None:
            return value
        return decrypt_json(value)

    def get_prep_value(self, value):
        if value is None:
            value = {}
        return encrypt_json(value)

    def value_to_string(self, obj):  # dumpdata must never emit plaintext secrets
        return "<encrypted>"

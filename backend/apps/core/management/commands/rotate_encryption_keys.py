"""Re-encrypt every encrypted column with the first key in FIELD_ENCRYPTION_KEYS.

Rotation: prepend a new key to FIELD_ENCRYPTION_KEYS, deploy, run this command, then remove the old key.
"""
from django.core.management.base import BaseCommand
from django.db import connection, transaction

from apps.core import crypto

COLUMNS = [("devices_credentialprofile", "id", "secret"), ("accounts_user", "id", "mfa_secret")]


class Command(BaseCommand):
    help = "Re-encrypt all encrypted fields with the current primary key"

    @transaction.atomic
    def handle(self, *args, **opts):
        for table, pk, column in COLUMNS:
            with connection.cursor() as cur:
                cur.execute(f"SELECT {pk}, {column} FROM {table} WHERE {column} IS NOT NULL AND {column} <> ''")  # noqa: S608 - constant identifiers
                rows = cur.fetchall()
                for row_id, token in rows:
                    cur.execute(f"UPDATE {table} SET {column} = %s WHERE {pk} = %s", [crypto.rotate(token), row_id])  # noqa: S608
            self.stdout.write(f"{table}.{column}: {len(rows)} rows re-encrypted")

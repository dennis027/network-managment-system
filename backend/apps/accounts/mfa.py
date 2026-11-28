import time

import pyotp
import segno
from django.core import signing

ISSUER = "DEN NMS"
MFA_TOKEN_SALT = "accounts.mfa-pending"
MFA_TOKEN_MAX_AGE = 300


def new_secret() -> str:
    return pyotp.random_base32()


def provisioning(user, secret):
    uri = pyotp.TOTP(secret).provisioning_uri(name=user.email, issuer_name=ISSUER)
    return uri, segno.make(uri, error="m").svg_data_uri(scale=4)


def verify(user, code: str, secret: str = None) -> bool:
    """Valid within ±1 step; a step already used cannot be reused (replay protection)."""
    secret = secret or (user.mfa_secret or {}).get("seed")
    code = (code or "").strip().replace(" ", "")
    if not secret or not code.isdigit() or len(code) != 6:
        return False
    totp = pyotp.TOTP(secret)
    now_counter = int(time.time()) // totp.interval
    for counter in (now_counter - 1, now_counter, now_counter + 1):
        if counter <= user.mfa_last_counter:
            continue
        if pyotp.utils.strings_equal(totp.generate_otp(counter), code):
            user.mfa_last_counter = counter
            user.save(update_fields=["mfa_last_counter"])
            return True
    return False


def issue_pending_token(user) -> str:
    return signing.dumps({"uid": str(user.pk)}, salt=MFA_TOKEN_SALT)


def read_pending_token(token: str):
    try:
        return signing.loads(token, salt=MFA_TOKEN_SALT, max_age=MFA_TOKEN_MAX_AGE)["uid"]
    except (signing.BadSignature, KeyError, TypeError):
        return None

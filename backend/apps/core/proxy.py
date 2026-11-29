"""Client address behind a known number of reverse proxies (e.g. Render's edge in front of Daphne).

Each trusted proxy appends the address it received the connection from to X-Forwarded-For, so with
N trusted proxies the real client is the N-th entry from the right; anything further left was sent
by the client and may be forged. The resolved address replaces REMOTE_ADDR, X-Forwarded-For and
X-Real-IP so throttling (DRF) and the audit log can't be fooled by client-supplied headers.
"""
from django.conf import settings


class TrustedProxyMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        hops = settings.TRUSTED_PROXY_HOPS
        if hops > 0:
            chain = [p.strip() for p in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if p.strip()]
            client = chain[-hops] if len(chain) >= hops else request.META.get("REMOTE_ADDR", "")
            request.META["REMOTE_ADDR"] = client
            request.META["HTTP_X_FORWARDED_FOR"] = client
            request.META["HTTP_X_REAL_IP"] = client
        return self.get_response(request)

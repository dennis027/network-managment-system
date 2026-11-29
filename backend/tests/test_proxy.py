"""Client address behind Render's proxy: only the hop the proxy appended is trusted."""
from django.test import RequestFactory, override_settings

from apps.core.proxy import TrustedProxyMiddleware


def resolve(xff=None, real_ip=None):
    meta = {"REMOTE_ADDR": "10.1.2.3"}
    if xff is not None:
        meta["HTTP_X_FORWARDED_FOR"] = xff
    if real_ip is not None:
        meta["HTTP_X_REAL_IP"] = real_ip
    request = RequestFactory().get("/", **meta)
    TrustedProxyMiddleware(lambda r: r)(request)
    return request.META


@override_settings(TRUSTED_PROXY_HOPS=1)
def test_forged_prefix_and_real_ip_are_ignored():
    meta = resolve(xff="6.6.6.6, 203.0.113.9", real_ip="7.7.7.7")
    assert meta["REMOTE_ADDR"] == meta["HTTP_X_FORWARDED_FOR"] == meta["HTTP_X_REAL_IP"] == "203.0.113.9"


@override_settings(TRUSTED_PROXY_HOPS=1)
def test_missing_header_falls_back_to_peer():
    assert resolve()["REMOTE_ADDR"] == "10.1.2.3"


@override_settings(TRUSTED_PROXY_HOPS=0)
def test_disabled_leaves_request_untouched():
    meta = resolve(xff="6.6.6.6", real_ip="7.7.7.7")
    assert meta["REMOTE_ADDR"] == "10.1.2.3" and meta["HTTP_X_REAL_IP"] == "7.7.7.7"

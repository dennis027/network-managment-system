import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

from django.core.asgi import get_asgi_application  # noqa: E402

django_asgi_app = get_asgi_application()

from channels.routing import ProtocolTypeRouter, URLRouter  # noqa: E402
from channels.security.websocket import OriginValidator  # noqa: E402
from django.conf import settings  # noqa: E402

from apps.monitoring.routing import websocket_urlpatterns  # noqa: E402


class SiteOriginValidator(OriginValidator):
    """Browsers may open the live socket from the API's own hosts or from a CORS-allowed SPA origin
    (the dashboard on GitHub Pages). Read from settings per connection."""

    def __init__(self, application):
        self.application = application

    @property
    def allowed_origins(self):
        return [*settings.ALLOWED_HOSTS, *settings.CORS_ALLOWED_ORIGINS]


application = ProtocolTypeRouter(
    {
        "http": django_asgi_app,
        # Authentication happens inside the consumer via a single-use ticket.
        "websocket": SiteOriginValidator(URLRouter(websocket_urlpatterns)),
    }
)

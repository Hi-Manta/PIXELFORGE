"""WSGI entry point. Vercel finds it through WSGI_APPLICATION (set in settings)."""
import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

application = get_wsgi_application()

from django.conf import settings  # noqa: E402

if settings.EPHEMERAL:
    # Temporary /tmp storage starts empty on every cold start, so create the tables first.
    from django.core.management import call_command

    call_command("migrate", interactive=False, verbosity=0)

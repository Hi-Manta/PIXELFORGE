"""PIXELFORGE settings.

Local run: SQLite + files next to the project.
Vercel run (env VERCEL is set): temporary storage in /tmp, jobs processed inside the
upload request, smaller upload limit. Everything is overridable with env vars.
"""
import os
import warnings
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def env_bool(name, default):
    return os.environ.get(name, "1" if default else "0").lower() in ("1", "true", "yes", "on")


IS_VERCEL = bool(os.environ.get("VERCEL"))
EPHEMERAL = IS_VERCEL or env_bool("PIXELFORGE_EPHEMERAL", False)

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "pixelforge-local-dev-key-change-me-before-any-deployment")
DEBUG = env_bool("DEBUG", not IS_VERCEL)

ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]", "testserver", ".vercel.app", ".github.dev", ".app.github.dev"]
ALLOWED_HOSTS += [h.strip() for h in os.environ.get("ALLOWED_HOSTS", "").split(",") if h.strip()]
CSRF_TRUSTED_ORIGINS = ["https://*.vercel.app", "https://*.github.dev", "https://*.app.github.dev"]
CSRF_TRUSTED_ORIGINS += [o.strip() for o in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

INSTALLED_APPS = [
    "django.contrib.staticfiles",
    "django.contrib.messages",
    "django.contrib.sessions",
    "studio",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.messages.context_processors.messages",
                "studio.context.engine",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATA_DIR = Path("/tmp/pixelforge") if EPHEMERAL else BASE_DIR
if EPHEMERAL:
    DATA_DIR.mkdir(parents=True, exist_ok=True)

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DATA_DIR / "db.sqlite3",
        "OPTIONS": {"timeout": 30},
    }
}

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
WHITENOISE_USE_FINDERS = True          # serve app static files directly, no collectstatic needed
WHITENOISE_AUTOREFRESH = DEBUG
warnings.filterwarnings("ignore", message="No directory at", module="django.core.handlers.base")

MEDIA_ROOT = DATA_DIR / "media"
MEDIA_URL = "media/"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
SESSION_ENGINE = "django.contrib.sessions.backends.signed_cookies"

# ---- PIXELFORGE limits ----
if IS_VERCEL:
    # Vercel functions accept a 4.5 MB request body by default. Setting the env var
    # VERCEL_SUPPORT_LARGE_REQUEST_BODY=1 (public beta) raises that to 20 MiB.
    _big = os.environ.get("VERCEL_SUPPORT_LARGE_REQUEST_BODY") == "1"
    _default_upload, _default_pixels = (18 if _big else 4) * 1024 * 1024, 16_000_000
else:
    _default_upload, _default_pixels = 30 * 1024 * 1024, 36_000_000

PIXELFORGE_MAX_UPLOAD_BYTES = int(os.environ.get("PIXELFORGE_MAX_UPLOAD_BYTES", _default_upload))
PIXELFORGE_MAX_PIXELS = int(os.environ.get("PIXELFORGE_MAX_PIXELS", _default_pixels))
PIXELFORGE_NLM_MAX_PIXELS = 3_000_000            # Non-local means only up to 3 MP (speed)
PIXELFORGE_UPSCALE_BELOW = 900                   # Longest side below this may be upscaled 2x
PIXELFORGE_ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP", "BMP", "TIFF"}
# Serverless hosts freeze threads after the response, so process inside the request there.
PIXELFORGE_SYNC = env_bool("PIXELFORGE_SYNC", IS_VERCEL)
PIXELFORGE_EPHEMERAL = EPHEMERAL

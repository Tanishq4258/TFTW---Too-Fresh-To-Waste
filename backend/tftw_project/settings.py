"""
Django settings for tftw_project.
Reads all secrets from environment variables (.env file via python-dotenv).
"""

import os
from pathlib import Path
from datetime import timedelta
from urllib.parse import urlparse, unquote
from dotenv import load_dotenv

# Load .env from the backend directory
BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / '.env')

# ─── Security ──────────────────────────────────────────────────────────────────
SECRET_KEY = os.environ['DJANGO_SECRET_KEY']
DEBUG = os.getenv('DJANGO_DEBUG', 'False').strip().lower() in ('true', '1', 'yes')

# Never allow wildcard '*' when DEBUG is False
_raw_hosts = os.getenv('DJANGO_ALLOWED_HOSTS', 'localhost,127.0.0.1' if DEBUG else '')
ALLOWED_HOSTS = [
    host.strip()
    for host in _raw_hosts.split(',')
    if host.strip() and (DEBUG or host.strip() != '*')
]

# Site / Frontend domain settings (never hardcoded)
SITE_DOMAIN = os.getenv('SITE_DOMAIN', '').strip()
FRONTEND_URL = os.getenv('FRONTEND_URL', 'http://127.0.0.1:5500' if DEBUG else '').strip().rstrip('/')

# ─── Application definition ───────────────────────────────────────────────────
INSTALLED_APPS = [
    'daphne',                                         # ASGI server for Channels (must be before django.contrib.staticfiles)
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',

    # Third-party
    'rest_framework',
    'rest_framework_simplejwt',
    'rest_framework_simplejwt.token_blacklist',
    'corsheaders',
    'channels',

    # Local
    'apps.accounts',
    'apps.marketplace',
    'apps.payments',
]

MIDDLEWARE = [
    'corsheaders.middleware.CorsMiddleware',          # Must be first
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'tftw_project.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'tftw_project.wsgi.application'
ASGI_APPLICATION = 'tftw_project.asgi.application'

CHANNEL_LAYERS = {
    'default': {
        'BACKEND': 'channels.layers.InMemoryChannelLayer',
    },
}


# ─── Database ─────────────────────────────────────────────────────────────────
# Priority:
#   1. DATABASE_URL (used by Render, Railway, Heroku, etc.)
#   2. Individual DB_NAME / DB_USER / DB_PASSWORD vars (Docker / custom Postgres)
#   3. Local SQLite fallback (development only)
DATABASE_URL = os.getenv('DATABASE_URL', '').strip()

if DATABASE_URL:
    _parsed_db = urlparse(DATABASE_URL)
    if _parsed_db.scheme in ('postgres', 'postgresql', 'pgsql'):
        _db_config = {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': unquote(_parsed_db.path.lstrip('/')),
            'USER': unquote(_parsed_db.username or ''),
            'PASSWORD': unquote(_parsed_db.password or ''),
            'HOST': _parsed_db.hostname or 'localhost',
            'PORT': str(_parsed_db.port or 5432),
            'CONN_MAX_AGE': int(os.getenv('DB_CONN_MAX_AGE', '60')),
        }
        # Support sslmode query param (e.g. ?sslmode=require)
        if _parsed_db.query:
            from urllib.parse import parse_qs
            _qs = parse_qs(_parsed_db.query)
            if 'sslmode' in _qs and _qs['sslmode']:
                _db_config['OPTIONS'] = {'sslmode': _qs['sslmode'][0]}
        DATABASES = {'default': _db_config}
    elif _parsed_db.scheme == 'sqlite':
        DATABASES = {
            'default': {
                'ENGINE': 'django.db.backends.sqlite3',
                'NAME': unquote(_parsed_db.path) or (BASE_DIR / 'db.sqlite3'),
            }
        }
    else:
        raise ValueError(f"Unsupported DATABASE_URL scheme: {_parsed_db.scheme}")
elif os.getenv('DB_NAME') and os.getenv('DB_USER') and os.getenv('DB_PASSWORD'):
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': os.environ['DB_NAME'],
            'USER': os.environ['DB_USER'],
            'PASSWORD': os.environ['DB_PASSWORD'],
            'HOST': os.getenv('DB_HOST', 'localhost'),
            'PORT': os.getenv('DB_PORT', '5432'),
        }
    }
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
        }
    }

# ─── Cache (Redis in production/Docker; safe LocMem fallback locally) ─────────
# Used for rate limiting, pickup-code lockout, AND public API response caching.
REDIS_URL = os.getenv('REDIS_URL', '').strip()
CACHE_DEFAULT_TIMEOUT = int(os.getenv('CACHE_DEFAULT_TIMEOUT', '300'))
LISTINGS_CACHE_TTL = int(os.getenv('LISTINGS_CACHE_TTL', '60'))
RESTAURANTS_CACHE_TTL = int(os.getenv('RESTAURANTS_CACHE_TTL', '120'))
STATS_CACHE_TTL = int(os.getenv('STATS_CACHE_TTL', '60'))

if REDIS_URL:
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.redis.RedisCache',
            'LOCATION': REDIS_URL,
            'TIMEOUT': CACHE_DEFAULT_TIMEOUT,
            'KEY_PREFIX': 'tftw',
            'OPTIONS': {
                'socket_connect_timeout': 2,
                'socket_timeout': 2,
            },
        }
    }
else:
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
            'LOCATION': 'tftw-auth-cache',
            'TIMEOUT': CACHE_DEFAULT_TIMEOUT,
        }
    }

# ─── Sessions (for Google OAuth state/CSRF) ───────────────────────────────────
SESSION_ENGINE = 'django.contrib.sessions.backends.db'
SESSION_COOKIE_SECURE = not DEBUG   # HTTPS in production
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
SESSION_COOKIE_AGE = 600            # 10 minutes (enough for OAuth flow)

# ─── Custom User Model ────────────────────────────────────────────────────────
AUTH_USER_MODEL = 'accounts.User'

# ─── Password Validation ──────────────────────────────────────────────────────
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 8}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# ─── Internationalisation ─────────────────────────────────────────────────────
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Asia/Kolkata'
USE_I18N = True
USE_TZ = True

# ─── Static & Media files ─────────────────────────────────────────────────────
STATIC_URL = '/static/'
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'


# ─── Django REST Framework ────────────────────────────────────────────────────
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'rest_framework_simplejwt.authentication.JWTAuthentication',
    ),
    'DEFAULT_PERMISSION_CLASSES': (
        'rest_framework.permissions.IsAuthenticated',
    ),
}

# ─── Simple JWT ───────────────────────────────────────────────────────────────
SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(minutes=60),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=7),
    'ROTATE_REFRESH_TOKENS': True,
    'BLACKLIST_AFTER_ROTATION': True,
    'UPDATE_LAST_LOGIN': True,
    'ALGORITHM': 'HS256',
    'SIGNING_KEY': SECRET_KEY,
    'AUTH_HEADER_TYPES': ('Bearer',),
    'USER_ID_FIELD': 'id',
    'USER_ID_CLAIM': 'user_id',
}

# ─── CORS & CSRF ──────────────────────────────────────────────────────────────
_cors_origins = []
if DEBUG:
    _cors_origins.extend([
        'http://localhost:3000',
        'http://127.0.0.1:3000',
        'http://localhost:5500',
        'http://127.0.0.1:5500',
        'http://localhost:5173',
        'http://127.0.0.1:5173',
    ])

env_cors = os.getenv('CORS_ALLOWED_ORIGINS', '')
if env_cors:
    for origin in env_cors.split(','):
        cleaned = origin.strip().rstrip('/')
        if cleaned and cleaned not in _cors_origins:
            _cors_origins.append(cleaned)

if FRONTEND_URL and FRONTEND_URL not in _cors_origins:
    _cors_origins.append(FRONTEND_URL)

CORS_ALLOWED_ORIGINS = _cors_origins
CORS_ALLOW_ALL_ORIGINS = DEBUG
CORS_ALLOW_CREDENTIALS = True

_csrf_env = os.getenv('CSRF_TRUSTED_ORIGINS', '')
CSRF_TRUSTED_ORIGINS = [o.strip().rstrip('/') for o in _csrf_env.split(',') if o.strip()]

# ─── Email Configuration ──────────────────────────────────────────────────────
# EMAIL_PROVIDER, EMAIL_API_KEY, EMAIL_FROM are read by apps/accounts/email_service.py
# Django SMTP settings (fallback if EMAIL_PROVIDER=smtp)
EMAIL_BACKEND = os.getenv('DJANGO_EMAIL_BACKEND', 'django.core.mail.backends.console.EmailBackend')
EMAIL_HOST = os.getenv('EMAIL_HOST', 'smtp.gmail.com')
EMAIL_PORT = int(os.getenv('EMAIL_PORT', '587'))
EMAIL_USE_TLS = os.getenv('EMAIL_USE_TLS', 'True') == 'True'
EMAIL_HOST_USER = os.getenv('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.getenv('EMAIL_HOST_PASSWORD', '')
DEFAULT_FROM_EMAIL = os.getenv('EMAIL_FROM', f'noreply@{SITE_DOMAIN}' if SITE_DOMAIN else 'noreply@example.com')

# ─── Security headers (production) ────────────────────────────────────────────
if not DEBUG:
    SECURE_BROWSER_XSS_FILTER = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = 'DENY'
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True

# ─── Razorpay Configuration ───────────────────────────────────────────────────
# Keys read from environment variables; never hardcoded
from decimal import Decimal
RAZORPAY_KEY_ID = os.getenv('RAZORPAY_KEY_ID', '')
RAZORPAY_KEY_SECRET = os.getenv('RAZORPAY_KEY_SECRET', '')
RAZORPAY_WEBHOOK_SECRET = os.getenv('RAZORPAY_WEBHOOK_SECRET', '')
RAZORPAY_CURRENCY = 'INR'
RAZORPAY_MOCK_MODE = os.getenv('RAZORPAY_MOCK_MODE', 'False').strip().lower() in ('true', '1', 'yes')
RAZORPAY_ROUTE_ENABLED = os.getenv('RAZORPAY_ROUTE_ENABLED', 'False').strip().lower() in ('true', '1', 'yes')

# Platform commission percentage per order (default 15%)
PLATFORM_COMMISSION_PERCENT = Decimal(os.getenv('PLATFORM_COMMISSION_PERCENT', '15'))

# ─── WhatsApp Alerts (Mock Sender Only) ───────────────────────────────────────
WHATSAPP_PROVIDER = os.getenv('WHATSAPP_PROVIDER', 'mock').strip().lower()
WHATSAPP_API_KEY = os.getenv('WHATSAPP_API_KEY', '')


"""Flask application factory and configuration."""

import os
import secrets

from dotenv import load_dotenv
from flask import Flask

import console_utf8  # noqa: F401  (configures stdout encoding on import)


load_dotenv()


def _cors_origins():
    """Allowed browser origins, from CORS_ORIGINS (comma-separated)."""
    raw = os.getenv('CORS_ORIGINS', 'http://localhost:3000')
    return [origin.strip() for origin in raw.split(',') if origin.strip()]


def create_app():
    """Build the Flask app.

    CORS is deliberately NOT configured here: `app.py` installs a single,
    origin-restricted policy. Registering a permissive `CORS(app)` here as
    well would shadow it, because the first registered policy wins.
    """
    app = Flask(__name__)

    secret_key = os.getenv('SECRET_KEY')
    if not secret_key:
        # Ephemeral key so dev still works, but sessions die on restart.
        secret_key = secrets.token_hex(32)
        print(
            '⚠️  SECRET_KEY not set — generated a temporary one.\n'
            '   Set SECRET_KEY in backend/.env for stable sessions.',
            flush=True,
        )
    app.config['SECRET_KEY'] = secret_key

    # Reject oversized uploads before they reach a handler.
    max_upload_mb = float(os.getenv('MAX_UPLOAD_MB', '10'))
    app.config['MAX_CONTENT_LENGTH'] = int(max_upload_mb * 1024 * 1024)

    app.config['CORS_ORIGINS'] = _cors_origins()
    app.config['DEBUG'] = os.getenv('FLASK_DEBUG', '0') == '1'

    return app

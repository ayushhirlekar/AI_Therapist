"""Supabase access-token verification.

Tokens are verified locally against the project's JWKS endpoint, which is what
Supabase recommends now that projects sign with asymmetric keys. The legacy
HS256 shared secret is deliberately not supported: Supabase discourages it,
and a backend wired to it breaks the moment signing keys are rotated.

    https://<project>.supabase.co/auth/v1/.well-known/jwks.json

The key set is cached briefly (Supabase's own edge caches it for ~10 minutes)
and refetched once if a token arrives with an unknown `kid`, so a key rotation
heals without a restart.
"""

import os
import threading
import time
from functools import wraps

import jwt
from flask import g, jsonify, request
from jwt import PyJWKClient

import console_utf8  # noqa: F401  (UTF-8 console on Windows)

JWKS_CACHE_SECONDS = 600  # matches Supabase's own edge cache

# Only these ever appear on Supabase access tokens. Listing them explicitly
# stops a forged token from choosing its own algorithm — including "none".
ALLOWED_ALGORITHMS = ['ES256', 'RS256']


class AuthError(Exception):
    """Raised when a token is missing, malformed, expired or untrusted."""

    def __init__(self, message, status=401):
        super().__init__(message)
        self.message = message
        self.status = status


def supabase_url():
    return (os.getenv('SUPABASE_URL') or '').rstrip('/')


def is_configured():
    return bool(supabase_url())


def jwks_url():
    return f'{supabase_url()}/auth/v1/.well-known/jwks.json'


def issuer():
    return f'{supabase_url()}/auth/v1'


class _JwksCache:
    """Thread-safe PyJWKClient wrapper with a short TTL and forced refresh."""

    def __init__(self):
        self._client = None
        self._fetched_at = 0.0
        self._lock = threading.Lock()

    def client(self, force_refresh=False):
        with self._lock:
            stale = (time.time() - self._fetched_at) > JWKS_CACHE_SECONDS
            if self._client is None or stale or force_refresh:
                # PyJWKClient keeps its own small cache; we control the outer
                # TTL so a rotated key is picked up promptly.
                self._client = PyJWKClient(jwks_url(), cache_keys=True, max_cached_keys=8)
                self._fetched_at = time.time()
            return self._client

    def reset(self):
        with self._lock:
            self._client = None
            self._fetched_at = 0.0


_jwks = _JwksCache()


def prime_jwks():
    """Fetch the signing keys now, so the first real token does not wait.

    Constructing PyJWKClient does no network work -- the fetch happens on the
    first key lookup, which would otherwise land inside someone's first
    request.
    """
    _jwks.client().get_signing_keys()


def reset_jwks_cache():
    """Used by tests, and after a deliberate key rotation."""
    _jwks.reset()


def _signing_key(token):
    """Resolve the signing key for `token`, refetching once on an unknown kid."""
    try:
        return _jwks.client().get_signing_key_from_jwt(token).key
    except jwt.exceptions.PyJWKClientError:
        # Likely a freshly rotated key that is not in our cached set yet.
        try:
            return _jwks.client(force_refresh=True).get_signing_key_from_jwt(token).key
        except Exception as exc:
            raise AuthError(f'Could not resolve the token signing key: {exc}') from exc
    except Exception as exc:
        raise AuthError(f'Could not reach the key server: {exc}', status=503) from exc


def verify_token(token):
    """Verify a Supabase access token and return its claims.

    Raises AuthError on anything untrusted.
    """
    if not token:
        raise AuthError('No access token provided')
    if not is_configured():
        raise AuthError('Authentication is not configured on this server', status=503)

    key = _signing_key(token)

    try:
        claims = jwt.decode(
            token,
            key,
            algorithms=ALLOWED_ALGORITHMS,
            issuer=issuer(),
            # Supabase sets aud to "authenticated" for a signed-in user.
            audience='authenticated',
            options={'require': ['exp', 'sub', 'iss']},
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthError('Your session has expired, please sign in again') from exc
    except jwt.InvalidAudienceError as exc:
        raise AuthError('Token audience is not accepted') from exc
    except jwt.InvalidIssuerError as exc:
        raise AuthError('Token was not issued by this project') from exc
    except jwt.InvalidTokenError as exc:
        raise AuthError(f'Invalid token: {exc}') from exc

    if not claims.get('sub'):
        raise AuthError('Token carries no subject')

    # An anon-key token is not a signed-in user.
    if claims.get('role') not in ('authenticated', 'service_role'):
        raise AuthError('Token does not belong to a signed-in user')

    return claims


def bearer_token():
    """Pull the token out of the Authorization header, if present."""
    header = request.headers.get('Authorization', '')
    if not header.lower().startswith('bearer '):
        return None
    return header[7:].strip() or None


def current_user():
    """The verified user for this request, or None."""
    return getattr(g, 'user', None)


def require_user(view):
    """Reject the request unless it carries a valid Supabase access token.

    On success, `g.user` holds {'id', 'email', 'token'} and `g.access_token`
    is the raw token, which the data layer forwards to Supabase so Row Level
    Security applies to every query.
    """

    @wraps(view)
    def wrapper(*args, **kwargs):
        token = bearer_token()
        try:
            claims = verify_token(token)
        except AuthError as exc:
            return jsonify({
                'error': exc.message,
                'code': 'unauthenticated',
            }), exc.status

        g.user = {
            'id': claims['sub'],
            'email': claims.get('email'),
            'role': claims.get('role'),
        }
        g.access_token = token
        return view(*args, **kwargs)

    return wrapper

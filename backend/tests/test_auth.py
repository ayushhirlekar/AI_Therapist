"""Tests for Supabase token verification.

These are real cryptographic tests: an EC P-256 keypair is generated here, a
JWKS document is served from it, and tokens are signed with it. No Supabase
project and no network are involved, so the attack cases — expired, tampered,
wrong issuer, wrong algorithm — are all genuinely exercised.
"""

import json
import os
import sys
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import auth as auth_module  # noqa: E402

PROJECT_URL = 'https://testproject.supabase.co'
ISSUER = f'{PROJECT_URL}/auth/v1'
KID = 'test-key-1'


@pytest.fixture(scope='module')
def keypair():
    private = ec.generate_private_key(ec.SECP256R1())
    return private, private.public_key()


@pytest.fixture(scope='module')
def jwks(keypair):
    """A JWKS document containing only our test public key."""
    _, public = keypair
    jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(public))
    jwk.update({'kid': KID, 'use': 'sig', 'alg': 'ES256'})
    return {'keys': [jwk]}


@pytest.fixture(autouse=True)
def configure(monkeypatch, jwks):
    """Point auth.py at our fake project and serve the local JWKS."""
    monkeypatch.setenv('SUPABASE_URL', PROJECT_URL)
    auth_module.reset_jwks_cache()

    class FakeJWKClient:
        def __init__(self, *_args, **_kwargs):
            pass

        def get_signing_key_from_jwt(self, token):
            header = jwt.get_unverified_header(token)
            for key in jwks['keys']:
                if key['kid'] == header.get('kid'):
                    return jwt.PyJWK(key, algorithm='ES256')
            raise jwt.exceptions.PyJWKClientError('kid not found')

    monkeypatch.setattr(auth_module, 'PyJWKClient', FakeJWKClient)
    yield
    auth_module.reset_jwks_cache()


def make_token(keypair, **overrides):
    private, _ = keypair
    now = int(time.time())
    claims = {
        'iss': ISSUER,
        'sub': '11111111-2222-3333-4444-555555555555',
        'aud': 'authenticated',
        'role': 'authenticated',
        'email': 'someone@example.com',
        'iat': now,
        'exp': now + 3600,
    }
    claims.update(overrides)
    return jwt.encode(claims, private, algorithm='ES256', headers={'kid': KID})


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------

def test_valid_token_is_accepted(keypair):
    claims = auth_module.verify_token(make_token(keypair))
    assert claims['sub'] == '11111111-2222-3333-4444-555555555555'
    assert claims['email'] == 'someone@example.com'


def test_jwks_url_matches_supabase_format():
    assert auth_module.jwks_url() == f'{PROJECT_URL}/auth/v1/.well-known/jwks.json'


# ---------------------------------------------------------------------------
# Rejections
# ---------------------------------------------------------------------------

def test_expired_token_is_rejected(keypair):
    token = make_token(keypair, exp=int(time.time()) - 60)
    with pytest.raises(auth_module.AuthError, match='expired'):
        auth_module.verify_token(token)


def test_tampered_payload_is_rejected(keypair):
    token = make_token(keypair)
    head, payload, signature = token.split('.')
    # Flip a character in the payload; the signature no longer matches.
    broken = payload[:-2] + ('A' if payload[-2] != 'A' else 'B') + payload[-1]
    with pytest.raises(auth_module.AuthError):
        auth_module.verify_token(f'{head}.{broken}.{signature}')


def test_token_from_another_project_is_rejected(keypair):
    token = make_token(keypair, iss='https://evil.supabase.co/auth/v1')
    with pytest.raises(auth_module.AuthError, match='not issued by this project'):
        auth_module.verify_token(token)


def test_token_signed_by_a_different_key_is_rejected():
    """A correctly-formed token from a keypair we do not trust."""
    attacker = ec.generate_private_key(ec.SECP256R1())
    now = int(time.time())
    token = jwt.encode(
        {'iss': ISSUER, 'sub': 'abc', 'aud': 'authenticated',
         'role': 'authenticated', 'exp': now + 3600},
        attacker,
        algorithm='ES256',
        headers={'kid': KID},
    )
    with pytest.raises(auth_module.AuthError):
        auth_module.verify_token(token)


def test_alg_none_is_rejected():
    """The classic JWT downgrade: an unsigned token claiming alg=none."""
    token = jwt.encode(
        {'iss': ISSUER, 'sub': 'abc', 'aud': 'authenticated',
         'role': 'authenticated', 'exp': int(time.time()) + 3600},
        key='',
        algorithm='none',
        headers={'kid': KID},
    )
    with pytest.raises(auth_module.AuthError):
        auth_module.verify_token(token)


def test_hs256_token_signed_with_the_public_key_is_rejected(keypair):
    """Algorithm confusion: the attacker re-signs with HS256, using the
    project's *public* key as the HMAC secret.

    If the verifier does not pin the algorithm, it will happily validate this
    because the public key is, by definition, public. PyJWT refuses to build
    such a token, so it is forged by hand here — which is exactly what an
    attacker would do.
    """
    import base64
    import hashlib
    import hmac as hmac_mod

    from cryptography.hazmat.primitives import serialization

    _, public = keypair
    pem = public.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )

    def b64(raw):
        return base64.urlsafe_b64encode(raw).rstrip(b'=')

    header = b64(json.dumps({'alg': 'HS256', 'typ': 'JWT', 'kid': KID}).encode())
    payload = b64(json.dumps({
        'iss': ISSUER, 'sub': 'attacker', 'aud': 'authenticated',
        'role': 'authenticated', 'exp': int(time.time()) + 3600,
    }).encode())
    signing_input = header + b'.' + payload
    signature = b64(hmac_mod.new(pem, signing_input, hashlib.sha256).digest())
    forged = (signing_input + b'.' + signature).decode()

    with pytest.raises(auth_module.AuthError):
        auth_module.verify_token(forged)


def test_anon_key_token_is_not_a_user(keypair):
    token = make_token(keypair, role='anon')
    with pytest.raises(auth_module.AuthError, match='signed-in user'):
        auth_module.verify_token(token)


def test_token_without_subject_is_rejected(keypair):
    private, _ = keypair
    now = int(time.time())
    token = jwt.encode(
        {'iss': ISSUER, 'aud': 'authenticated', 'role': 'authenticated', 'exp': now + 3600},
        private,
        algorithm='ES256',
        headers={'kid': KID},
    )
    with pytest.raises(auth_module.AuthError):
        auth_module.verify_token(token)


def test_unknown_kid_is_rejected(keypair):
    private, _ = keypair
    now = int(time.time())
    token = jwt.encode(
        {'iss': ISSUER, 'sub': 'abc', 'aud': 'authenticated',
         'role': 'authenticated', 'exp': now + 3600},
        private,
        algorithm='ES256',
        headers={'kid': 'some-other-key'},
    )
    with pytest.raises(auth_module.AuthError):
        auth_module.verify_token(token)


def test_missing_token_is_rejected():
    with pytest.raises(auth_module.AuthError, match='No access token'):
        auth_module.verify_token(None)


def test_unconfigured_server_reports_503(monkeypatch, keypair):
    monkeypatch.delenv('SUPABASE_URL', raising=False)
    with pytest.raises(auth_module.AuthError) as info:
        auth_module.verify_token(make_token(keypair))
    assert info.value.status == 503

"""Route-level authentication behaviour.

Runs the app with STORE_BACKEND=supabase so accounts are mandatory, and
checks what a request with no valid token can and cannot do.
"""

import importlib
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture()
def client(monkeypatch, tmp_path):
    from database import database as db

    monkeypatch.setattr(db, 'DATABASE_PATH', str(tmp_path / 'auth.db'))
    monkeypatch.setenv('STORE_BACKEND', 'supabase')
    monkeypatch.setenv('SUPABASE_URL', 'https://example.supabase.co')
    monkeypatch.setenv('SUPABASE_ANON_KEY', 'anon')
    monkeypatch.setenv('GROQ_API_KEY', 'unused')
    monkeypatch.setenv('SECRET_KEY', 'test')

    if 'app' in sys.modules:
        del sys.modules['app']
    module = importlib.import_module('app')
    module.app.config['TESTING'] = True
    module._rate_state.clear()
    yield module.app.test_client()

    monkeypatch.delenv('STORE_BACKEND', raising=False)
    if 'app' in sys.modules:
        del sys.modules['app']


PROTECTED = [
    ('get', '/sessions'),
    ('get', '/sessions/abc'),
    ('post', '/sessions/abc/end'),
    ('delete', '/sessions/abc'),
    ('delete', '/account/data'),
    ('get', '/me'),
]


@pytest.mark.parametrize('method,path', PROTECTED)
def test_protected_routes_reject_anonymous_requests(client, method, path):
    res = getattr(client, method)(path)
    assert res.status_code == 401
    assert res.get_json()['code'] == 'unauthenticated'


def test_garbage_token_is_rejected(client):
    res = client.get('/sessions', headers={'Authorization': 'Bearer not-a-jwt'})
    assert res.status_code in (401, 503)


def test_health_stays_public(client):
    res = client.get('/health')
    assert res.status_code == 200
    assert res.get_json()['auth']['required'] is True


def test_ordinary_chat_requires_an_account(client):
    res = client.post('/chat', json={'message': 'hello there'})
    assert res.status_code == 401


def test_crisis_resources_reach_a_signed_out_person(client):
    """Deliberate exception to the auth rule.

    Somebody in crisis must not hit a login wall. The endpoint can only ever
    return a fixed list of helplines, and it persists nothing without an
    account, so it leaks no data and grants no access.
    """
    res = client.post('/chat', json={'message': 'i want to kill myself'})
    body = res.get_json()

    assert res.status_code == 200
    assert body['crisis'] is True
    assert body['persisted'] is False
    assert body['session_id'] is None
    assert '988' in body['reply']


def test_input_validation_runs_before_auth(client):
    """A malformed request is a 400 whether or not you are signed in."""
    assert client.post('/chat', json={'message': '   '}).status_code == 400

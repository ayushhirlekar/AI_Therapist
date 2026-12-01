"""Malformed input must produce a 4xx, never a 500.

A 500 means an unhandled exception reached the top of the stack, which is
both an information leak and a sign the route trusted something it was handed.
Each case here was a real failure found by probing the live routes.
"""

import importlib
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class FakeAI:
    chat_model = 'fake-model'

    def generate_response(self, message, history=None, spoken=False):
        return f'echo: {message}', False

    def analyze_session_emotions(self, turns):
        return {'emotions': [], 'summary': None}


@pytest.fixture()
def server(monkeypatch, tmp_path):
    from database import database as db

    monkeypatch.setattr(db, 'DATABASE_PATH', str(tmp_path / 'validation.db'))
    monkeypatch.setenv('GROQ_API_KEY', 'test-key-not-used')
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    monkeypatch.setenv('STORE_BACKEND', 'sqlite')

    if 'app' in sys.modules:
        del sys.modules['app']
    module = importlib.import_module('app')

    module.ai_service = FakeAI()
    module.ai_error = None
    module.DEGRADED = False
    module.app.config['TESTING'] = True
    module._rate_state.clear()

    yield module
    module.drain_background()


@pytest.fixture()
def client(server):
    return server.app.test_client()


# ---------------------------------------------------------------------------
# /chat
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('message', [
    123,                    # reached .strip() and raised AttributeError
    12.5,
    True,
    ['a', 'list'],
    {'an': 'object'},
])
def test_non_string_message_is_rejected_not_crashed(client, message):
    res = client.post('/chat', json={'message': message})
    assert res.status_code == 400, (
        f'{type(message).__name__} message produced {res.status_code}'
    )
    assert 'string' in res.get_json()['error'].lower()


def test_numeric_session_id_does_not_reach_the_store(client):
    """JSON can carry a number here; the stores expect a string id."""
    res = client.post('/chat', json={'message': 'hello', 'session_id': 12345})
    assert res.status_code == 200
    # It must be ignored and a real id issued instead.
    assert isinstance(res.get_json()['session_id'], str)
    assert res.get_json()['session_id'] != '12345'


# ---------------------------------------------------------------------------
# /sessions pagination
# ---------------------------------------------------------------------------

def test_negative_limit_cannot_exceed_the_cap(client, server):
    """SQLite reads a negative LIMIT as "no limit".

    `min(limit, 500)` alone let ?limit=-1 return every row in the table.
    """
    # Each call omits session_id, so each gets its own session.
    for i in range(4):
        assert client.post('/chat', json={'message': f'seed {i}'}).status_code == 200
    server.drain_background()

    total = len(client.get('/sessions?limit=500').get_json()['sessions'])
    assert total == 4, f'expected 4 seeded sessions, got {total}'

    for bad in ('-1', '-999', '0'):
        got = client.get(f'/sessions?limit={bad}').get_json()['sessions']
        assert len(got) <= 1, (
            f'?limit={bad} returned {len(got)} rows; a negative or zero limit '
            'must clamp to 1, not fall back to every row'
        )


def test_negative_offset_is_clamped(client):
    client.post('/chat', json={'message': 'seed'})
    res = client.get('/sessions?offset=-10')
    assert res.status_code == 200


@pytest.mark.parametrize('value', ['abc', '1e9', '', 'null'])
def test_non_integer_pagination_is_a_400(client, value):
    res = client.get(f'/sessions?limit={value}')
    assert res.status_code == 400


def test_huge_limit_is_capped_not_rejected(client):
    res = client.get('/sessions?limit=99999999999999999999')
    assert res.status_code == 200


# ---------------------------------------------------------------------------
# /audio
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('name', [
    '../../.env',
    '..%2f..%2f.env',
    'response_%00.mp3',
    'x' * 300 + '.mp3',
])
def test_audio_never_escapes_its_directory(client, name):
    res = client.get('/audio/' + name)
    assert res.status_code in (400, 404), f'{name!r} returned {res.status_code}'

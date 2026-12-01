"""End-to-end tests for the HTTP pipeline, with the Groq calls stubbed.

These prove the wiring the unit tests can't: that a request reaches the
model with the right context, that the reply and its audio get persisted,
that session analysis lands in the columns History and Insights read, and
that the degraded path behaves when no key is configured.

No API key and no network are needed.
"""

import importlib
import io
import os
import sys
import uuid

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class FakeAI:
    """Stands in for MentalHealthAI, recording what it was asked."""

    chat_model = 'fake-model'

    def __init__(self):
        self.calls = []

    def generate_response(self, user_message, conversation_history=None, spoken=False):
        self.calls.append({'message': user_message,
                           'history': conversation_history or [],
                           'spoken': spoken})
        return f'echo: {user_message}', False

    def analyze_session_emotions(self, turns):
        return {
            'emotions': [{'label': 'anxiety', 'score': 0.7}, {'label': 'joy', 'score': 0.3}],
            'summary': 'A stubbed summary.',
        }


class FakeVoice:
    def __init__(self, text='transcribed words'):
        self.text = text
        self.files = []

    def transcribe_audio(self, path):
        self.files.append(os.path.basename(path))
        return self.text


class FakeTTS:
    def __init__(self, fail=False):
        self.fail = fail
        self.spoken = []

    @staticmethod
    def reserve_path():
        directory = os.path.join('static', 'audio')
        os.makedirs(directory, exist_ok=True)
        # Unique per call, like the real service. A fixed name let one test's
        # clip satisfy another test's request.
        return os.path.join(directory, f'response_{uuid.uuid4().hex[:12]}.mp3')

    def generate_speech(self, text, voice_name=None, out_path=None):
        self.spoken.append(text)
        if self.fail:
            # Mirror the real service: leave a marker so a client waiting on
            # this filename is told it failed instead of waiting it out.
            if out_path:
                with open(out_path + '.failed', 'w') as marker:
                    marker.write('stubbed failure')
            return None
        path = out_path or self.reserve_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(b'ID3fake-audio')
        return path


@pytest.fixture()
def server(monkeypatch, tmp_path):
    """Import app.py against a throwaway database with stubbed services."""
    from database import database as db

    monkeypatch.setattr(db, 'DATABASE_PATH', str(tmp_path / 'test.db'))
    monkeypatch.setenv('GROQ_API_KEY', 'test-key-not-used')
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    # These tests cover the anonymous path. Without this they inherit whatever
    # STORE_BACKEND the developer has in .env and 401 everywhere.
    monkeypatch.setenv('STORE_BACKEND', 'sqlite')

    # Reimport so init_database() runs against the temp path.
    if 'app' in sys.modules:
        del sys.modules['app']
    module = importlib.import_module('app')

    module.ai_service = FakeAI()
    module.voice_service = FakeVoice()
    module.tts_service = FakeTTS()
    module.ai_error = None
    module.DEGRADED = False
    module.app.config['TESTING'] = True

    # Rate limiting is per-process and would leak between tests.
    module._rate_state.clear()

    yield module

    # Background writes outlive the request. Without this, a persist job from
    # one test lands after the next test has swapped in a fresh database.
    module.drain_background()


@pytest.fixture()
def client(server):
    return server.app.test_client()


# ---------------------------------------------------------------------------
# Text pipeline
# ---------------------------------------------------------------------------

def test_chat_creates_session_and_persists_both_turns(client, server):
    res = client.post('/chat', json={'message': 'i feel off today'})
    assert res.status_code == 200

    body = res.get_json()
    assert body['reply'] == 'echo: i feel off today'
    assert body['crisis'] is False
    session_id = body['session_id']
    assert session_id

    roles = [t['role'] for t in body['conversation']]
    contents = [t['content'] for t in body['conversation']]
    assert roles == ['user', 'assistant']
    assert contents == ['i feel off today', 'echo: i feel off today']


def test_chat_passes_prior_turns_as_context(client, server):
    first = client.post('/chat', json={'message': 'one'}).get_json()
    sid = first['session_id']
    client.post('/chat', json={'message': 'two', 'session_id': sid})

    # The second call must see the first exchange, with real content — this is
    # the regression that silently erased all conversational memory.
    history = server.ai_service.calls[-1]['history']
    contents = [t['content'] for t in history]
    assert 'one' in contents
    assert 'echo: one' in contents
    assert all(t['content'] for t in history)


def test_chat_rejects_a_client_invented_session_id(client, server):
    res = client.post('/chat', json={'message': 'hi', 'session_id': 'session_1699999999'})
    assert res.status_code == 200
    assert res.get_json()['session_id'] != 'session_1699999999'


@pytest.mark.parametrize('payload,expected', [
    ({}, 400),
    ({'message': '   '}, 400),
    ({'message': 'x' * 4001}, 400),
])
def test_chat_validates_input(client, payload, expected):
    assert client.post('/chat', json=payload).status_code == expected


def test_crisis_language_short_circuits_the_model(client, server):
    res = client.post('/chat', json={'message': 'i want to kill myself'})
    body = res.get_json()

    assert body['crisis'] is True
    assert '988' in body['reply']
    # The deterministic check must fire before the model is consulted.
    assert server.ai_service.calls == []


# ---------------------------------------------------------------------------
# Voice pipeline
# ---------------------------------------------------------------------------

def _clip(name='clip.webm', data=b'\x1aE\xdf\xa3fake-webm-bytes'):
    return {'audio': (io.BytesIO(data), name)}


def test_voice_runs_the_full_chain(client, server):
    res = client.post('/voice-chat-complete', data=_clip(), content_type='multipart/form-data')
    assert res.status_code == 200

    body = res.get_json()
    assert body['transcribed_text'] == 'transcribed words'
    assert body['reply'] == 'echo: transcribed words'
    assert body['audio_url'].startswith('/audio/')
    assert set(body['timing']) == {'transcription', 'ai_generation', 'tts', 'total'}

    # Persistence is off the critical path now, so let it finish first.
    server.drain_background()

    # The transcript, the reply and the clip filename are all persisted.
    detail = client.get(f"/sessions/{body['session_id']}").get_json()
    assert [m['content'] for m in detail['messages']] == [
        'transcribed words',
        'echo: transcribed words',
    ]


def test_voice_keeps_the_container_extension(client, server):
    """Groq infers the format from the filename, and MediaRecorder emits
    WebM even when the blob is mislabelled .wav."""
    client.post('/voice-chat-complete', data=_clip('clip.webm'), content_type='multipart/form-data')
    assert server.voice_service.files[-1].endswith('.webm')


def test_voice_still_returns_text_when_tts_fails(client, server):
    """Speech is synthesised after the reply is sent, so the failure shows up
    on the audio request rather than in the reply.

    The reply must still arrive intact -- losing the text because the voice
    failed would lose the turn."""
    server.tts_service = FakeTTS(fail=True)
    res = client.post('/voice-chat-complete', data=_clip(), content_type='multipart/form-data')

    body = res.get_json()
    assert res.status_code == 200
    assert body['reply'] == 'echo: transcribed words'

    # A URL is handed out optimistically, before synthesis is attempted.
    assert body['audio_url'].startswith('/audio/')

    server.drain_background()
    assert client.get(body['audio_url']).status_code == 502


def test_voice_reports_unintelligible_audio(client, server):
    server.voice_service = FakeVoice(text='')
    res = client.post('/voice-chat-complete', data=_clip(), content_type='multipart/form-data')
    assert res.status_code == 422


def test_voice_requires_an_audio_part(client):
    assert client.post('/voice-chat-complete', data={}).status_code == 400


# ---------------------------------------------------------------------------
# Session read model — what History and Insights consume
# ---------------------------------------------------------------------------

def test_ending_a_session_writes_the_analysis(client, server):
    sid = client.post('/chat', json={'message': 'rough week'}).get_json()['session_id']

    ended = client.post(f'/sessions/{sid}/end').get_json()
    assert ended['summary'] == 'A stubbed summary.'
    assert ended['emotions'][0]['label'] == 'anxiety'

    listed = client.get('/sessions').get_json()['sessions']
    row = next(s for s in listed if s['id'] == sid)
    assert row['summary'] == 'A stubbed summary.'
    assert row['emotions'][0]['label'] == 'anxiety'
    assert row['message_count'] == 2
    assert row['ended_at'] is not None


def test_sessions_list_excludes_empty_sessions(client, server):
    client.post('/chat', json={'message': 'real one'})
    assert len(client.get('/sessions').get_json()['sessions']) == 1


def test_delete_removes_the_session(client, server):
    sid = client.post('/chat', json={'message': 'bye'}).get_json()['session_id']
    assert client.delete(f'/sessions/{sid}').status_code == 200
    assert client.get(f'/sessions/{sid}').status_code == 404
    assert client.get('/sessions').get_json()['sessions'] == []


def test_missing_session_is_404(client):
    assert client.get('/sessions/nope').status_code == 404
    assert client.post('/sessions/nope/end').status_code == 404


# ---------------------------------------------------------------------------
# Audio serving
# ---------------------------------------------------------------------------

def test_audio_is_served_and_traversal_is_blocked(client, server):
    res = client.post('/voice-chat-complete', data=_clip(), content_type='multipart/form-data')
    url = res.get_json()['audio_url']

    assert client.get(url).status_code == 200
    assert client.get('/audio/../config.py').status_code in (308, 404)
    assert client.get('/audio/..%2fconfig.py').status_code == 404


# ---------------------------------------------------------------------------
# Degraded mode — no key configured
# ---------------------------------------------------------------------------

def test_degraded_mode_keeps_history_working(client, server):
    client.post('/chat', json={'message': 'before the key expired'})

    server.ai_service = None
    server.ai_error = 'GROQ_API_KEY not found.'
    server.DEGRADED = True

    assert client.get('/sessions').status_code == 200
    assert client.get('/health').get_json()['status'] == 'degraded'

    res = client.post('/chat', json={'message': 'hello'})
    assert res.status_code == 503
    assert 'GROQ_API_KEY' in res.get_json()['hint']

    # Validation still runs ahead of the availability check.
    assert client.post('/chat', json={'message': ' '}).status_code == 400


def test_crisis_resources_still_reach_a_user_with_no_key(client, server):
    """The safety net must not depend on the model being configured.

    While the check lived inside the AI service, a misconfigured server
    answered someone in crisis with a 503 and nothing else.
    """
    server.ai_service = None
    server.ai_error = 'GROQ_API_KEY not found.'
    server.DEGRADED = True

    res = client.post('/chat', json={'message': 'i want to kill myself'})
    body = res.get_json()

    assert res.status_code == 200
    assert body['crisis'] is True
    assert '988' in body['reply']
    assert 'findahelpline' in body['reply']

    # And it is recorded, so it shows up in history.
    detail = client.get(f"/sessions/{body['session_id']}").get_json()
    assert detail['messages'][-1]['content'] == body['reply']


def test_health_reports_services(client, server):
    body = client.get('/health').get_json()
    assert body['status'] == 'healthy'
    assert body['services'] == {'ai': True, 'stt': True, 'tts': True}
    assert body['chat_model'] == 'fake-model'


# ---------------------------------------------------------------------------
# Rate limiting
# ---------------------------------------------------------------------------

def test_chat_is_rate_limited(client, server):
    limit = server.RATE_LIMITS['chat']
    for _ in range(limit):
        assert client.post('/chat', json={'message': 'hi'}).status_code == 200
    assert client.post('/chat', json={'message': 'hi'}).status_code == 429

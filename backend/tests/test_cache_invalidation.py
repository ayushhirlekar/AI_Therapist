"""The in-process voice cache must not outlive the data it caches.

A spoken turn keeps the transcript in memory so the model gets context without
a round-trip to the store. That cache is correctness-critical in two ways:

  * Deleted data must disappear from it. These are mental-health transcripts;
    "I deleted that conversation" has to mean the model stops seeing it.
  * A session id must stop being trusted once its row is gone, or the next
    turn writes against a session that no longer exists and is lost.
"""

import importlib
import io
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class FakeAI:
    chat_model = 'fake-model'

    def __init__(self):
        self.calls = []

    def generate_response(self, user_message, conversation_history=None, spoken=False):
        self.calls.append(list(conversation_history or []))
        return f'echo: {user_message}', False

    def analyze_session_emotions(self, turns):
        return {'emotions': [], 'summary': None}


class FakeVoice:
    """Each utterance is distinct, so a leaked one can be identified."""

    def __init__(self):
        self.n = 0

    def transcribe_audio(self, path):
        self.n += 1
        return f'private utterance {self.n}'


class FakeTTS:
    @staticmethod
    def reserve_path():
        directory = os.path.join('static', 'audio')
        os.makedirs(directory, exist_ok=True)
        return os.path.join(directory, 'response_cachetest.mp3')

    def generate_speech(self, text, voice_name=None, out_path=None):
        path = out_path or self.reserve_path()
        with open(path, 'wb') as f:
            f.write(b'ID3fake')
        return path


@pytest.fixture()
def server(monkeypatch, tmp_path):
    from database import database as db

    monkeypatch.setattr(db, 'DATABASE_PATH', str(tmp_path / 'cache.db'))
    monkeypatch.setenv('GROQ_API_KEY', 'test-key-not-used')
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    monkeypatch.setenv('STORE_BACKEND', 'sqlite')

    if 'app' in sys.modules:
        del sys.modules['app']
    module = importlib.import_module('app')

    module.ai_service = FakeAI()
    module.voice_service = FakeVoice()
    module.tts_service = FakeTTS()
    module.ai_error = None
    module.DEGRADED = False
    module.app.config['TESTING'] = True
    module._rate_state.clear()

    yield module
    module.drain_background()


@pytest.fixture()
def client(server):
    return server.app.test_client()


def _clip():
    return {'audio': (io.BytesIO(b'\x1aE\xdf\xa3fake-webm'), 'clip.webm')}


def _speak(client, session_id=None):
    data = _clip()
    if session_id:
        data['session_id'] = session_id
    return client.post('/voice-chat-complete', data=data,
                       content_type='multipart/form-data').get_json()


def test_deleting_a_session_drops_it_from_the_context_cache(client, server):
    """After a delete, the model must not be handed the old transcript."""
    first = _speak(client)
    session_id = first['session_id']
    server.drain_background()

    assert client.delete(f'/sessions/{session_id}').status_code == 200

    # Same id again. The row is gone, so this has to become a new session.
    server.ai_service.calls.clear()
    second = _speak(client, session_id)

    assert second['session_id'] != session_id, (
        'a deleted session id was reused, so turns would be written against '
        'a row that no longer exists'
    )

    context = server.ai_service.calls[-1]
    assert not any('private utterance 1' in turn['content'] for turn in context), (
        'the deleted conversation was still sent to the model as context'
    )


def test_deleted_session_turns_are_not_silently_lost(client, server):
    """The replacement session must actually hold the new turns."""
    first = _speak(client)
    server.drain_background()
    client.delete(f"/sessions/{first['session_id']}")

    second = _speak(client, first['session_id'])
    server.drain_background()

    detail = client.get(f"/sessions/{second['session_id']}")
    assert detail.status_code == 200
    contents = [m['content'] for m in detail.get_json()['messages']]
    assert 'private utterance 2' in contents
    assert 'echo: private utterance 2' in contents


def test_erasing_all_data_clears_the_cache(client, server):
    """DELETE /account/data is the strongest promise in the app."""
    first = _speak(client)
    server.drain_background()

    assert client.delete('/account/data').status_code == 200

    server.ai_service.calls.clear()
    second = _speak(client, first['session_id'])

    assert second['session_id'] != first['session_id']
    context = server.ai_service.calls[-1]
    assert not any('private utterance 1' in turn['content'] for turn in context), (
        'erased data was still reachable through the in-process cache'
    )


def test_history_shows_a_turn_once_persistence_settles(client, server):
    """Writes are off the request path, so History must still catch up."""
    body = _speak(client)
    server.drain_background()

    listed = client.get('/sessions').get_json()['sessions']
    assert [s['id'] for s in listed] == [body['session_id']]
    assert listed[0]['message_count'] == 2


def test_unknown_audio_name_is_refused_immediately(client, server):
    """/audio waits only for clips it promised.

    It holds the connection while synthesis finishes, so an arbitrary name
    must not be able to park a worker thread for the full timeout.
    """
    import time

    server.AUDIO_WAIT_SECONDS = 15
    started = time.time()
    res = client.get('/audio/response_neverpromised.mp3')
    elapsed = time.time() - started

    assert res.status_code == 404
    assert elapsed < 2, f'waited {elapsed:.1f}s for a name that was never reserved'


def test_ending_a_session_analyses_the_last_spoken_turn(client, server):
    """Ending right after speaking is the normal case.

    The emotion analysis reads the stored transcript, so the background
    writes have to land before it runs or the summary is computed from an
    incomplete conversation.
    """
    seen = {}

    def analyze(turns):
        seen['turns'] = [t['content'] for t in turns]
        return {'emotions': [{'label': 'calm', 'score': 1.0}], 'summary': 'ok'}

    server.ai_service.analyze_session_emotions = analyze

    body = _speak(client)                      # not drained on purpose
    res = client.post(f"/sessions/{body['session_id']}/end")
    assert res.status_code == 200

    assert 'private utterance 1' in seen['turns'], (
        'the analysis ran before the spoken turn was persisted'
    )
    assert 'echo: private utterance 1' in seen['turns']


def test_rate_limit_ignores_a_spoofed_forwarded_header(client, server):
    """X-Forwarded-For must not hand out a fresh budget per request.

    With no proxy in front the header is attacker-controlled. Trusting it
    meant a client could send a different value each time and never be
    limited at all.
    """
    limit = server.RATE_LIMITS['chat']

    for i in range(limit):
        res = client.post('/chat', json={'message': 'hi'},
                          headers={'X-Forwarded-For': f'10.0.0.{i}'})
        assert res.status_code == 200, f'request {i} was rejected early'

    blocked = client.post('/chat', json={'message': 'hi'},
                          headers={'X-Forwarded-For': '10.0.0.254'})
    assert blocked.status_code == 429, (
        'a new X-Forwarded-For value bypassed the rate limit'
    )


def test_audio_streams_while_it_is_still_being_written(client, server):
    """A clip is served as it is synthesised, not after.

    Edge delivers its first audio about 0.7s in but does not finish for 1-3s.
    Waiting for the finished file put that whole gap between the person
    stopping and hearing anything.
    """
    import os
    import threading
    import time

    name = 'response_streamtest.mp3'
    target = os.path.join(server.AUDIO_DIR, name)
    partial = target + '.part'
    os.makedirs(server.AUDIO_DIR, exist_ok=True)
    for path in (target, partial):
        if os.path.exists(path):
            os.remove(path)

    # Mark it reserved, exactly as the voice route does.
    server._reserved_audio.append(name)

    head, tail = b'ID3' + b'a' * 2000, b'b' * 2000

    def synthesise():
        with open(partial, 'wb') as handle:
            handle.write(head)
            handle.flush()
            time.sleep(0.4)        # still "synthesising"
            handle.write(tail)
            handle.flush()
        os.replace(partial, target)

    writer = threading.Thread(target=synthesise)
    writer.start()
    time.sleep(0.1)                # first bytes exist, file is not finished
    assert not os.path.exists(target), 'precondition: synthesis not finished'

    res = client.get('/audio/' + name)
    assert res.status_code == 200
    body = res.get_data()
    writer.join()

    assert body == head + tail, (
        f'streamed {len(body)} bytes, expected {len(head + tail)} -- the '
        'stream must keep sending until synthesis completes'
    )


def test_audio_reports_a_failed_synthesis(client, server):
    """A failure that is already known still gets a real error status."""
    import os

    name = 'response_failedtest.mp3'
    os.makedirs(server.AUDIO_DIR, exist_ok=True)
    marker = os.path.join(server.AUDIO_DIR, name + '.failed')
    with open(marker, 'w') as handle:
        handle.write('stubbed failure')
    server._reserved_audio.append(name)
    try:
        assert client.get('/audio/' + name).status_code == 502
    finally:
        os.remove(marker)


def test_ending_a_session_starts_a_new_one_next_time(client, server):
    """A closed conversation must not keep growing.

    Ending a session summarises and analyses it. Appending later turns left
    history showing an ended conversation that still grew, with an analysis
    that no longer described it. Both the client clearing its id and the
    store refusing to reuse a closed session guard this; here we check the
    server half, by sending the old id back deliberately.
    """
    first = _speak(client)
    session_id = first['session_id']
    server.drain_background()

    assert client.post(f'/sessions/{session_id}/end').status_code == 200

    # The client would have dropped this id; an older build sent it anyway.
    second = _speak(client, session_id)
    server.drain_background()

    assert second['session_id'] != session_id, (
        'a new turn was appended to a session that had already been ended'
    )

    closed = client.get(f'/sessions/{session_id}').get_json()
    assert len(closed['messages']) == 2, (
        'the ended session gained turns after it was closed'
    )


def test_an_open_session_is_still_reused(client, server):
    """The guard must not break ordinary multi-turn conversation."""
    first = _speak(client)
    second = _speak(client, first['session_id'])
    assert second['session_id'] == first['session_id']

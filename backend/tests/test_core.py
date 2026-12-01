"""Tests for the pieces that were silently broken before.

These need no API key: the database layer is real, and the context builder
and crisis check are pure functions.
"""

import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import database as db  # noqa: E402
from store import SqliteStore  # noqa: E402
from services.ai_service import (  # noqa: E402
    CONTEXT_TURNS,
    MentalHealthAI,
    _clean_emotions,
    check_crisis,
)


@pytest.fixture()
def temp_db(monkeypatch):
    """A throwaway database, returned as a SqliteStore for one user."""
    directory = tempfile.mkdtemp()
    path = os.path.join(directory, 'test.db')
    monkeypatch.setattr(db, 'DATABASE_PATH', path)
    db.init_database()
    store = SqliteStore('user-a')
    store.init_database = db.init_database
    yield store


# ---------------------------------------------------------------------------
# Conversation memory
# ---------------------------------------------------------------------------

def test_context_uses_content_not_message():
    """The regression that erased all memory.

    Rows from `get_session_turns` carry `content`; the builder used to read a
    `message` key that never existed, so every past turn became ''.
    """
    history = [
        {'role': 'user', 'content': 'i feel anxious'},
        {'role': 'assistant', 'content': 'tell me more'},
    ]
    messages = MentalHealthAI._build_context(history)

    assert len(messages) == 2
    assert messages[0] == {'role': 'user', 'content': 'i feel anxious'}
    assert messages[1] == {'role': 'assistant', 'content': 'tell me more'}
    assert all(m['content'] for m in messages)


def test_context_drops_the_duplicated_current_message():
    """The current turn is saved before history is read, so it must not be
    replayed and then appended again."""
    history = [
        {'role': 'user', 'content': 'older thing'},
        {'role': 'assistant', 'content': 'a reply'},
        {'role': 'user', 'content': 'the new message'},
    ]
    messages = MentalHealthAI._build_context(
        history, exclude_last_user_message='the new message'
    )
    assert [m['content'] for m in messages] == ['older thing', 'a reply']


def test_context_keeps_an_identical_earlier_message():
    """Only the trailing duplicate is removed, not a genuine repeat."""
    history = [
        {'role': 'user', 'content': 'same'},
        {'role': 'assistant', 'content': 'ok'},
        {'role': 'user', 'content': 'same'},
    ]
    messages = MentalHealthAI._build_context(history, exclude_last_user_message='same')
    assert [m['content'] for m in messages] == ['same', 'ok']


def test_context_is_capped():
    history = [
        {'role': 'user' if i % 2 == 0 else 'assistant', 'content': f'turn {i}'}
        for i in range(40)
    ]
    assert len(MentalHealthAI._build_context(history)) == CONTEXT_TURNS


def test_context_skips_empty_and_unknown_roles():
    history = [
        {'role': 'user', 'content': ''},
        {'role': 'system', 'content': 'ignore me'},
        {'role': 'assistant', 'content': 'kept'},
    ]
    assert MentalHealthAI._build_context(history) == [
        {'role': 'assistant', 'content': 'kept'}
    ]


# ---------------------------------------------------------------------------
# Crisis detection
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('text', [
    'i want to kill myself',
    'I have been thinking about suicide',
    "i don't want to be here anymore",
    'sometimes i just want to die',
    'i have been cutting myself again',
    'I wish I were dead',
])
def test_crisis_language_is_detected(text):
    assert check_crisis(text) is True


@pytest.mark.parametrize('text', [
    'i am so stressed about exams',
    'this deadline is killing me',
    'i died laughing at that meme',
    'my phone battery is dead',
    '',
])
def test_ordinary_language_is_not_flagged(text):
    assert check_crisis(text) is False


def test_detection_errs_toward_over_triggering():
    """A bare mention of the word trips the check, even in a compound like
    "suicide-mission".

    This is deliberate. In a mental-health app the two failure modes are not
    symmetric: showing crisis resources to someone discussing a film is a
    minor annoyance, while missing a genuine signal is not recoverable. The
    check gates an extra resource message, never a refusal to talk, so the
    cost of a false positive stays low.
    """
    assert check_crisis('that movie was suicide-mission themed') is True


# ---------------------------------------------------------------------------
# Emotion payload hardening
# ---------------------------------------------------------------------------

def test_clean_emotions_filters_and_sorts():
    raw = [
        {'label': 'joy', 'score': 0.2},
        {'label': 'NOT_A_FEELING', 'score': 0.9},
        {'label': 'anxiety', 'score': 0.7},
        {'label': 'anger', 'score': 'oops'},
        'garbage',
    ]
    assert _clean_emotions(raw) == [
        {'label': 'anxiety', 'score': 0.7},
        {'label': 'joy', 'score': 0.2},
    ]


def test_clean_emotions_clamps_and_tolerates_junk():
    assert _clean_emotions([{'label': 'joy', 'score': 5}]) == [
        {'label': 'joy', 'score': 1.0}
    ]
    assert _clean_emotions(None) == []
    assert _clean_emotions('nope') == []


# ---------------------------------------------------------------------------
# Database layer
# ---------------------------------------------------------------------------

def test_turns_round_trip(temp_db):
    session_id = temp_db.create_session()
    temp_db.save_turn(session_id, 'user', 'hello')
    temp_db.save_turn(session_id, 'assistant', 'hi there')

    turns = temp_db.get_session_turns(session_id)
    assert [t['content'] for t in turns] == ['hello', 'hi there']
    assert [t['role'] for t in turns] == ['user', 'assistant']


def test_ensure_session_rejects_a_client_invented_id(temp_db):
    """The frontend used to send `session_<timestamp>`, producing turns whose
    parent session row never existed."""
    made_up = 'session_1699999999999'
    resolved = temp_db.ensure_session(made_up)

    assert resolved != made_up
    assert temp_db.session_exists(resolved)


def test_ensure_session_keeps_a_real_id(temp_db):
    real = temp_db.create_session()
    assert temp_db.ensure_session(real) == real


def test_end_session_stores_analysis(temp_db):
    session_id = temp_db.create_session()
    temp_db.save_turn(session_id, 'user', 'i am worried')
    emotions = [{'label': 'anxiety', 'score': 0.8}]

    temp_db.end_session(session_id, summary='A worried check-in.', emotions=emotions)
    session = temp_db.get_session(session_id)

    assert session['summary'] == 'A worried check-in.'
    assert session['emotions'] == emotions
    assert session['ended_at'] is not None


def test_list_sessions_omits_empty_ones(temp_db):
    with_turns = temp_db.create_session()
    temp_db.save_turn(with_turns, 'user', 'something')
    temp_db.create_session()  # abandoned, no turns

    listed = temp_db.list_sessions()
    assert [s['id'] for s in listed] == [with_turns]
    assert listed[0]['message_count'] == 1


def test_delete_session_removes_turns(temp_db):
    session_id = temp_db.create_session()
    temp_db.save_turn(session_id, 'user', 'bye')

    assert temp_db.delete_session(session_id) is True
    assert temp_db.get_session(session_id) is None
    assert temp_db.delete_session(session_id) is False


def test_init_database_is_idempotent(temp_db):
    session_id = temp_db.create_session()
    temp_db.save_turn(session_id, 'user', 'kept')

    temp_db.init_database()  # as happens on every restart

    assert len(temp_db.get_session_turns(session_id)) == 1

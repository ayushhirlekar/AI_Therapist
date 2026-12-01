"""User isolation — the tests that matter most once there are accounts.

Every one of these asserts that one person cannot see, change or delete
another person's conversations. In the Supabase backend RLS enforces this at
the database; in the SQLite backend the store does it with a `user_id`
predicate on every statement. Both must behave identically, because the rest
of the app cannot tell them apart.
"""

import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import database as db  # noqa: E402
from store import SqliteStore  # noqa: E402

ALICE = 'alice-0000-0000-0000-000000000001'
BOB = 'bob-0000-0000-0000-000000000002'


@pytest.fixture()
def stores(monkeypatch):
    """Two users sharing one database file."""
    path = os.path.join(tempfile.mkdtemp(), 'isolation.db')
    monkeypatch.setattr(db, 'DATABASE_PATH', path)
    db.init_database()
    return SqliteStore(ALICE), SqliteStore(BOB)


@pytest.fixture()
def alice_session(stores):
    alice, _ = stores
    sid = alice.create_session()
    alice.save_turn(sid, 'user', 'something private')
    alice.save_turn(sid, 'assistant', 'a private reply')
    alice.end_session(sid, summary='Alice had a hard week.',
                      emotions=[{'label': 'sadness', 'score': 0.9}])
    return sid


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------

def test_a_user_only_lists_their_own_sessions(stores, alice_session):
    alice, bob = stores
    bob_sid = bob.create_session()
    bob.save_turn(bob_sid, 'user', 'bob writes too')

    assert [s['id'] for s in alice.list_sessions()] == [alice_session]
    assert [s['id'] for s in bob.list_sessions()] == [bob_sid]


def test_bob_cannot_open_alices_session(stores, alice_session):
    _, bob = stores
    assert bob.get_session(alice_session) is None


def test_bob_cannot_read_alices_turns(stores, alice_session):
    _, bob = stores
    assert bob.get_session_turns(alice_session) == []


def test_bob_does_not_see_alices_summary_or_emotions(stores, alice_session):
    alice, bob = stores
    assert alice.get_session(alice_session)['summary'] == 'Alice had a hard week.'
    assert bob.list_sessions() == []


# ---------------------------------------------------------------------------
# Writes
# ---------------------------------------------------------------------------

def test_bob_cannot_delete_alices_session(stores, alice_session):
    alice, bob = stores
    assert bob.delete_session(alice_session) is False
    assert alice.get_session(alice_session) is not None


def test_bob_cannot_end_alices_session(stores, alice_session):
    alice, bob = stores
    bob.end_session(alice_session, summary='tampered', emotions=[{'label': 'joy', 'score': 1}])

    session = alice.get_session(alice_session)
    assert session['summary'] == 'Alice had a hard week.'
    assert session['emotions'][0]['label'] == 'sadness'


def test_bob_cannot_adopt_alices_session_id(stores, alice_session):
    """ensure_session must not hand Bob a session that is not his."""
    _, bob = stores
    resolved = bob.ensure_session(alice_session)
    assert resolved != alice_session
    assert bob.get_session(resolved) is not None


def test_delete_all_only_clears_the_caller(stores, alice_session):
    alice, bob = stores
    bob_sid = bob.create_session()
    bob.save_turn(bob_sid, 'user', 'keep me')

    assert bob.delete_all() == 1
    assert bob.list_sessions() == []
    assert len(alice.list_sessions()) == 1


# ---------------------------------------------------------------------------
# Anonymous backend behaviour
# ---------------------------------------------------------------------------

def test_anonymous_is_its_own_tenant(monkeypatch, stores, alice_session):
    anon = SqliteStore()
    assert anon.user_id == 'anonymous'
    assert anon.list_sessions() == []


def test_supabase_store_refuses_to_build_without_a_user():
    from store import SupabaseStore

    with pytest.raises(ValueError):
        SupabaseStore(None, 'token')
    with pytest.raises(ValueError):
        SupabaseStore('user', None)

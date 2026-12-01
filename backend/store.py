"""Storage layer — one interface, two backends.

`STORE_BACKEND` selects which:

    sqlite    (default) local file, no accounts; everything belongs to
              the pseudo-user "anonymous". This is what runs before Supabase
              keys exist, and what the offline tests use.

    supabase  Postgres behind PostgREST. Every call forwards the caller's
              access token, so Row Level Security enforces ownership at the
              database. The service-role key is never used on a request path:
              if an application-level filter is ever forgotten, RLS is still
              the backstop.

Both backends return the same dict shapes, so nothing above this module needs
to know which one is active.
"""

import hashlib
import json
import os
import threading
import uuid
from collections import OrderedDict, deque
from datetime import datetime, timezone

import console_utf8  # noqa: F401  (UTF-8 console on Windows)

ANONYMOUS = 'anonymous'


def backend_name():
    return (os.getenv('STORE_BACKEND') or 'sqlite').strip().lower()


def _loads(value):
    if not value:
        return None
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (ValueError, TypeError):
        return None


# =============================================================================
# SQLite
# =============================================================================

class SqliteStore:
    """Local-file backend. `access_token` is accepted and ignored."""

    def __init__(self, user_id=ANONYMOUS, access_token=None):
        self.user_id = user_id or ANONYMOUS

    # -- sessions ---------------------------------------------------------

    def create_session(self):
        from database.database import _db

        session_id = str(uuid.uuid4())
        with _db() as conn:
            conn.execute(
                'INSERT INTO sessions (id, user_id) VALUES (?, ?)',
                (session_id, self.user_id),
            )
        return session_id

    def session_exists(self, session_id):
        from database.database import _db

        if not session_id:
            return False
        with _db() as conn:
            row = conn.execute(
                'SELECT 1 FROM sessions WHERE id = ? AND user_id = ?',
                (session_id, self.user_id),
            ).fetchone()
        return row is not None

    def session_is_open(self, session_id):
        """True when the session exists and has not been closed."""
        from database.database import _db

        if not session_id:
            return False
        with _db() as conn:
            row = conn.execute(
                'SELECT ended_at FROM sessions WHERE id = ? AND user_id = ?',
                (session_id, self.user_id),
            ).fetchone()
        return row is not None and row['ended_at'] is None

    def ensure_session(self, session_id):
        """The session to write to, creating one when needed.

        An ended session is deliberately not reused. It has already been
        summarised and analysed, so appending to it would leave history
        showing a closed conversation that keeps growing, with an analysis
        that no longer matches it.
        """
        return session_id if self.session_is_open(session_id) else self.create_session()

    def end_session(self, session_id, summary=None, emotions=None):
        from database.database import _db

        with _db() as conn:
            conn.execute(
                '''UPDATE sessions
                      SET ended_at = CURRENT_TIMESTAMP,
                          session_summary = COALESCE(?, session_summary),
                          emotion_summary = COALESCE(?, emotion_summary)
                    WHERE id = ? AND user_id = ?''',
                (summary, json.dumps(emotions) if emotions is not None else None,
                 session_id, self.user_id),
            )

    def delete_session(self, session_id):
        from database.database import _db

        with _db() as conn:
            owned = conn.execute(
                'SELECT 1 FROM sessions WHERE id = ? AND user_id = ?',
                (session_id, self.user_id),
            ).fetchone()
            if not owned:
                return False
            conn.execute('DELETE FROM turns WHERE session_id = ?', (session_id,))
            conn.execute('DELETE FROM sessions WHERE id = ?', (session_id,))
        return True

    # -- turns ------------------------------------------------------------

    def save_turn(self, session_id, role, content, audio_path=None, emotion_labels=None):
        from database.database import _db

        with _db() as conn:
            conn.execute(
                '''INSERT INTO turns (session_id, role, content, audio_path, emotion_labels)
                   VALUES (?, ?, ?, ?, ?)''',
                (session_id, role, content, audio_path,
                 json.dumps(emotion_labels) if emotion_labels is not None else None),
            )

    def get_session_turns(self, session_id):
        from database.database import _db

        with _db() as conn:
            rows = conn.execute(
                '''SELECT t.role, t.content, t.timestamp, t.audio_path, t.emotion_labels
                     FROM turns t
                     JOIN sessions s ON s.id = t.session_id
                    WHERE t.session_id = ? AND s.user_id = ?
                    ORDER BY t.id ASC''',
                (session_id, self.user_id),
            ).fetchall()
        return [dict(r) for r in rows]

    # -- read models ------------------------------------------------------

    def list_sessions(self, limit=100, offset=0):
        from database.database import _db

        with _db() as conn:
            rows = conn.execute(
                '''SELECT s.id, s.started_at, s.ended_at, s.user_id,
                          s.session_summary, s.emotion_summary,
                          COUNT(t.id) AS message_count,
                          MAX(t.timestamp) AS last_message_at
                     FROM sessions s
                     JOIN turns t ON t.session_id = s.id
                    WHERE s.user_id = ?
                    GROUP BY s.id
                    ORDER BY COALESCE(s.ended_at, MAX(t.timestamp)) DESC
                    LIMIT ? OFFSET ?''',
                (self.user_id, limit, offset),
            ).fetchall()
        return [self._row(dict(r)) for r in rows]

    def get_session(self, session_id):
        from database.database import _db

        with _db() as conn:
            row = conn.execute(
                '''SELECT s.id, s.started_at, s.ended_at, s.user_id,
                          s.session_summary, s.emotion_summary,
                          COUNT(t.id) AS message_count,
                          MAX(t.timestamp) AS last_message_at
                     FROM sessions s
                     LEFT JOIN turns t ON t.session_id = s.id
                    WHERE s.id = ? AND s.user_id = ?
                    GROUP BY s.id''',
                (session_id, self.user_id),
            ).fetchone()
            if row is None:
                return None
            turns = conn.execute(
                '''SELECT role, content, timestamp, emotion_labels
                     FROM turns WHERE session_id = ? ORDER BY id ASC''',
                (session_id,),
            ).fetchall()

        session = self._row(dict(row))
        session['messages'] = [
            {
                'role': t['role'],
                'content': t['content'],
                'timestamp': t['timestamp'],
                'emotions': _loads(t['emotion_labels']) or [],
            }
            for t in turns
        ]
        return session

    def delete_all(self):
        from database.database import _db

        with _db() as conn:
            conn.execute(
                'DELETE FROM turns WHERE session_id IN '
                '(SELECT id FROM sessions WHERE user_id = ?)',
                (self.user_id,),
            )
            cur = conn.execute('DELETE FROM sessions WHERE user_id = ?', (self.user_id,))
            return cur.rowcount

    @staticmethod
    def _row(row):
        return {
            'id': row['id'],
            'started_at': row['started_at'],
            'ended_at': row['ended_at'],
            'last_message_at': row['last_message_at'],
            'user_id': row['user_id'],
            'summary': row['session_summary'],
            'emotions': _loads(row['emotion_summary']) or [],
            'message_count': row['message_count'] or 0,
        }


# =============================================================================
# Supabase
# =============================================================================

# ---------------------------------------------------------------------------
# Client reuse
#
# `create_client` builds a fresh httpx pool, which means a new TLS handshake
# on every request -- measured at ~3.4s cold and a tax on each call after.
#
# One shared client is NOT safe: `postgrest.auth(token)` mutates it, so two
# concurrent users would race and could run each other's queries. So clients
# are cached per access token instead: a signed-in person reuses one warm
# connection pool, and no client is ever shared between tokens.
# ---------------------------------------------------------------------------

_CLIENT_CACHE_MAX = 16
_client_cache = OrderedDict()   # token fingerprint -> client
_client_lock = threading.Lock()


def _fingerprint(token):
    """Key the cache without holding the raw token as a dict key."""
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def _client_for(access_token):
    key = _fingerprint(access_token)

    with _client_lock:
        client = _client_cache.get(key)
        if client is not None:
            _client_cache.move_to_end(key)
            return client

    url = os.getenv('SUPABASE_URL')
    anon_key = os.getenv('SUPABASE_ANON_KEY')
    if not url or not anon_key:
        raise RuntimeError(
            'SUPABASE_URL and SUPABASE_ANON_KEY must be set for '
            'STORE_BACKEND=supabase'
        )

    # Take a pre-built, already-connected client if one is waiting. Popping
    # under the lock is what guarantees no two tokens get the same one.
    with _client_lock:
        client = _spares.popleft() if _spares else None

    if client is None:
        from supabase import create_client

        # Built outside the lock: this does network setup and must not block
        # every other request while it happens.
        client = create_client(url, anon_key)

    # Forwarding the user's token is what makes RLS apply. Using the
    # service-role key here would silently bypass every policy.
    client.postgrest.auth(access_token)

    with _client_lock:
        existing = _client_cache.get(key)
        if existing is not None:
            # Another thread got there first; keep theirs so one token maps
            # to exactly one client.
            return existing
        _client_cache[key] = client
        _client_cache.move_to_end(key)
        while len(_client_cache) > _CLIENT_CACHE_MAX:
            _client_cache.popitem(last=False)

    _start_refill()
    return client


# Spare clients, built and TLS-warmed ahead of time.
#
# A new token costs ~1.0s to construct a client (pure Python, no network) and
# ~1.8s for its first TLS handshake. Priming DNS does not help, because the
# cost lives in the per-token client itself. Pre-building a couple of spares
# does: signing in then speaking takes one off the shelf instead of paying
# ~2.8s inside the first reply.
#
# A spare is popped under the lock before it is authenticated, so it can only
# ever belong to one token.

_SPARE_TARGET = 2
_spares = deque()
_refilling = False


def _build_client():
    """A client with its connection already established."""
    url = os.getenv('SUPABASE_URL')
    anon_key = os.getenv('SUPABASE_ANON_KEY')
    if not url or not anon_key:
        return None

    from supabase import create_client

    client = create_client(url, anon_key)
    try:
        # One trivial query completes the handshake. RLS denies it with the
        # anon key, which is fine -- the connection is what we wanted.
        client.table('sessions').select('id').limit(1).execute()
    except Exception:
        pass
    return client


def _refill_spares():
    """Top the pool back up, one client at a time, in the background."""
    global _refilling
    try:
        while True:
            with _client_lock:
                if len(_spares) >= _SPARE_TARGET:
                    return
            client = _build_client()
            if client is None:
                return
            with _client_lock:
                if len(_spares) >= _SPARE_TARGET:
                    return
                _spares.append(client)
    finally:
        with _client_lock:
            _refilling = False


def _start_refill():
    global _refilling
    with _client_lock:
        if _refilling or len(_spares) >= _SPARE_TARGET:
            return
        _refilling = True
    threading.Thread(target=_refill_spares, name='supabase-spares',
                     daemon=True).start()


def prime_connection():
    """Build the spare clients. Called once at startup."""
    if not os.getenv('SUPABASE_URL') or not os.getenv('SUPABASE_ANON_KEY'):
        return False
    _start_refill()
    return True


def reset_client_cache():
    """Drop every cached client and spare. For tests and config changes."""
    with _client_lock:
        _client_cache.clear()
        _spares.clear()


class SupabaseStore:
    """Postgres backend. Every query runs as the signed-in user."""

    def __init__(self, user_id, access_token):
        if not user_id:
            raise ValueError('SupabaseStore requires a user id')
        if not access_token:
            raise ValueError('SupabaseStore requires the caller access token')
        self.user_id = user_id
        self.access_token = access_token
        self._client = None

    @property
    def client(self):
        if self._client is None:
            self._client = _client_for(self.access_token)
        return self._client

    # -- sessions ---------------------------------------------------------

    def create_session(self):
        res = (
            self.client.table('sessions')
            .insert({'user_id': self.user_id})
            .execute()
        )
        return res.data[0]['id']

    def session_exists(self, session_id):
        if not session_id:
            return False
        try:
            res = (
                self.client.table('sessions')
                .select('id')
                .eq('id', session_id)
                .limit(1)
                .execute()
            )
        except Exception:
            # A malformed uuid is not an existing session.
            return False
        return bool(res.data)

    def session_is_open(self, session_id):
        """True when the session exists and has not been closed."""
        if not session_id:
            return False
        try:
            res = (
                self.client.table('sessions')
                .select('id, ended_at')
                .eq('id', session_id)
                .limit(1)
                .execute()
            )
        except Exception:
            return False
        rows = res.data or []
        return bool(rows) and rows[0].get('ended_at') is None

    def ensure_session(self, session_id):
        """The session to write to, creating one when needed.

        An ended session is deliberately not reused -- see the sqlite store
        for why.
        """
        return session_id if self.session_is_open(session_id) else self.create_session()

    def end_session(self, session_id, summary=None, emotions=None):
        patch = {'ended_at': datetime.now(timezone.utc).isoformat()}
        if summary is not None:
            patch['session_summary'] = summary
        if emotions is not None:
            patch['emotion_summary'] = emotions
        self.client.table('sessions').update(patch).eq('id', session_id).execute()

    def delete_session(self, session_id):
        res = (
            self.client.table('sessions')
            .delete()
            .eq('id', session_id)
            .execute()
        )
        return bool(res.data)

    # -- turns ------------------------------------------------------------

    def save_turn(self, session_id, role, content, audio_path=None, emotion_labels=None):
        self.client.table('turns').insert({
            'session_id': session_id,
            'user_id': self.user_id,
            'role': role,
            'content': content,
            'audio_path': audio_path,
            'emotion_labels': emotion_labels,
        }).execute()

    def get_session_turns(self, session_id):
        res = (
            self.client.table('turns')
            .select('role, content, created_at, audio_path, emotion_labels')
            .eq('session_id', session_id)
            .order('id')
            .execute()
        )
        return [
            {
                'role': r['role'],
                'content': r['content'],
                'timestamp': r['created_at'],
                'audio_path': r.get('audio_path'),
                'emotion_labels': r.get('emotion_labels'),
            }
            for r in (res.data or [])
        ]

    # -- read models ------------------------------------------------------

    def list_sessions(self, limit=100, offset=0):
        res = (
            self.client.table('session_overview')
            .select('*')
            .order('last_message_at', desc=True)
            .range(offset, offset + limit - 1)
            .execute()
        )
        return [self._row(r) for r in (res.data or [])]

    def get_session(self, session_id):
        res = (
            self.client.table('session_overview')
            .select('*')
            .eq('id', session_id)
            .limit(1)
            .execute()
        )
        if not res.data:
            return None

        session = self._row(res.data[0])
        session['messages'] = [
            {
                'role': t['role'],
                'content': t['content'],
                'timestamp': t['timestamp'],
                'emotions': t.get('emotion_labels') or [],
            }
            for t in self.get_session_turns(session_id)
        ]
        return session

    def delete_all(self):
        res = self.client.table('sessions').delete().eq('user_id', self.user_id).execute()
        return len(res.data or [])

    @staticmethod
    def _row(row):
        return {
            'id': row['id'],
            'started_at': row.get('started_at'),
            'ended_at': row.get('ended_at'),
            'last_message_at': row.get('last_message_at'),
            'user_id': row.get('user_id'),
            'summary': row.get('session_summary'),
            'emotions': row.get('emotion_summary') or [],
            'message_count': row.get('message_count') or 0,
        }


# =============================================================================

def get_store(user_id=None, access_token=None):
    """Build the configured store for this request."""
    if backend_name() == 'supabase':
        return SupabaseStore(user_id, access_token)
    return SqliteStore(user_id or ANONYMOUS)


def requires_auth():
    """True when the active backend cannot work without a signed-in user."""
    return backend_name() == 'supabase'

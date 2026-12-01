"""The Supabase client cache must never let one token's client serve another.

Clients are cached per access token because `create_client` costs a TLS
handshake (measured 2-7s) and a signed-in person should reuse a warm pool.

The danger in caching is sharing: `postgrest.auth(token)` mutates the client,
so a client reused across tokens would run one person's queries as another.
Row Level Security would then happily return the wrong rows, because as far as
Postgres is concerned the request really is authenticated as that user.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import store  # noqa: E402


class StubPostgrest:
    def __init__(self):
        self.token = None

    def auth(self, token):
        self.token = token


class StubClient:
    """Stands in for a Supabase client; records the token it was given."""

    def __init__(self, url, key):
        self.url = url
        self.key = key
        self.postgrest = StubPostgrest()


@pytest.fixture(autouse=True)
def supabase_env(monkeypatch):
    """Env set, and client construction stubbed.

    The real `create_client` opens connections, which made this file take 97
    seconds and depend on the network. The cache's behaviour is about object
    identity, so a stub tests it exactly as well.
    """
    monkeypatch.setenv('SUPABASE_URL', 'https://example.supabase.co')
    monkeypatch.setenv('SUPABASE_ANON_KEY', 'sb_publishable_testonly')

    import supabase
    monkeypatch.setattr(supabase, 'create_client', StubClient)

    store.reset_client_cache()
    yield
    store.reset_client_cache()


def test_same_token_reuses_one_client():
    """The whole point: a warm pool instead of a handshake per request."""
    first = store._client_for('token-alice')
    second = store._client_for('token-alice')
    assert first is second


def test_different_tokens_never_share_a_client():
    """The safety property. If this ever fails, users can read each other."""
    alice = store._client_for('token-alice')
    bob = store._client_for('token-bob')
    assert alice is not bob

    # And each client is authenticated as its own token, not the other's.
    assert alice.postgrest.token == 'token-alice'
    assert bob.postgrest.token == 'token-bob'


def test_two_stores_on_one_token_share_the_pool():
    """A store is built per request, so this is the common path."""
    a = store.SupabaseStore('user-1', 'token-alice')
    b = store.SupabaseStore('user-1', 'token-alice')
    assert a.client is b.client


def test_cache_is_bounded():
    """Tokens rotate roughly hourly; the cache must not grow forever."""
    for i in range(store._CLIENT_CACHE_MAX + 8):
        store._client_for(f'token-{i}')
    assert len(store._client_cache) <= store._CLIENT_CACHE_MAX


def test_eviction_drops_the_oldest_first():
    limit = store._CLIENT_CACHE_MAX
    oldest = store._client_for('token-oldest')
    for i in range(limit):
        store._client_for(f'token-filler-{i}')

    # 'token-oldest' should have been evicted, so asking again rebuilds it.
    assert store._client_for('token-oldest') is not oldest


def test_raises_a_clear_error_when_unconfigured(monkeypatch):
    monkeypatch.delenv('SUPABASE_URL', raising=False)
    store.reset_client_cache()
    with pytest.raises(RuntimeError, match='SUPABASE_URL'):
        store._client_for('token-alice')


# ---------------------------------------------------------------------------
# Pre-built spare clients
# ---------------------------------------------------------------------------

def test_a_spare_is_used_and_authenticated_with_the_caller_token():
    """The spare is built with the anon key, then claimed by one token."""
    spare = StubClient('https://example.supabase.co', 'anon')
    store._spares.append(spare)

    client = store._client_for('token-alice')

    assert client is spare
    assert client.postgrest.token == 'token-alice'
    # Consumed, not merely copied. The pool refills itself afterwards, so the
    # deque is not expected to be empty -- only to no longer hold this one.
    assert spare not in store._spares


def test_a_spare_is_never_handed_to_two_tokens():
    """The safety property for the pool.

    Two spares, two tokens: each must end up with its own client, still
    authenticated as itself.
    """
    store._spares.extend([
        StubClient('https://example.supabase.co', 'anon'),
        StubClient('https://example.supabase.co', 'anon'),
    ])

    alice = store._client_for('token-alice')
    bob = store._client_for('token-bob')

    assert alice is not bob
    assert alice.postgrest.token == 'token-alice'
    assert bob.postgrest.token == 'token-bob'


def test_an_empty_pool_falls_back_to_building_one():
    """Running out of spares must not fail, just cost the usual build."""
    assert not store._spares
    client = store._client_for('token-alice')
    assert client.postgrest.token == 'token-alice'


def test_reset_clears_spares_as_well_as_the_cache():
    store._spares.append(StubClient('https://example.supabase.co', 'anon'))
    store._client_for('token-alice')
    store._spares.append(StubClient('https://example.supabase.co', 'anon'))

    store.reset_client_cache()

    assert not store._spares
    assert not store._client_cache


def test_priming_is_a_no_op_when_unconfigured(monkeypatch):
    """A server with no Supabase keys must start without trying to connect."""
    monkeypatch.delenv('SUPABASE_URL', raising=False)
    monkeypatch.delenv('SUPABASE_ANON_KEY', raising=False)
    assert store.prime_connection() is False

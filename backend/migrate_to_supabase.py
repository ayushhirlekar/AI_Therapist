"""Copy local SQLite conversations into Supabase, owned by one account.

    python migrate_to_supabase.py --email you@example.com --dry-run
    python migrate_to_supabase.py --email you@example.com

Everything currently in the local database belongs to the pseudo-user
"anonymous", because it predates accounts. This assigns it all to one real
Supabase user.

Needs SUPABASE_SERVICE_ROLE_KEY, which bypasses Row Level Security — that is
the only way to write rows on another user's behalf. Never set that key on a
server that handles requests; set it, run this, then clear it.

The local database is never modified, so re-running is safe and the original
stays as a backup.
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import console_utf8  # noqa: F401

from dotenv import load_dotenv

load_dotenv()

PASS = '✅'
FAIL = '❌'
INFO = '→'


def fail(message):
    print(f'{FAIL} {message}', flush=True)
    raise SystemExit(1)


def admin_client():
    url = os.getenv('SUPABASE_URL')
    key = os.getenv('SUPABASE_SERVICE_ROLE_KEY')
    if not url:
        fail('SUPABASE_URL is not set.')
    if not key:
        fail('SUPABASE_SERVICE_ROLE_KEY is not set. It is required for migration '
             'and should be cleared again afterwards.')

    from supabase import create_client

    return create_client(url, key)


def find_user(client, email):
    """Resolve an email to a Supabase user id."""
    page = 1
    while True:
        res = client.auth.admin.list_users(page=page, per_page=200)
        users = res if isinstance(res, list) else getattr(res, 'users', []) or []
        if not users:
            return None
        for user in users:
            if (getattr(user, 'email', '') or '').lower() == email.lower():
                return getattr(user, 'id', None)
        page += 1
        if page > 25:  # 5,000 users is far past anything this script needs
            return None


def read_local():
    """Pull every anonymous session and its turns out of SQLite."""
    from database.database import _db, init_database

    init_database()
    with _db() as conn:
        sessions = [dict(r) for r in conn.execute(
            'SELECT * FROM sessions ORDER BY started_at ASC'
        ).fetchall()]
        turns_by_session = {}
        for session in sessions:
            rows = conn.execute(
                'SELECT * FROM turns WHERE session_id = ? ORDER BY id ASC',
                (session['id'],),
            ).fetchall()
            turns_by_session[session['id']] = [dict(r) for r in rows]
    return sessions, turns_by_session


def as_json(value):
    if value in (None, ''):
        return None
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (ValueError, TypeError):
        return None


def iso(value):
    """SQLite stores naive UTC strings; Postgres wants an offset."""
    if not value:
        return None
    text = str(value).replace(' ', 'T')
    return text if text.endswith('Z') or '+' in text[10:] else f'{text}Z'


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--email', required=True,
                        help='Email of the Supabase account to own the data.')
    parser.add_argument('--dry-run', action='store_true',
                        help='Report what would be copied, write nothing.')
    args = parser.parse_args()

    sessions, turns_by_session = read_local()
    total_turns = sum(len(t) for t in turns_by_session.values())

    print(f'\nLocal database: {len(sessions)} session(s), {total_turns} turn(s)', flush=True)
    if not sessions:
        print(f'{PASS} Nothing to migrate.\n')
        return 0

    client = admin_client()
    user_id = find_user(client, args.email)
    if not user_id:
        fail(f'No Supabase user found for {args.email}. '
             'Sign up in the app first, then re-run.')
    print(f'{INFO} Target account: {args.email} ({user_id})', flush=True)

    if args.dry_run:
        for session in sessions:
            count = len(turns_by_session[session['id']])
            print(f'   would copy session {session["id"][:8]}… with {count} turn(s)')
        print(f'\n{PASS} Dry run only — nothing was written.\n')
        return 0

    copied_sessions = 0
    copied_turns = 0

    for session in sessions:
        payload = {
            'user_id': user_id,
            'started_at': iso(session.get('started_at')),
            'ended_at': iso(session.get('ended_at')),
            'session_summary': session.get('session_summary'),
            'emotion_summary': as_json(session.get('emotion_summary')),
        }
        payload = {k: v for k, v in payload.items() if v is not None}

        try:
            inserted = client.table('sessions').insert(payload).execute()
            new_id = inserted.data[0]['id']
        except Exception as exc:
            print(f'{FAIL} session {session["id"][:8]}… failed: {exc}', flush=True)
            continue

        rows = [
            {
                'session_id': new_id,
                'user_id': user_id,
                'role': turn['role'],
                'content': turn['content'],
                'audio_path': turn.get('audio_path'),
                'emotion_labels': as_json(turn.get('emotion_labels')),
                'created_at': iso(turn.get('timestamp')),
            }
            for turn in turns_by_session[session['id']]
        ]
        if rows:
            try:
                client.table('turns').insert(rows).execute()
                copied_turns += len(rows)
            except Exception as exc:
                print(f'{FAIL} turns for {session["id"][:8]}… failed: {exc}', flush=True)
                continue

        copied_sessions += 1
        print(f'   copied {session["id"][:8]}… -> {new_id[:8]}… ({len(rows)} turns)', flush=True)

    # Reconciliation: say plainly whether everything made it.
    print('\n' + '=' * 54)
    print(f'sessions: {copied_sessions}/{len(sessions)}   turns: {copied_turns}/{total_turns}')
    if copied_sessions == len(sessions) and copied_turns == total_turns:
        print(f'{PASS} Migration complete. The local database is untouched; keep it as a backup.')
        print('   Now set STORE_BACKEND=supabase and clear SUPABASE_SERVICE_ROLE_KEY.\n')
        return 0

    print(f'{FAIL} Some rows did not copy. The local database is unchanged — '
          'fix the errors above and re-run.\n')
    return 1


if __name__ == '__main__':
    raise SystemExit(main())

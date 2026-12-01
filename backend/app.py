"""Zenith / NEO — Flask API for the AI therapy companion.

Endpoints
    GET  /health                  liveness + service readiness
    GET  /                        API description
    POST /chat                    text conversation
    POST /voice-chat-complete     audio in -> transcript + reply + audio out
    GET  /audio/<filename>        serve a generated clip
    GET  /sessions                session list for History/Insights
    GET  /sessions/<id>           one transcript
    POST /sessions/<id>/end       close a session and analyse it
    DELETE /sessions/<id>         delete a session
"""

import os
import tempfile
import threading
import time
import traceback
import uuid
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from functools import wraps

from flask import Response, g, jsonify, request, send_from_directory
from flask_cors import CORS
from flask_socketio import SocketIO, emit
from werkzeug.exceptions import HTTPException, RequestEntityTooLarge

from error_log import get_logger

import auth as auth_module
import store as store_module
from auth import AuthError
from config import create_app
from database.database import init_database
from services.ai_service import CRISIS_RESOURCES, CRISIS_SPOKEN, check_crisis, get_ai_service
from services.tts_service import TTSService
from services.voice_service import VoiceService

app = create_app()

CORS(app, origins=app.config['CORS_ORIGINS'])
socketio = SocketIO(
    app,
    cors_allowed_origins=app.config['CORS_ORIGINS'],
    async_mode='threading',
)

AUDIO_DIR = os.path.abspath(os.path.join(os.getcwd(), 'static', 'audio'))

# How long /audio waits for a clip still being synthesised.
AUDIO_WAIT_SECONDS = 15

print('🚀 Starting Zenith...', flush=True)

# The database must exist before the first request, not only when
# database.py is run as a script.
init_database()

# Services are built once at startup, not per request.
#
# A missing GROQ_API_KEY used to abort startup entirely, which also took down
# the endpoints that need no API at all (health, session history). Instead the
# server starts, reports what is unavailable, and the endpoints that do need a
# model return 503 with an actionable message.
def _try_init(label, factory):
    try:
        return factory(), None
    except Exception as exc:
        print(f'⚠️  {label} unavailable: {exc}', flush=True)
        return None, str(exc)


ai_service, ai_error = _try_init('AI service', get_ai_service)
voice_service, voice_error = _try_init('Speech-to-text', VoiceService)
tts_service, tts_error = _try_init('Text-to-speech', TTSService)

DEGRADED = ai_service is None


def _warm_up():
    """Pay the cold-start costs before the first person does.

    The first authenticated request measured ~5.4s against ~1.1s for every
    one after it: DNS and a TLS handshake to Supabase, plus the one-off JWKS
    fetch for token verification. None of that depends on who is calling, so
    it can happen at startup instead of in someone's first reply.

    Runs in a thread and swallows everything -- a server that cannot reach
    Supabase yet must still start, and these endpoints report their own
    errors when actually used.
    """
    if not store_module.requires_auth():
        return

    try:
        auth_module.prime_jwks()
    except Exception as exc:
        print(f'⚠️  Could not prefetch signing keys: {exc}', flush=True)

    try:
        store_module.prime_connection()
    except Exception as exc:
        print(f'⚠️  Could not warm the Supabase connection: {exc}', flush=True)


threading.Thread(target=_warm_up, name='warmup', daemon=True).start()

if DEGRADED:
    print(
        '\n' + '=' * 60 + '\n'
        '⚠️  RUNNING IN DEGRADED MODE — no conversation model.\n'
        '   Session history and the UI work; /chat and /voice-chat-complete\n'
        '   will return 503 until GROQ_API_KEY is set in backend/.env.\n'
        + '=' * 60,
        flush=True,
    )


def _service_unavailable(what, detail):
    return jsonify({
        'error': f'{what} is not configured on the server',
        'detail': detail,
        'hint': 'Copy backend/.env.example to backend/.env and set GROQ_API_KEY',
    }), 503

# Real-time session bookkeeping. In-process only: fine for a single worker,
# and intentionally not the source of truth — SQLite is.
active_sessions = {}
_sessions_lock = threading.Lock()


# ---------------------------------------------------------------------------
# Voice turn fast path
#
# A spoken turn previously made four sequential round-trips to the store
# (ensure_session, save user turn, re-read the transcript, save reply) and
# every one of them sat between the person finishing their sentence and
# hearing an answer. Against Supabase that measured ~4.5s of the ~10.6s total.
#
# So: remember the conversation in-process and write to the store off the
# critical path. The store stays the source of truth; this is only a cache in
# front of it. Writes are still ordered per session, because a single worker
# drains each session's queue in turn.
# ---------------------------------------------------------------------------

_CONV_MAX_TURNS = 24       # plenty for context; the model is capped tighter
_CONV_MAX_SESSIONS = 256   # bound the memory a long-running server can hold

_conv_cache = {}           # (user_id, session_id) -> [{'role', 'content'}, …]
_known_sessions = set()    # (user_id, session_id) already confirmed to exist
_conv_lock = threading.Lock()

_persist_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix='persist')


_background_jobs = deque(maxlen=64)

# Filenames handed to a client before synthesis finished. /audio only waits
# for these; any other missing name is a plain 404 rather than a thread
# parked for AUDIO_WAIT_SECONDS.
_reserved_audio = deque(maxlen=64)


def _in_background(label, fn):
    """Run `fn` off the request path, logging anything it raises.

    `Executor.submit` parks an exception in a Future that nobody reads, so a
    failing background job would otherwise vanish without trace.
    """
    def guarded():
        try:
            fn()
        except Exception as exc:
            print(f'⚠️  background {label} failed: {exc}', flush=True)
            try:
                get_logger().exception('background %s failed', label)
            except Exception:
                pass

    _background_jobs.append(_persist_pool.submit(guarded))


def drain_background(timeout=20):
    """Block until queued background work finishes.

    Tests need the writes and the audio file to exist before asserting, and
    a shutdown path wants them flushed rather than dropped.
    """
    pending = list(_background_jobs)
    _background_jobs.clear()
    for future in pending:
        try:
            future.result(timeout=timeout)
        except Exception:
            pass


def _ensure_session_cached(store, user_id, requested_id):
    """Resolve the session id, skipping the existence check when we can.

    The check is only skippable for an id this process created or has already
    verified; anything the client sends for the first time is still validated
    against the store, so a forged id cannot latch onto another session.
    """
    if requested_id:
        with _conv_lock:
            known = (user_id, requested_id) in _known_sessions
        if known:
            return requested_id

    session_id = store.ensure_session(requested_id)
    with _conv_lock:
        _known_sessions.add((user_id, session_id))
    return session_id


def _remember(user_id, session_id, role, content):
    """Append a turn to the in-process transcript."""
    key = (user_id, session_id)
    with _conv_lock:
        if len(_conv_cache) >= _CONV_MAX_SESSIONS and key not in _conv_cache:
            evicted = next(iter(_conv_cache))
            _conv_cache.pop(evicted, None)
            # Forget it as a known session too, or that set grows for the
            # lifetime of the process.
            _known_sessions.discard(evicted)
        turns = _conv_cache.setdefault(key, [])
        turns.append({'role': role, 'content': content})
        if len(turns) > _CONV_MAX_TURNS:
            del turns[:-_CONV_MAX_TURNS]


def _forget(user_id, session_id):
    """Drop a session from the cache.

    Called when its row goes away. Without this the id stays trusted and the
    transcript stays readable: the next turn would be written against a
    deleted session, and the model would still be handed a conversation the
    person asked to have removed.
    """
    with _conv_lock:
        _conv_cache.pop((user_id, session_id), None)
        _known_sessions.discard((user_id, session_id))


def _forget_user(user_id):
    """Drop everything cached for one person, for an account-wide erase."""
    with _conv_lock:
        for key in [k for k in _conv_cache if k[0] == user_id]:
            del _conv_cache[key]
        for key in [k for k in _known_sessions if k[0] == user_id]:
            _known_sessions.discard(key)


def _conversation(store, user_id, session_id):
    """The transcript for model context, from cache when warm.

    On a cold cache (server restarted mid-conversation, or a session resumed
    in a new tab) this falls back to the store once and then stays warm.
    """
    key = (user_id, session_id)
    with _conv_lock:
        cached = _conv_cache.get(key)
        if cached is not None:
            return list(cached)

    try:
        turns = store.get_session_turns(session_id)
    except Exception as exc:
        print(f'⚠️  Could not read transcript for context: {exc}', flush=True)
        return []

    history = [{'role': turn['role'], 'content': turn['content']} for turn in turns]
    with _conv_lock:
        _conv_cache[key] = history[-_CONV_MAX_TURNS:]
    return history


def _persist_turns(store, turns):
    """Write turns to the store in order, off the request path.

    A failure here loses a turn from history but must never break the reply
    the person already heard, so it is logged rather than raised.
    """
    def run():
        for turn in turns:
            try:
                store.save_turn(**turn)
            except Exception as exc:
                print(f'⚠️  Could not persist turn: {exc}', flush=True)
                try:
                    get_logger().exception('persist failed for %s: %s',
                                           turn.get('session_id'), exc)
                except Exception:
                    pass

    _in_background('persist', run)


# ---------------------------------------------------------------------------
# Request context
#
# With STORE_BACKEND=supabase every request must carry a valid access token,
# and the store forwards it so Row Level Security applies. With the default
# sqlite backend there are no accounts yet, so the request runs as the
# pseudo-user "anonymous" and the app works without any Supabase setup.
# ---------------------------------------------------------------------------

def _attach_store():
    """Resolve the caller and put a store on `g`.

    Returns None on success, or a ready-to-return 401 response.
    """
    if store_module.requires_auth():
        try:
            claims = auth_module.verify_token(auth_module.bearer_token())
        except AuthError as exc:
            return jsonify({'error': exc.message, 'code': 'unauthenticated'}), exc.status
        g.user = {'id': claims['sub'], 'email': claims.get('email')}
        g.access_token = auth_module.bearer_token()
    else:
        g.user = {'id': store_module.ANONYMOUS, 'email': None}
        g.access_token = None

    g.store = store_module.get_store(g.user['id'], g.access_token)
    return None


def _store_or_none():
    """A store for the caller, or None when they are not signed in."""
    return None if _attach_store() is not None else g.store


def with_store(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        failure = _attach_store()
        if failure is not None:
            return failure
        return view(*args, **kwargs)

    return wrapper


# ---------------------------------------------------------------------------
# Error handling
#
# Raw exception text can leak paths, queries and keys, so clients get a
# generic message while the detail goes to the server log.
# ---------------------------------------------------------------------------

@app.errorhandler(Exception)
def handle_unexpected_error(exc):
    if isinstance(exc, HTTPException):
        return jsonify({'error': exc.description}), exc.code

    error_id = uuid.uuid4().hex[:8]
    print(f'❌ [{error_id}] Unhandled error: {exc}', flush=True)
    traceback.print_exc()

    # Also to logs/errors.log, so a failure can be diagnosed from its
    # error_id after the console has gone.
    try:
        get_logger().exception(
            '[%s] %s %s -> %s: %s',
            error_id, request.method, request.path, type(exc).__name__, exc,
        )
    except Exception:  # logging must never mask the original error
        pass

    return jsonify({
        'error': 'Internal server error',
        'error_id': error_id,
    }), 500


@app.errorhandler(RequestEntityTooLarge)
def handle_too_large(_exc):
    limit_mb = app.config['MAX_CONTENT_LENGTH'] / (1024 * 1024)
    return jsonify({'error': f'Upload exceeds {limit_mb:.0f} MB limit'}), 413


# ---------------------------------------------------------------------------
# Minimal in-process rate limiting
#
# Not a substitute for a real limiter behind a proxy, but enough to stop one
# client from draining the API quota in a loop.
# ---------------------------------------------------------------------------

_rate_state = {}
_rate_lock = threading.Lock()
RATE_LIMIT_WINDOW = 60
RATE_LIMITS = {'chat': 30, 'voice': 20}


def _rate_limited(bucket, key):
    now = time.time()
    limit = RATE_LIMITS.get(bucket, 60)
    with _rate_lock:
        hits = [t for t in _rate_state.get((bucket, key), []) if now - t < RATE_LIMIT_WINDOW]
        if len(hits) >= limit:
            _rate_state[(bucket, key)] = hits
            return True
        hits.append(now)
        _rate_state[(bucket, key)] = hits
        return False


# Only honour X-Forwarded-For when something trusted actually sets it.
# Without a proxy in front, the header is attacker-controlled, so trusting it
# let any client mint a fresh rate-limit bucket per request.
TRUST_PROXY = os.getenv('TRUST_PROXY', '').strip().lower() in ('1', 'true', 'yes')


def _client_ip():
    if TRUST_PROXY:
        forwarded = request.headers.get('X-Forwarded-For', '')
        if forwarded:
            # Left-most entry is the original client; the rest are hops.
            return forwarded.split(',')[0].strip()
    return request.remote_addr or 'unknown'


def _client_key():
    """What the rate limiter counts against.

    The account, when there is one. Keying on IP alone was wrong in both
    directions once accounts existed: everyone behind one NAT shared a single
    budget, while one person could reset theirs by changing network.
    """
    user = getattr(g, 'user', None)
    if user and user.get('id') and user['id'] != store_module.ANONYMOUS:
        return 'user:' + user['id']
    return 'ip:' + _client_ip()


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------

@app.route('/health')
def health_check():
    return jsonify({
        'status': 'degraded' if DEGRADED else 'healthy',
        'message': 'Zenith Voice Assistant is running!',
        'services': {
            'ai': ai_service is not None,
            'stt': voice_service is not None,
            'tts': tts_service is not None,
        },
        'chat_model': ai_service.chat_model if ai_service else None,
        'auth': {
            'required': store_module.requires_auth(),
            'configured': auth_module.is_configured(),
            'backend': store_module.backend_name(),
        },
    })


@app.route('/')
def home():
    return jsonify({
        'message': 'Mental Health Voice Assistant API',
        'status': 'ready',
        'features': ['text_chat', 'voice_chat', 'session_history', 'insights'],
    })


# ---------------------------------------------------------------------------
# Conversation
# ---------------------------------------------------------------------------

@app.route('/chat', methods=['POST'])
def chat():
    """Text conversation turn."""
    # Validate the request before checking service availability, so malformed
    # input is reported as such whether or not a model is configured.
    data = request.get_json(silent=True) or {}

    raw_message = data.get('message')
    # A non-string `message` (a number, a list, an object) used to reach
    # .strip() and raise, turning bad input into a 500.
    if raw_message is not None and not isinstance(raw_message, str):
        return jsonify({'error': 'message must be a string'}), 400

    user_message = (raw_message or '').strip()
    if not user_message:
        return jsonify({'error': 'No message provided'}), 400

    if len(user_message) > 4000:
        return jsonify({'error': 'Message too long (4000 character limit)'}), 400

    # The safety net runs before everything: before the model, before the API
    # key check, and before authentication. Someone typing this sentence gets
    # help whether or not the server is configured and whether or not they are
    # signed in. The cost is one unauthenticated path that can only ever
    # return a fixed list of helplines.
    if check_crisis(user_message):
        print('🚨 Crisis language detected — returned resources', flush=True)
        store = _store_or_none()

        if store is None:
            # Not signed in, so there is no account to write to. Hand over the
            # resources anyway and say plainly that nothing was saved.
            return jsonify({
                'session_id': None,
                'reply': CRISIS_RESOURCES,
                'crisis': True,
                'persisted': False,
                'conversation': [],
            })

        session_id = store.ensure_session(data.get('session_id'))
        store.save_turn(session_id, 'user', user_message)
        store.save_turn(session_id, 'assistant', CRISIS_RESOURCES)
        return jsonify({
            'session_id': session_id,
            'reply': CRISIS_RESOURCES,
            'crisis': True,
            'persisted': True,
            'conversation': store.get_session_turns(session_id),
        })

    # Everything past this point needs an account when accounts are on.
    auth_failure = _attach_store()
    if auth_failure is not None:
        return auth_failure

    if ai_service is None:
        return _service_unavailable('Conversation model', ai_error)

    if _rate_limited('chat', _client_key()):
        return jsonify({'error': 'Too many requests, please slow down'}), 429

    # Never trust a client-supplied id: create one if it doesn't exist.
    # Coerced to a string first -- JSON can carry a number here, which the
    # stores would otherwise pass straight into a query.
    requested = data.get('session_id')
    if requested is not None and not isinstance(requested, str):
        requested = None
    session_id = g.store.ensure_session(requested)

    g.store.save_turn(session_id, 'user', user_message)
    conversation = g.store.get_session_turns(session_id)

    reply, is_crisis = ai_service.generate_response(user_message, conversation)
    g.store.save_turn(session_id, 'assistant', reply)

    return jsonify({
        'session_id': session_id,
        'reply': reply,
        'crisis': is_crisis,
        'conversation': g.store.get_session_turns(session_id),
    })


@app.route('/voice-chat-complete', methods=['POST'])
@with_store
def voice_chat_complete():
    """Full voice turn: audio in, transcript + reply + spoken reply out."""
    if 'audio' not in request.files:
        return jsonify({'error': 'No audio file provided'}), 400

    if ai_service is None or voice_service is None:
        return _service_unavailable('Voice pipeline', ai_error or voice_error)

    if _rate_limited('voice', _client_key()):
        return jsonify({'error': 'Too many requests, please slow down'}), 429

    pipeline_start = time.time()

    audio = request.files['audio']
    user_id = g.user['id']
    _t = time.time()
    session_id = _ensure_session_cached(
        g.store, user_id, request.form.get('session_id'))
    session_time = time.time() - _t

    # Browser MediaRecorder emits WebM/Opus; keep the real extension so Groq
    # reads the container correctly.
    suffix = _audio_suffix(audio.mimetype, audio.filename)
    fd, temp_path = tempfile.mkstemp(prefix='zenith_audio_', suffix=suffix)
    os.close(fd)

    try:
        audio.save(temp_path)

        stt_start = time.time()
        user_message = voice_service.transcribe_audio(temp_path)
        stt_time = time.time() - stt_start
    finally:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError as exc:
                print(f'⚠️  Could not remove temp audio: {exc}', flush=True)

    if not user_message:
        return jsonify({'error': 'Could not understand the audio'}), 422

    _remember(user_id, session_id, 'user', user_message)

    # Same safety net on the spoken path, before the model is consulted.
    if check_crisis(user_message):
        _remember(user_id, session_id, 'assistant', CRISIS_RESOURCES)
        _persist_turns(g.store, [
            {'session_id': session_id, 'role': 'user', 'content': user_message},
            {'session_id': session_id, 'role': 'assistant', 'content': CRISIS_RESOURCES},
        ])
        spoken = tts_service.generate_speech(CRISIS_SPOKEN) if tts_service else None
        print('🚨 Crisis language detected in speech — returned resources', flush=True)
        return jsonify({
            'session_id': session_id,
            'transcribed_text': user_message,
            'reply': CRISIS_RESOURCES,
            'crisis': True,
            'audio_url': f'/audio/{os.path.basename(spoken)}' if spoken else None,
            'timing': {'transcription': round(stt_time, 2), 'ai_generation': 0,
                       'tts': 0, 'total': round(time.time() - pipeline_start, 2)},
        })

    # From the in-process transcript, not a round-trip to the store.
    conversation = _conversation(g.store, user_id, session_id)

    ai_start = time.time()
    reply, is_crisis = ai_service.generate_response(
        user_message, conversation, spoken=True)
    ai_time = time.time() - ai_start

    # Synthesis is the slowest leg (3-7s) and nothing in the reply depends on
    # it, so the filename is reserved now, the URL goes back immediately, and
    # the audio is produced in the background. The client shows the text at
    # once and /audio holds the connection until the clip lands.
    tts_start = time.time()
    audio_file = None
    if tts_service:
        audio_file = tts_service.reserve_path()
        reserved = audio_file
        _reserved_audio.append(os.path.basename(reserved))
        _in_background(
            'tts', lambda: tts_service.generate_speech(reply, out_path=reserved))
    tts_time = time.time() - tts_start

    _remember(user_id, session_id, 'assistant', reply)
    _persist_turns(g.store, [
        {'session_id': session_id, 'role': 'user', 'content': user_message},
        {'session_id': session_id, 'role': 'assistant', 'content': reply,
         'audio_path': os.path.basename(audio_file) if audio_file else None},
    ])

    total = time.time() - pipeline_start
    print(
        f'⏱️  session {session_time:.2f}s | stt {stt_time:.2f}s | '
        f'ai {ai_time:.2f}s | reply in {total:.2f}s (speech follows)',
        flush=True,
    )

    # A TTS failure still returns the text reply; the client falls back to
    # displaying it rather than losing the turn.
    return jsonify({
        'session_id': session_id,
        'transcribed_text': user_message,
        'reply': reply,
        'crisis': is_crisis,
        'audio_url': f'/audio/{os.path.basename(audio_file)}' if audio_file else None,
        'timing': {
            'transcription': round(stt_time, 2),
            'ai_generation': round(ai_time, 2),
            'tts': round(tts_time, 2),
            'total': round(total, 2),
        },
    })


def _audio_suffix(mimetype, filename):
    if filename and '.' in filename:
        ext = os.path.splitext(filename)[1].lower()
        if ext in ('.webm', '.wav', '.mp3', '.m4a', '.ogg', '.flac', '.mp4'):
            return ext
    mapping = {
        'audio/webm': '.webm',
        'audio/ogg': '.ogg',
        'audio/wav': '.wav',
        'audio/x-wav': '.wav',
        'audio/mpeg': '.mp3',
        'audio/mp4': '.m4a',
    }
    base = (mimetype or '').split(';')[0].strip().lower()
    return mapping.get(base, '.webm')


def _stream_while_writing(target, chunk_size=16384):
    """Yield an mp3 as the synthesiser writes it.

    The TTS job writes to `<target>.part` and renames it into place when it
    is done, so there are three states to handle: not started yet, being
    written, and finished. Bytes already on disk are sent immediately and the
    rest as they land.

    Offsets stay valid across the rename because it is the same content; the
    file is only moved.
    """
    partial = target + '.part'
    failed = target + '.failed'
    deadline = time.time() + AUDIO_WAIT_SECONDS
    sent = 0

    while time.time() < deadline:
        # Finished: send whatever is left and stop.
        if os.path.exists(target):
            try:
                with open(target, 'rb') as handle:
                    handle.seek(sent)
                    while True:
                        block = handle.read(chunk_size)
                        if not block:
                            return
                        yield block
            except OSError:
                return
            return

        if os.path.exists(failed):
            # Nothing is coming. Ending the stream is the only signal
            # available once a 200 has been committed; the client falls back
            # to the text reply, which it already has.
            return

        if os.path.exists(partial):
            try:
                with open(partial, 'rb') as handle:
                    handle.seek(sent)
                    block = handle.read(chunk_size)
            except OSError:
                block = b''
            if block:
                sent += len(block)
                yield block
                continue

        time.sleep(0.05)


@app.route('/audio/<path:filename>')
def serve_audio(filename):
    """Serve a generated clip.

    `send_from_directory` resolves and confines the path, which a manual
    `os.path.join` does not.
    """
    if not os.path.isdir(AUDIO_DIR):
        return jsonify({'error': 'Audio file not found'}), 404

    # The voice route returns this URL before synthesis finishes, so a clip
    # that does not exist yet is expected. Wait briefly rather than 404.
    base = os.path.basename(filename)
    target = os.path.join(AUDIO_DIR, base)

    # A clip still being synthesised is streamed as it is written, rather
    # than waited for. Edge delivers its first audio ~0.7s in but does not
    # finish for 1-3s, and in a spoken conversation that gap is the
    # difference between a reply and a silence.
    # Already known to have failed: say so properly, while a 4xx/5xx is
    # still possible. Once a 200 is committed for a stream, the only signal
    # left is an empty body.
    if not os.path.exists(target) and os.path.exists(target + '.failed'):
        return jsonify({'error': 'Speech synthesis failed'}), 502

    if base in _reserved_audio and not os.path.exists(target):
        return Response(
            _stream_while_writing(target),
            mimetype='audio/mpeg',
            headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'},
        )

    try:
        return send_from_directory(AUDIO_DIR, filename, mimetype='audio/mpeg')
    except (NotADirectoryError, ValueError):
        return jsonify({'error': 'Audio file not found'}), 404


# ---------------------------------------------------------------------------
# Session history — the read side for History and Insights
# ---------------------------------------------------------------------------

@app.route('/sessions')
@with_store
def get_sessions():
    try:
        # Clamped at both ends. Only the upper bound was enforced, and SQLite
        # reads a negative LIMIT as "no limit" -- so ?limit=-1 returned every
        # row and walked straight past the cap.
        limit = max(1, min(int(request.args.get('limit', 100)), 500))
        offset = max(0, int(request.args.get('offset', 0)))
    except (TypeError, ValueError):
        return jsonify({'error': 'limit and offset must be integers'}), 400
    return jsonify({'sessions': g.store.list_sessions(limit=limit, offset=offset)})


@app.route('/sessions/<session_id>')
@with_store
def get_session_detail(session_id):
    # A spoken turn is written in the background, so a transcript opened
    # straight after speaking would otherwise be missing its last exchange.
    drain_background()

    session = g.store.get_session(session_id)
    if session is None:
        return jsonify({'error': 'Session not found'}), 404
    return jsonify(session)


@app.route('/sessions/<session_id>/end', methods=['POST'])
@with_store
def close_session(session_id):
    """Finish a session and run the one-shot emotion analysis."""
    # The analysis reads the whole transcript, and ending a session right
    # after speaking is the normal case -- so the pending writes have to land
    # first or the summary is computed from an incomplete conversation.
    drain_background()

    session = g.store.get_session(session_id)
    if session is None:
        return jsonify({'error': 'Session not found'}), 404

    turns = g.store.get_session_turns(session_id)
    # Without a model the session still closes; it just carries no analysis.
    analysis = (
        ai_service.analyze_session_emotions(turns)
        if ai_service is not None
        else {'emotions': [], 'summary': None}
    )

    g.store.end_session(
        session_id,
        summary=analysis.get('summary'),
        emotions=analysis.get('emotions'),
    )

    # Drop it from the cache. A "known" session id skips the existence check,
    # which would otherwise let the next turn append to the conversation that
    # was just closed and analysed.
    _forget(g.user['id'], session_id)

    with _sessions_lock:
        for client_id, info in list(active_sessions.items()):
            if info.get('db_session_id') == session_id:
                active_sessions.pop(client_id, None)

    return jsonify({
        'session_id': session_id,
        'summary': analysis.get('summary'),
        'emotions': analysis.get('emotions'),
    })


@app.route('/sessions/<session_id>', methods=['DELETE'])
@with_store
def remove_session(session_id):
    if not g.store.delete_session(session_id):
        return jsonify({'error': 'Session not found'}), 404
    _forget(g.user['id'], session_id)
    return jsonify({'deleted': session_id})


@app.route('/account/data', methods=['DELETE'])
@with_store
def delete_all_data():
    """Erase every session and turn belonging to the caller.

    Separate from deleting the Supabase account itself, which the client does
    through Supabase so the password re-prompt happens there.
    """
    removed = g.store.delete_all()
    _forget_user(g.user['id'])
    print(f'🗑️  Deleted all data for user {g.user["id"]}: {removed} session(s)', flush=True)
    return jsonify({'deleted_sessions': removed})


@app.route('/me')
@with_store
def whoami():
    return jsonify({
        'user_id': g.user['id'],
        'email': g.user.get('email'),
        'anonymous': g.user['id'] == store_module.ANONYMOUS,
    })


# ---------------------------------------------------------------------------
# WebSocket events
#
# Session lifecycle only. Streaming audio over the socket is not implemented;
# the HTTP endpoint above handles voice turns, and advertising a half-built
# streaming channel caused confusion, so the stub was removed.
# ---------------------------------------------------------------------------

@socketio.on('connect')
def handle_connect():
    emit('connected', {
        'message': 'Connected to Zenith session server',
        'client_id': request.sid,
    })


@socketio.on('start_session')
def handle_start_session(data):
    data = data or {}
    client_id = request.sid
    duration = data.get('duration', 30)
    db_session_id = store_module.SqliteStore().create_session()

    with _sessions_lock:
        active_sessions[client_id] = {
            'db_session_id': db_session_id,
            'duration': duration,
            'start_time': time.time(),
        }

    emit('session_started', {
        'message': f'Session started for {duration} minutes',
        'duration': duration,
        'session_id': db_session_id,
        'client_id': client_id,
    })


@socketio.on('end_session')
def handle_end_session(_data=None):
    client_id = request.sid
    with _sessions_lock:
        info = active_sessions.pop(client_id, None)

    if info is None:
        emit('error', {'message': 'No active session to end'})
        return

    emit('session_ended', {
        'message': 'Session ended',
        'duration': time.time() - info['start_time'],
        'session_id': info['db_session_id'],
    })


@socketio.on('disconnect')
def handle_disconnect():
    with _sessions_lock:
        active_sessions.pop(request.sid, None)


def cleanup_expired_sessions():
    """Drop in-memory records for sessions past their time limit."""
    while True:
        now = time.time()
        with _sessions_lock:
            expired = [
                client_id
                for client_id, info in active_sessions.items()
                if now - info['start_time'] > info['duration'] * 60
            ]
            for client_id in expired:
                active_sessions.pop(client_id, None)
        if expired:
            print(f'⏰ Expired {len(expired)} idle session(s)', flush=True)
        time.sleep(30)


threading.Thread(target=cleanup_expired_sessions, daemon=True).start()


if __name__ == '__main__':
    host = os.getenv('HOST', '127.0.0.1')
    port = int(os.getenv('PORT', '8000'))
    debug = app.config['DEBUG']

    if debug and host == '0.0.0.0':
        # The Werkzeug debugger is a remote code execution console.
        print(
            '⚠️  Refusing to run the debugger on all interfaces. '
            'Set HOST=127.0.0.1 or FLASK_DEBUG=0.',
            flush=True,
        )
        raise SystemExit(1)

    print(f'\n🎙️  http://{host}:{port}   (debug={debug})')
    print(f'🌐 Allowed origins: {", ".join(app.config["CORS_ORIGINS"])}')
    print('=' * 60, flush=True)

    socketio.run(app, host=host, port=port, debug=debug)

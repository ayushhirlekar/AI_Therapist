// Single place that knows where the backend lives and how to talk to it.
//
// Set REACT_APP_API_URL at build time to point at a deployed backend; the
// default suits local development.

export const API_BASE =
  process.env.REACT_APP_API_URL || 'http://localhost:8000';

const SESSION_KEY = 'session_id';

// AuthProvider installs this. Returning null means anonymous mode, which is
// what runs before Supabase is configured.
let tokenProvider = null;

export function setTokenProvider(fn) {
  tokenProvider = fn;
}

// AuthProvider installs this too. Called when the server rejects the token,
// which the client cannot detect on its own: a stored session can still look
// perfectly valid locally after it has been revoked, the account deleted, or
// the signing keys rotated. Without this the person sat on a page that
// errored on every action, with nothing telling them to sign in again.
let authErrorHandler = null;

export function setAuthErrorHandler(fn) {
  authErrorHandler = fn;
}

/** Current server-issued session id, or null. */
export const getSessionId = () => {
  try {
    return localStorage.getItem(SESSION_KEY) || null;
  } catch {
    return null;
  }
};

export const setSessionId = (id) => {
  try {
    if (id) localStorage.setItem(SESSION_KEY, id);
  } catch {
    /* private browsing — the server still tracks the session */
  }
};

export const clearSessionId = () => {
  try {
    localStorage.removeItem(SESSION_KEY);
  } catch {
    /* ignore */
  }
};

/** An error carrying the HTTP status and any server-supplied hint. */
export class ApiError extends Error {
  constructor(message, { status, hint, code } = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.hint = hint;
    this.code = code;
  }

  /** True when the server rejected the token rather than the request. */
  get isAuthError() {
    return this.status === 401 || this.code === 'unauthenticated';
  }
}

async function request(path, options = {}) {
  const headers = { ...(options.headers || {}) };

  if (tokenProvider) {
    const token = await tokenProvider();
    if (token) headers.Authorization = `Bearer ${token}`;
  }

  let response;
  try {
    response = await fetch(`${API_BASE}${path}`, { ...options, headers });
  } catch (cause) {
    throw new ApiError(
      'Cannot reach the server. Is the backend running on ' + API_BASE + '?',
      { status: 0 }
    );
  }

  const isJson = (response.headers.get('content-type') || '').includes(
    'application/json'
  );
  const payload = isJson ? await response.json().catch(() => ({})) : {};

  if (!response.ok) {
    const error = new ApiError(
      payload.error || `Request failed (${response.status})`,
      {
        status: response.status,
        hint: payload.hint || payload.detail,
        code: payload.code,
      }
    );

    // The server, not the browser, is the authority on whether this token
    // still works. Hand the rejection to AuthProvider so the guard can send
    // them to sign in rather than leaving them on a dead page.
    if (error.isAuthError && authErrorHandler) {
      try {
        authErrorHandler(error);
      } catch {
        /* never let the handler mask the original failure */
      }
    }

    throw error;
  }
  return payload;
}

// --- conversation ---------------------------------------------------------

export async function sendChatMessage(message) {
  const data = await request('/chat', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ message, session_id: getSessionId() }),
  });
  setSessionId(data.session_id);
  return data;
}

export async function sendVoiceClip(blob, filename = 'clip.webm') {
  const form = new FormData();
  form.append('audio', blob, filename);
  const sessionId = getSessionId();
  // Only send an id the server actually issued; a fabricated one would
  // produce turns attached to a session row that never existed.
  if (sessionId) form.append('session_id', sessionId);

  const data = await request('/voice-chat-complete', {
    method: 'POST',
    body: form,
  });
  setSessionId(data.session_id);
  return data;
}

// --- history / insights ---------------------------------------------------

export async function fetchSessions() {
  const data = await request('/sessions');
  return data.sessions || [];
}

export async function fetchSession(id) {
  return request(`/sessions/${id}`);
}

export async function endSession(id) {
  const data = await request(`/sessions/${id}/end`, { method: 'POST' });
  // The conversation is over, so stop sending its id. Both the chat and
  // voice pages used to end a session and leave the id in place, which meant
  // the NEXT conversation appended to the one just closed: history showed it
  // as ended while it kept growing, and its emotion analysis never matched
  // its contents. Clearing it here so no caller has to remember.
  if (id === getSessionId()) clearSessionId();
  return data;
}

export async function deleteSession(id) {
  const data = await request(`/sessions/${id}`, { method: 'DELETE' });
  // Deleting the conversation you are currently in must not leave its id
  // behind either.
  if (id === getSessionId()) clearSessionId();
  return data;
}

export async function fetchHealth() {
  return request('/health');
}

export async function fetchMe() {
  return request('/me');
}

/** Erase every conversation belonging to the signed-in user. */
export async function deleteAllData() {
  return request('/account/data', { method: 'DELETE' });
}

export const audioUrl = (url) =>
  !url ? null : url.startsWith('http') ? url : `${API_BASE}${url}`;

/**
 * The server is the authority on whether a token still works.
 *
 * A stored Supabase session can look perfectly valid in the browser after it
 * has been revoked, the account deleted, or the signing keys rotated. Before
 * this was wired up, `ApiError.isAuthError` existed but nothing consumed it,
 * so a rejected token left the person on a page that failed every action
 * with a generic error and never offered them the sign-in screen.
 */
import {
  ApiError,
  fetchSessions,
  setAuthErrorHandler,
  setTokenProvider,
} from './api';

function respond({ status = 200, body = {} }) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers({ 'content-type': 'application/json' }),
    json: () => Promise.resolve(body),
  });
}

afterEach(() => {
  setAuthErrorHandler(null);
  setTokenProvider(null);
  jest.restoreAllMocks();
});

test('a 401 notifies the auth handler', async () => {
  const onAuthError = jest.fn();
  setAuthErrorHandler(onAuthError);
  global.fetch = jest.fn(() =>
    respond({ status: 401, body: { error: 'token expired', code: 'unauthenticated' } })
  );

  await expect(fetchSessions()).rejects.toThrow(ApiError);
  expect(onAuthError).toHaveBeenCalledTimes(1);
  expect(onAuthError.mock.calls[0][0].isAuthError).toBe(true);
});

test('an unauthenticated code is treated as an auth error even without a 401', async () => {
  const onAuthError = jest.fn();
  setAuthErrorHandler(onAuthError);
  global.fetch = jest.fn(() =>
    respond({ status: 403, body: { code: 'unauthenticated' } })
  );

  await expect(fetchSessions()).rejects.toThrow(ApiError);
  expect(onAuthError).toHaveBeenCalledTimes(1);
});

test('ordinary failures do not touch the auth handler', async () => {
  const onAuthError = jest.fn();
  setAuthErrorHandler(onAuthError);
  global.fetch = jest.fn(() => respond({ status: 500, body: { error: 'boom' } }));

  await expect(fetchSessions()).rejects.toThrow(ApiError);
  expect(onAuthError).not.toHaveBeenCalled();
});

test('a throwing handler does not mask the original error', async () => {
  setAuthErrorHandler(() => {
    throw new Error('handler blew up');
  });
  global.fetch = jest.fn(() => respond({ status: 401, body: { error: 'nope' } }));

  // The caller must still see the API failure, not the handler's.
  await expect(fetchSessions()).rejects.toThrow('nope');
});

test('an unreachable server is not an auth error', async () => {
  const onAuthError = jest.fn();
  setAuthErrorHandler(onAuthError);
  global.fetch = jest.fn(() => Promise.reject(new TypeError('network down')));

  await expect(fetchSessions()).rejects.toThrow(/Cannot reach the server/);
  expect(onAuthError).not.toHaveBeenCalled();
});

describe('a finished conversation stops being the current one', () => {
  beforeEach(() => {
    try {
      localStorage.clear();
    } catch {
      /* ignore */
    }
  });

  test('ending a session clears its stored id', async () => {
    const { setSessionId, getSessionId, endSession } = require('./api');
    setSessionId('session-abc');
    global.fetch = jest.fn(() => respond({ body: { session_id: 'session-abc' } }));

    await endSession('session-abc');

    // Otherwise the next conversation appends to the one just ended.
    expect(getSessionId()).toBeNull();
  });

  test('deleting the current session clears its id', async () => {
    const { setSessionId, getSessionId, deleteSession } = require('./api');
    setSessionId('session-abc');
    global.fetch = jest.fn(() => respond({ body: { deleted: 'session-abc' } }));

    await deleteSession('session-abc');
    expect(getSessionId()).toBeNull();
  });

  test('ending someone else’s session leaves the current one alone', async () => {
    const { setSessionId, getSessionId, endSession } = require('./api');
    setSessionId('session-current');
    global.fetch = jest.fn(() => respond({ body: {} }));

    await endSession('session-older');
    expect(getSessionId()).toBe('session-current');
  });
});

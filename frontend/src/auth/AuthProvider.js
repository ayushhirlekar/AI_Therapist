import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { supabase, authEnabled } from './supabaseClient';
import { clearSessionId, setAuthErrorHandler, setTokenProvider } from '../api';

const AuthContext = createContext(null);

/**
 * Holds the Supabase session and exposes the handful of operations the UI
 * needs. When Supabase is not configured the app runs in anonymous mode and
 * every guard becomes a no-op, so the project is usable before accounts are
 * set up.
 */
export function AuthProvider({ children }) {
  const [session, setSession] = useState(null);
  const [loading, setLoading] = useState(authEnabled);

  useEffect(() => {
    if (!authEnabled) return undefined;

    let active = true;

    supabase.auth.getSession().then(({ data }) => {
      if (!active) return;
      setSession(data.session ?? null);
      setLoading(false);
    });

    const { data: sub } = supabase.auth.onAuthStateChange((_event, next) => {
      setSession(next);
      setLoading(false);
    });

    return () => {
      active = false;
      sub?.subscription?.unsubscribe();
    };
  }, []);

  // api.js asks for a token on every request. Reading it from the client
  // rather than from state means a token refreshed in the background is
  // picked up immediately, instead of on the next render.
  useEffect(() => {
    if (!authEnabled) {
      setTokenProvider(null);
      return undefined;
    }
    setTokenProvider(async () => {
      const { data } = await supabase.auth.getSession();
      return data.session?.access_token ?? null;
    });

    // If the server rejects the token, the local session is stale no matter
    // how valid it looks here. Clearing it lets RequireAuth do its job and
    // send them to sign in.
    setAuthErrorHandler(() => {
      clearSessionId();
      supabase.auth.signOut().catch(() => {
        // Already unusable; drop it locally so the guard still fires.
        setSession(null);
      });
    });

    return () => {
      setTokenProvider(null);
      setAuthErrorHandler(null);
    };
  }, []);

  const signUp = useCallback(async (email, password) => {
    const { data, error } = await supabase.auth.signUp({ email, password });
    if (error) throw error;
    // With email confirmation on, Supabase returns a user but no session.
    return { needsConfirmation: !data.session, user: data.user };
  }, []);

  const signIn = useCallback(async (email, password) => {
    // Also cleared here, not just on sign-out: a crash or a closed tab can
    // leave the previous account's conversation id behind.
    clearSessionId();
    const { error } = await supabase.auth.signInWithPassword({ email, password });
    if (error) throw error;
  }, []);

  const signOut = useCallback(async () => {
    // The conversation id is per account. Leaving it behind meant the next
    // person to sign in on this browser sent someone else's session id with
    // their first message -- harmless only because the server checks
    // ownership, which is not a thing to depend on.
    clearSessionId();
    await supabase.auth.signOut();
  }, []);

  const requestPasswordReset = useCallback(async (email) => {
    const { error } = await supabase.auth.resetPasswordForEmail(email, {
      redirectTo: `${window.location.origin}/reset-password`,
    });
    if (error) throw error;
  }, []);

  const updatePassword = useCallback(async (password) => {
    const { error } = await supabase.auth.updateUser({ password });
    if (error) throw error;
  }, []);

  const value = useMemo(
    () => ({
      authEnabled,
      loading,
      session,
      user: session?.user ?? null,
      email: session?.user?.email ?? null,
      signedIn: !authEnabled || Boolean(session),
      signUp,
      signIn,
      signOut,
      requestPasswordReset,
      updatePassword,
    }),
    [loading, session, signUp, signIn, signOut, requestPasswordReset, updatePassword]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used inside an AuthProvider');
  return ctx;
}

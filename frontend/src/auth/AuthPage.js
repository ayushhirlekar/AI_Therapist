import React, { useState } from 'react';
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom';
import { AlertTriangle, Check, ArrowRight } from 'lucide-react';
import Orb from '../components/Orb';
import { useAuth } from './AuthProvider';
import './AuthPage.css';

/** Supabase's own minimum; stated up front rather than only on failure. */
const MIN_PASSWORD = 6;

/**
 * Sign in and sign up share one screen.
 *
 * @param {'signin'|'signup'} mode
 */
function AuthPage({ mode }) {
  const isSignUp = mode === 'signup';
  const navigate = useNavigate();
  const location = useLocation();
  const { signIn, signUp, requestPasswordReset, signedIn, loading } = useAuth();

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);

  // Where they were heading before the guard intercepted them.
  const from = location.state?.from?.pathname || '/';

  if (!loading && signedIn) return <Navigate to={from} replace />;

  const submit = async (event) => {
    event.preventDefault();
    setError(null);
    setNotice(null);

    if (isSignUp && password.length < MIN_PASSWORD) {
      setError(`Password needs to be at least ${MIN_PASSWORD} characters.`);
      return;
    }

    setBusy(true);
    try {
      if (isSignUp) {
        const { needsConfirmation } = await signUp(email.trim(), password);
        if (needsConfirmation) {
          setNotice(`Check ${email.trim()} for a confirmation link, then sign in.`);
          setPassword('');
          return;
        }
      } else {
        await signIn(email.trim(), password);
      }
      navigate(from, { replace: true });
    } catch (err) {
      setError(friendlyError(err, isSignUp));
    } finally {
      setBusy(false);
    }
  };

  const resetPassword = async () => {
    if (!email.trim()) {
      setError('Enter your email address first, then choose “Forgot password”.');
      return;
    }
    setError(null);
    try {
      await requestPasswordReset(email.trim());
      setNotice(`If an account exists for ${email.trim()}, a reset link is on its way.`);
    } catch (err) {
      setError(friendlyError(err, false));
    }
  };

  return (
    <div className="auth">
      <div className="auth-panel">
        <header className="auth-head">
          <Orb size={64} state="breathing" />
          <h1>{isSignUp ? 'Create your account' : 'Welcome back'}</h1>
          <p className="auth-sub">
            {isSignUp
              ? 'Your conversations are private to your account and never shared.'
              : 'Sign in to pick up where you left off.'}
          </p>
        </header>

        <form className="auth-form" onSubmit={submit} noValidate>
          <div className="auth-field">
            <label htmlFor="auth-email">Email</label>
            <input
              id="auth-email"
              className="field"
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="you@example.com"
            />
          </div>

          <div className="auth-field">
            <label htmlFor="auth-password">Password</label>
            <input
              id="auth-password"
              className="field"
              type="password"
              autoComplete={isSignUp ? 'new-password' : 'current-password'}
              required
              minLength={isSignUp ? MIN_PASSWORD : undefined}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder={isSignUp ? `At least ${MIN_PASSWORD} characters` : ''}
            />
          </div>

          {error && (
            <p className="auth-error" role="alert">
              <AlertTriangle size={15} aria-hidden="true" />
              {error}
            </p>
          )}

          {notice && (
            <p className="auth-notice" role="status">
              <Check size={15} aria-hidden="true" />
              {notice}
            </p>
          )}

          <button type="submit" className="btn btn-primary auth-submit" disabled={busy}>
            {busy ? 'Working…' : isSignUp ? 'Create account' : 'Sign in'}
            {!busy && <ArrowRight size={16} aria-hidden="true" />}
          </button>

          {!isSignUp && (
            <button type="button" className="auth-link" onClick={resetPassword}>
              Forgot password?
            </button>
          )}
        </form>

        <footer className="auth-foot">
          {isSignUp ? (
            <p>
              Already have an account? <Link to="/login">Sign in</Link>
            </p>
          ) : (
            <p>
              New here? <Link to="/signup">Create an account</Link>
            </p>
          )}
        </footer>
      </div>

      <p className="auth-disclaimer">
        NEO is a companion, not a clinician. If you&apos;re in crisis, please contact
        a local helpline or emergency service.
      </p>
    </div>
  );
}

/** Supabase error text is terse; say what the person can do about it. */
function friendlyError(err, isSignUp) {
  const raw = (err?.message || '').toLowerCase();

  if (raw.includes('invalid login credentials')) {
    return 'That email and password combination doesn’t match an account.';
  }
  if (raw.includes('already registered') || raw.includes('already been registered')) {
    return 'An account already exists for that email. Try signing in instead.';
  }
  if (raw.includes('email not confirmed')) {
    return 'Please confirm your email first — check your inbox for the link.';
  }
  if (raw.includes('rate limit') || raw.includes('too many')) {
    return 'Too many attempts. Wait a minute and try again.';
  }
  if (raw.includes('password')) {
    return err.message;
  }
  if (raw.includes('fetch') || raw.includes('network')) {
    return 'Could not reach the sign-in service. Check your connection.';
  }
  return err?.message || (isSignUp ? 'Could not create the account.' : 'Could not sign in.');
}

export default AuthPage;

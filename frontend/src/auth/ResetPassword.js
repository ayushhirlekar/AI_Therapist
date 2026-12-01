import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { AlertTriangle, Check } from 'lucide-react';
import Orb from '../components/Orb';
import { useAuth } from './AuthProvider';
import './AuthPage.css';

/**
 * Landing page for the emailed reset link.
 *
 * Supabase signs the user in via the link before they get here, so setting a
 * new password is just an update on the live session.
 */
function ResetPassword() {
  const navigate = useNavigate();
  const { updatePassword } = useAuth();
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [done, setDone] = useState(false);

  const submit = async (event) => {
    event.preventDefault();
    setError(null);
    if (password.length < 6) {
      setError('Password needs to be at least 6 characters.');
      return;
    }
    setBusy(true);
    try {
      await updatePassword(password);
      setDone(true);
      setTimeout(() => navigate('/', { replace: true }), 1600);
    } catch (err) {
      setError(err?.message || 'Could not update the password. The link may have expired.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="auth">
      <div className="auth-panel">
        <header className="auth-head">
          <Orb size={64} state="breathing" />
          <h1>Choose a new password</h1>
        </header>

        {done ? (
          <p className="auth-notice" role="status">
            <Check size={15} aria-hidden="true" />
            Password updated. Taking you back…
          </p>
        ) : (
          <form className="auth-form" onSubmit={submit} noValidate>
            <div className="auth-field">
              <label htmlFor="new-password">New password</label>
              <input
                id="new-password"
                className="field"
                type="password"
                autoComplete="new-password"
                required
                minLength={6}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </div>

            {error && (
              <p className="auth-error" role="alert">
                <AlertTriangle size={15} aria-hidden="true" />
                {error}
              </p>
            )}

            <button type="submit" className="btn btn-primary auth-submit" disabled={busy}>
              {busy ? 'Saving…' : 'Update password'}
            </button>
          </form>
        )}
      </div>
    </div>
  );
}

export default ResetPassword;

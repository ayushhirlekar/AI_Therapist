import React from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import Orb from '../components/Orb';
import { useAuth } from './AuthProvider';

/**
 * Gate for pages that need an account.
 *
 * With Supabase unconfigured, `signedIn` is always true and this is a
 * pass-through, so the app stays usable before accounts exist.
 */
function RequireAuth({ children }) {
  const { loading, signedIn } = useAuth();
  const location = useLocation();

  if (loading) {
    // A brief, quiet wait rather than a flash of the login page while the
    // stored session is being restored.
    return (
      <div className="auth" aria-busy="true">
        <Orb size={72} state="breathing" />
        <p className="auth-disclaimer">Checking your session…</p>
      </div>
    );
  }

  if (!signedIn) {
    // Remember where they were going so sign-in can return them there.
    return <Navigate to="/login" replace state={{ from: location }} />;
  }

  return children;
}

export default RequireAuth;

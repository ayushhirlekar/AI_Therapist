import React, { useCallback, useEffect, useState } from 'react';
import { NavLink, useNavigate } from 'react-router-dom';
import { Home, Clock, BarChart2, MessageCircle, Moon, Sun, LogOut } from 'lucide-react';
import Orb from './Orb';
import { useAuth } from '../auth/AuthProvider';
import './AppShell.css';

/**
 * The one navigation shell every page uses.
 *
 * Replaces four hand-rolled sidebars that had drifted apart: three different
 * logo treatments, two widths, and an active state that three pages never set.
 *
 * Desktop renders a left rail; below 768px the same destinations become a
 * bottom tab bar, which returns ~19% of a phone's width and puts navigation
 * under the thumb.
 */

const NAV = [
  { to: '/', label: 'Home', Icon: Home, end: true },
  { to: '/history', label: 'History', Icon: Clock },
  { to: '/insights', label: 'Insights', Icon: BarChart2 },
  { to: '/feedback', label: 'Feedback', Icon: MessageCircle },
];

const THEME_KEY = 'neo_theme';

function readStoredTheme() {
  try {
    return localStorage.getItem(THEME_KEY);
  } catch {
    return null;
  }
}

/** Applies the theme to <html> so the token overrides take effect. */
function applyTheme(theme) {
  const root = document.documentElement;
  if (theme === 'light' || theme === 'dark') {
    root.setAttribute('data-theme', theme);
  } else {
    root.removeAttribute('data-theme');
  }
}

export function useTheme() {
  const [theme, setTheme] = useState(() => readStoredTheme() || 'system');

  useEffect(() => {
    applyTheme(theme);
    try {
      if (theme === 'system') localStorage.removeItem(THEME_KEY);
      else localStorage.setItem(THEME_KEY, theme);
    } catch {
      /* private browsing — the theme still applies for this page view */
    }
  }, [theme]);

  const toggle = useCallback(() => {
    const prefersDark =
      window.matchMedia &&
      window.matchMedia('(prefers-color-scheme: dark)').matches;
    const currentlyDark = theme === 'dark' || (theme === 'system' && prefersDark);
    setTheme(currentlyDark ? 'light' : 'dark');
  }, [theme]);

  return { theme, toggle };
}

function Logo() {
  const navigate = useNavigate();
  return (
    <button
      type="button"
      className="shell-logo"
      onClick={() => navigate('/')}
      aria-label="NEO home"
    >
      {/* The same orb as the voice stage — one recurring mark. */}
      <Orb size={38} state="breathing" />
    </button>
  );
}

/** Buckets the clock into the four washes defined in tokens.css. */
function daypartFor(hour) {
  if (hour < 5) return 'night';
  if (hour < 12) return 'morning';
  if (hour < 18) return 'afternoon';
  if (hour < 22) return 'evening';
  return 'night';
}

/** Keeps data-daypart on <html> current, re-checking every 10 minutes. */
function useDaypart() {
  useEffect(() => {
    const apply = () =>
      document.documentElement.setAttribute('data-daypart', daypartFor(new Date().getHours()));
    apply();
    const id = setInterval(apply, 600000);
    return () => clearInterval(id);
  }, []);
}

/**
 * @param {string}  title        page title rendered in the header
 * @param {node}    actions      right-hand header controls
 * @param {boolean} bleed        true for full-height panes (chat, voice) that
 *                               manage their own scrolling
 */
function AppShell({ title, subtitle, actions, children, bleed = false }) {
  const { theme, toggle } = useTheme();
  const { authEnabled, email, signOut } = useAuth();
  useDaypart();
  const [isDark, setIsDark] = useState(false);

  // Track the resolved theme so the toggle shows the right icon even on
  // "system", and follows the OS if that changes mid-session.
  useEffect(() => {
    if (!window.matchMedia) return undefined;
    const mq = window.matchMedia('(prefers-color-scheme: dark)');
    const resolve = () => setIsDark(theme === 'dark' || (theme === 'system' && mq.matches));
    resolve();
    mq.addEventListener?.('change', resolve);
    return () => mq.removeEventListener?.('change', resolve);
  }, [theme]);

  return (
    <div className="shell">
      <a className="skip-link" href="#main">Skip to content</a>

      <nav className="shell-rail" aria-label="Main">
        <Logo />
        <ul className="shell-nav">
          {NAV.map(({ to, label, Icon, end }) => (
            <li key={to}>
              <NavLink
                to={to}
                end={end}
                className={({ isActive }) => `shell-link${isActive ? ' is-active' : ''}`}
              >
                <Icon size={21} aria-hidden="true" />
                <span className="shell-link-label">{label}</span>
              </NavLink>
            </li>
          ))}
        </ul>

        <div className="shell-foot">
          <button
            type="button"
            className="shell-theme"
            onClick={toggle}
            aria-label={isDark ? 'Switch to light theme' : 'Switch to dark theme'}
          >
            {isDark ? <Sun size={18} aria-hidden="true" /> : <Moon size={18} aria-hidden="true" />}
          </button>

          {authEnabled && email && (
            <button
              type="button"
              className="shell-theme"
              onClick={signOut}
              title={`Signed in as ${email}`}
              aria-label={`Sign out of ${email}`}
            >
              <LogOut size={17} aria-hidden="true" />
            </button>
          )}
        </div>
      </nav>

      <div className={`shell-body${bleed ? ' is-bleed' : ''}`}>
        {(title || actions) && (
          <header className="shell-header">
            <div className="shell-heading">
              {title && <h1>{title}</h1>}
              {subtitle && <p className="shell-subtitle">{subtitle}</p>}
            </div>
            {actions && <div className="shell-actions">{actions}</div>}
          </header>
        )}
        <main id="main" className="shell-main">
          {children}
        </main>
      </div>
    </div>
  );
}

export default AppShell;

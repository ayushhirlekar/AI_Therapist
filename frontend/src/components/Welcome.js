import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Mic, MessageCircle, ArrowRight, ShieldCheck } from 'lucide-react';
import AppShell from './AppShell';
import { fetchSessions } from '../api';
import './Welcome.css';

/** Greeting that matches the time of day rather than a fixed string. */
function greeting() {
  const h = new Date().getHours();
  if (h < 5) return 'Still up?';
  if (h < 12) return 'Good morning';
  if (h < 18) return 'Good afternoon';
  return 'Good evening';
}

const MODES = [
  {
    to: '/voice',
    Icon: Mic,
    name: 'Voice',
    tag: 'Hands-free',
    tagClass: 'pill-accent',
    blurb: 'Speak naturally. NEO listens, replies out loud, and saves the transcript.',
  },
  {
    to: '/chat',
    Icon: MessageCircle,
    name: 'Text',
    tag: 'Quieter',
    tagClass: 'pill-neutral',
    blurb: 'Type instead. Better when you want to think before you send.',
  },
];

function Welcome() {
  const navigate = useNavigate();
  const [recent, setRecent] = useState(null);

  // A returning user should see continuity, not the same cold landing page.
  useEffect(() => {
    let cancelled = false;
    fetchSessions()
      .then((sessions) => !cancelled && setRecent(sessions[0] || null))
      .catch(() => !cancelled && setRecent(null));
    return () => { cancelled = true; };
  }, []);

  return (
    <AppShell>
      <div className="welcome">
        <header className="welcome-intro">
          <p className="label">{greeting()}</p>
          <h1 className="hero">What&apos;s on your mind?</h1>
          <p className="welcome-lede">
            NEO is a space to think out loud. Pick how you&apos;d rather talk —
            you can switch whenever you like.
          </p>
        </header>

        <div className="welcome-modes stagger">
          {MODES.map(({ to, Icon, name, tag, tagClass, blurb }) => (
            <button key={to} type="button" className="mode" onClick={() => navigate(to)}>
              <span className="mode-icon" aria-hidden="true">
                <Icon size={21} />
              </span>
              <span className="mode-text">
                <span className="mode-name">
                  {name}
                  <span className={`pill ${tagClass}`}>{tag}</span>
                </span>
                <span className="mode-blurb">{blurb}</span>
              </span>
              <ArrowRight className="mode-arrow" size={18} aria-hidden="true" />
            </button>
          ))}
        </div>

        {recent && (
          <button
            type="button"
            className="welcome-recent"
            onClick={() => navigate('/history')}
          >
            <span className="label">Last session</span>
            <span className="welcome-recent-summary">
              {recent.summary || `${recent.message_count} messages`}
            </span>
            <ArrowRight size={16} aria-hidden="true" />
          </button>
        )}

        {/* Said plainly and up front, rather than only after something
            goes wrong. */}
        <p className="welcome-note">
          <ShieldCheck size={15} aria-hidden="true" />
          NEO is a companion, not a clinician, and it can get things wrong. If
          you&apos;re in crisis, please contact a local helpline or emergency
          service.
        </p>
      </div>
    </AppShell>
  );
}

export default Welcome;

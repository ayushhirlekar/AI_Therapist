import React from 'react';
import './Orb.css';

/**
 * NEO's signature object.
 *
 * The same lit sphere appears as the logo, the voice stage and empty-state
 * figures — one recurring form rather than several unrelated marks. No glyph
 * sits inside it: the shape is the mark, and a mic icon in a circle is both
 * redundant (the page already says what it does) and generic.
 *
 * At rest the glow animates on a 4-7-8 breathing cadence (inhale four, hold
 * seven, exhale eight) — a real grounding exercise, never announced. While
 * NEO speaks, ripples radiate outward. It stills under prefers-reduced-motion.
 *
 * @param {number} size   px diameter of the outer glow
 * @param {number} level  0–1 live audio level; overrides breathing when > 0
 * @param {string} state  'breathing' | 'listening' | 'thinking' | 'speaking' | 'idle'
 */
function Orb({ size = 120, level = 0, state = 'breathing', className = '' }) {
  const reactive = state === 'listening' && level > 0.02;

  return (
    <span
      className={`orb is-${state}${reactive ? ' is-reactive' : ''} ${className}`.trim()}
      style={{ '--orb-size': `${size}px` }}
      aria-hidden="true"
    >
      <span
        className="orb-halo"
        style={
          reactive
            ? { transform: `scale(${0.82 + level * 0.3})`, opacity: 0.6 + level * 0.4 }
            : undefined
        }
      />
      {state === 'speaking' && (
        <>
          <span className="orb-ripple" />
          <span className="orb-ripple" />
          <span className="orb-ripple" />
        </>
      )}
      <span className="orb-core" />
    </span>
  );
}

export default Orb;

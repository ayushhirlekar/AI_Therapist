/**
 * Turn-taking for a spoken conversation.
 *
 * This decides, from the microphone level alone, when someone has started
 * talking, when they have finished their turn, and when they are talking over
 * a reply and want to interrupt it.
 *
 * It lives apart from the component on purpose. The old version was a dozen
 * lines tangled inside a requestAnimationFrame callback with timers held in
 * refs, which meant the one part of a call that decides whether it feels
 * natural could not be tested at all. Here it is a pure state machine: feed
 * it levels and timestamps, read the events out.
 *
 * Nothing here touches the DOM, audio APIs or React.
 */

/** Everything tunable about how the conversation feels. */
export const DEFAULTS = {
  /** Level that counts as speech starting. */
  startLevel: 25,
  /** Level below which we consider the person to have stopped. Lower than
   *  startLevel on purpose: hysteresis, so a wavering voice near the
   *  threshold does not flip the state every frame. */
  stopLevel: 18,
  /** How long a pause must last to end a turn.
   *
   *  The single number that decides whether the conversation feels alive or
   *  sluggish, and the easiest one to set too low. People pause mid-thought
   *  constantly, especially about something difficult, and a turn that ends
   *  on a breath gets cut off mid-sentence.
   *
   *  1500ms (the original) was safe but read as a hold queue. 650ms was
   *  responsive and cut people off. 1200ms leaves room to think while still
   *  answering noticeably sooner than the original did. */
  silenceMs: 1200,
  /** A turn shorter than this is a cough, a click or a door. Discarded
   *  rather than sent, which saves a pointless round trip and stops the
   *  reply being to nothing. Kept low, because "yeah" and "no" are real
   *  answers and must not be thrown away. */
  minSpeechMs: 250,
  /** Level needed to interrupt a reply in progress. Deliberately higher
   *  than startLevel: the microphone also hears the reply coming out of the
   *  speakers, and echo cancellation does not remove all of it. */
  bargeInLevel: 38,
  /** And it must be sustained, so a cough over a reply does not cut it off. */
  bargeInMs: 250,
};

export const IDLE = 'idle';
export const SPEAKING = 'speaking';

/**
 * @param {object} [options] overrides for DEFAULTS
 * @returns a detector with `feed`, `reset`, `state` and `config`
 */
export function createTurnDetector(options = {}) {
  const config = { ...DEFAULTS, ...options };

  let state = IDLE;
  let speechStartedAt = 0;
  let quietSince = 0;
  let loudSince = 0;
  // Latched once a reply has been interrupted, so continuing to talk does
  // not fire again and again while the caller is still tearing the playback
  // down. Cleared when the reply is no longer playing.
  let interrupted = false;

  /**
   * Advance the machine one frame.
   *
   * @param {number} level  current microphone level
   * @param {number} now    monotonic milliseconds
   * @param {object} status what the app is doing right now
   * @param {boolean} status.replying a reply is being spoken aloud
   * @param {boolean} status.thinking waiting on the server
   * @param {boolean} status.paused   the microphone is off
   * @returns {null | {type: 'start'|'end'|'discard'|'bargein', durationMs?: number}}
   */
  function feed(level, now, status = {}) {
    const { replying = false, thinking = false, paused = false } = status;

    if (paused) {
      state = IDLE;
      quietSince = 0;
      loudSince = 0;
      return null;
    }

    // --- Interrupting a reply ------------------------------------------
    // Only while the reply is audible. During `thinking` there is nothing to
    // interrupt and the person is better served by their words being kept,
    // so that case falls through to normal onset detection below.
    if (replying) {
      if (interrupted) return null;

      if (level > config.bargeInLevel) {
        if (!loudSince) loudSince = now;
        if (now - loudSince >= config.bargeInMs) {
          loudSince = 0;
          interrupted = true;
          state = IDLE;
          return { type: 'bargein' };
        }
      } else {
        loudSince = 0;
      }
      return null;
    }
    loudSince = 0;
    interrupted = false;

    // --- Onset ---------------------------------------------------------
    if (state === IDLE) {
      if (!thinking && level > config.startLevel) {
        state = SPEAKING;
        speechStartedAt = now;
        quietSince = 0;
        return { type: 'start' };
      }
      return null;
    }

    // --- End of turn ---------------------------------------------------
    if (level > config.stopLevel) {
      // Still talking; any pause that had begun does not count.
      quietSince = 0;
      return null;
    }

    if (!quietSince) {
      quietSince = now;
      return null;
    }

    if (now - quietSince < config.silenceMs) return null;

    const durationMs = quietSince - speechStartedAt;
    state = IDLE;
    quietSince = 0;

    // Too brief to be speech. Reported separately so the caller can throw
    // the clip away instead of sending it.
    if (durationMs < config.minSpeechMs) {
      return { type: 'discard', durationMs };
    }
    return { type: 'end', durationMs };
  }

  function reset() {
    state = IDLE;
    speechStartedAt = 0;
    quietSince = 0;
    loudSince = 0;
    interrupted = false;
  }

  return {
    feed,
    reset,
    get state() {
      return state;
    },
    config,
  };
}

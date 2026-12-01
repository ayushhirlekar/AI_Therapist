/**
 * Turn-taking tests, written as conversational situations rather than unit
 * assertions, because that is what actually goes wrong in a call: being cut
 * off mid-thought, a cough triggering a reply, not being able to interrupt.
 *
 * `play` feeds the detector a sequence of (level, duration) segments at a
 * fixed frame rate and collects what came out, so each test reads as the
 * shape of a real utterance.
 */
import { createTurnDetector, DEFAULTS, IDLE, SPEAKING } from './turnTaking';

const FRAME_MS = 16; // ~60fps, as requestAnimationFrame delivers

/**
 * @param detector
 * @param segments [{ level, ms }] the shape of what the mic heard
 * @param status   what the app is doing throughout
 */
function play(detector, segments, status = {}) {
  const events = [];
  let now = 0;
  for (const { level, ms } of segments) {
    for (let elapsed = 0; elapsed < ms; elapsed += FRAME_MS) {
      const event = detector.feed(level, now, status);
      if (event) events.push({ ...event, at: now });
      now += FRAME_MS;
    }
  }
  return events;
}

const LOUD = DEFAULTS.startLevel + 15;
const QUIET = 2;
// Long enough to end a turn whatever silenceMs is tuned to, so these tests
// describe behaviour rather than restating the current numbers.
const PAUSE = DEFAULTS.silenceMs + 300;

describe('ending a turn', () => {
  test('a sentence followed by a pause ends the turn', () => {
    const d = createTurnDetector();
    const events = play(d, [
      { level: QUIET, ms: 200 },
      { level: LOUD, ms: 1500 },
      { level: QUIET, ms: PAUSE },
    ]);

    expect(events.map((e) => e.type)).toEqual(['start', 'end']);
    expect(d.state).toBe(IDLE);
  });

  test('the turn ends about one silence-window after the voice stops', () => {
    const d = createTurnDetector();
    const events = play(d, [
      { level: LOUD, ms: 1000 },
      { level: QUIET, ms: PAUSE },
    ]);

    const end = events.find((e) => e.type === 'end');
    // Speech stopped at 1000ms; the turn should end ~silenceMs later.
    expect(end.at).toBeGreaterThanOrEqual(1000 + DEFAULTS.silenceMs);
    expect(end.at).toBeLessThan(1000 + DEFAULTS.silenceMs + 100);
  });

  test('a mid-thought pause does NOT end the turn', () => {
    // The thing people hate: "I guess I just feel... [thinks] ...tired."
    const d = createTurnDetector();
    const events = play(d, [
      { level: LOUD, ms: 900 },
      { level: QUIET, ms: DEFAULTS.silenceMs - 200 }, // shorter than silenceMs
      { level: LOUD, ms: 900 },
      { level: QUIET, ms: PAUSE },
    ]);

    expect(events.filter((e) => e.type === 'end')).toHaveLength(1);
    expect(events.map((e) => e.type)).toEqual(['start', 'end']);
  });

  test('several pauses in one rambling turn still make one turn', () => {
    const d = createTurnDetector();
    const segments = [];
    for (let i = 0; i < 4; i += 1) {
      segments.push({ level: LOUD, ms: 700 });
      segments.push({ level: QUIET, ms: DEFAULTS.silenceMs - 300 });
    }
    segments.push({ level: QUIET, ms: PAUSE });

    const events = play(d, segments);
    expect(events.map((e) => e.type)).toEqual(['start', 'end']);
  });
});

describe('ignoring what is not speech', () => {
  test('room noise below the start level never starts a turn', () => {
    const d = createTurnDetector();
    const events = play(d, [{ level: DEFAULTS.startLevel - 5, ms: 4000 }]);

    expect(events).toEqual([]);
    expect(d.state).toBe(IDLE);
  });

  test('a cough is discarded rather than sent', () => {
    const d = createTurnDetector();
    const events = play(d, [
      { level: LOUD, ms: 120 }, // shorter than minSpeechMs
      { level: QUIET, ms: PAUSE },
    ]);

    expect(events.map((e) => e.type)).toEqual(['start', 'discard']);
    expect(events.find((e) => e.type === 'discard').durationMs)
      .toBeLessThan(DEFAULTS.minSpeechMs);
  });

  test('a real short answer is kept', () => {
    // "No." is a legitimate turn and must not be thrown away.
    const d = createTurnDetector();
    const events = play(d, [
      { level: LOUD, ms: 500 },
      { level: QUIET, ms: PAUSE },
    ]);

    expect(events.map((e) => e.type)).toEqual(['start', 'end']);
  });
});

describe('interrupting a reply', () => {
  test('talking over a reply interrupts it', () => {
    const d = createTurnDetector();
    const events = play(
      d,
      [{ level: DEFAULTS.bargeInLevel + 10, ms: 600 }],
      { replying: true }
    );

    expect(events.map((e) => e.type)).toEqual(['bargein']);
  });

  test('the reply leaking into the mic does not interrupt itself', () => {
    // Echo cancellation leaves some of the reply audible. Below the
    // barge-in bar, it must be ignored.
    const d = createTurnDetector();
    const events = play(
      d,
      [{ level: DEFAULTS.bargeInLevel - 6, ms: 4000 }],
      { replying: true }
    );

    expect(events).toEqual([]);
  });

  test('a brief noise over a reply does not interrupt it', () => {
    const d = createTurnDetector();
    const events = play(
      d,
      [
        { level: DEFAULTS.bargeInLevel + 10, ms: 120 }, // under bargeInMs
        { level: QUIET, ms: 400 },
      ],
      { replying: true }
    );

    expect(events).toEqual([]);
  });

  test('speaking while NEO is thinking is captured, not discarded', () => {
    // There is no audio to interrupt yet, and the words still matter.
    const d = createTurnDetector();
    const events = play(d, [{ level: LOUD, ms: 100 }], { thinking: true });
    expect(events).toEqual([]);

    // Once it is no longer thinking, the same speech starts a turn.
    const after = play(d, [{ level: LOUD, ms: 100 }], {});
    expect(after.map((e) => e.type)).toEqual(['start']);
  });
});

describe('pausing the microphone', () => {
  test('a paused mic produces nothing and resets the state', () => {
    const d = createTurnDetector();
    play(d, [{ level: LOUD, ms: 500 }]);
    expect(d.state).toBe(SPEAKING);

    const events = play(d, [{ level: LOUD, ms: 2000 }], { paused: true });
    expect(events).toEqual([]);
    expect(d.state).toBe(IDLE);
  });

  test('unpausing starts cleanly rather than finishing the old turn', () => {
    const d = createTurnDetector();
    play(d, [{ level: LOUD, ms: 500 }]);
    play(d, [{ level: QUIET, ms: 100 }], { paused: true });

    const events = play(d, [{ level: QUIET, ms: PAUSE }]);
    expect(events).toEqual([]);
  });
});

describe('tuning', () => {
  test('the silence window is configurable', () => {
    const d = createTurnDetector({ silenceMs: 200 });
    const events = play(d, [
      { level: LOUD, ms: 600 },
      { level: QUIET, ms: 400 },
    ]);
    const end = events.find((e) => e.type === 'end');
    expect(end.at).toBeLessThan(600 + 300);
  });

  test('back-to-back turns both register', () => {
    const d = createTurnDetector();
    const events = play(d, [
      { level: LOUD, ms: 600 },
      { level: QUIET, ms: PAUSE },
      { level: LOUD, ms: 600 },
      { level: QUIET, ms: PAUSE },
    ]);

    expect(events.map((e) => e.type)).toEqual(['start', 'end', 'start', 'end']);
  });
});

describe('interrupting only fires once', () => {
  test('talking right through a reply interrupts it exactly once', () => {
    // Otherwise the caller is told to stop playback over and over while it
    // is still stopping.
    const d = createTurnDetector();
    const events = play(
      d,
      [{ level: DEFAULTS.bargeInLevel + 10, ms: 3000 }],
      { replying: true }
    );

    expect(events.map((e) => e.type)).toEqual(['bargein']);
  });

  test('the next reply can be interrupted again', () => {
    const d = createTurnDetector();
    const loud = [{ level: DEFAULTS.bargeInLevel + 10, ms: 600 }];

    expect(play(d, loud, { replying: true }).map((e) => e.type)).toEqual(['bargein']);
    // Reply finished, so the latch clears.
    play(d, [{ level: QUIET, ms: 100 }], {});
    expect(play(d, loud, { replying: true }).map((e) => e.type)).toEqual(['bargein']);
  });
});

describe('carrying straight on after a turn ends', () => {
  test('resuming immediately starts a new turn rather than being swallowed', () => {
    // This is the sequence that used to lose speech. The detector ends a
    // turn, the component stops the recorder, and the person simply keeps
    // talking -- so a new turn begins while MediaRecorder is still
    // delivering the previous one. The detector must report both.
    const d = createTurnDetector();
    const events = play(d, [
      { level: LOUD, ms: 800 },
      { level: QUIET, ms: PAUSE },   // turn one ends here
      { level: LOUD, ms: 800 },      // ...and they carry straight on
      { level: QUIET, ms: PAUSE },
    ]);

    expect(events.map((e) => e.type)).toEqual(['start', 'end', 'start', 'end']);

    // And the second turn must not be reported as too short to send.
    const ends = events.filter((e) => e.type === 'end');
    expect(ends).toHaveLength(2);
    ends.forEach((e) => expect(e.durationMs).toBeGreaterThan(DEFAULTS.minSpeechMs));
  });

  test('a short answer straight after a long one is still kept', () => {
    const d = createTurnDetector();
    const events = play(d, [
      { level: LOUD, ms: 1500 },
      { level: QUIET, ms: PAUSE },
      { level: LOUD, ms: 300 },      // "yeah."
      { level: QUIET, ms: PAUSE },
    ]);

    expect(events.map((e) => e.type)).toEqual(['start', 'end', 'start', 'end']);
  });
});

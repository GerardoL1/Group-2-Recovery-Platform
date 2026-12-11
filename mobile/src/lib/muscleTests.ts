/**
 * Layer 2 data contract: the EMG muscle tests (a 6-second hold before a workout, after it, and the next
 * morning) and the pure logic the screens need. No imports, so scripts/check-convert.js can test it.
 * Fatigue is how much higher the muscle signal is during the hold than in the before test.
 */
export type TestWhen = 'before' | 'after' | 'next_morning';
export type TestSource = 'demo' | 'device' | 'import';

export type MuscleTest = {
  id: string;
  tester_id: string;
  workout_id: string | null; // null for a before test not linked to a workout yet
  when: TestWhen;
  muscle: string; // like "quads"
  side: Side;
  recorded_at: string; // local time, "2026-09-29T18:05"
  hold_seconds: number;
  load: string;
  position: string;
  signal_mode?: 'envelope' | 'raw_emg';
  recovery_score?: number | null;
  recovery_note?: string | null;
  env_mean: number;
  env_slope_per_s: number;
  vs_before_pct: number | null; // null for the before test
  quality_ok: boolean;
  quality_note: string | null;
  source: TestSource;
  // Before tests only: what the person said they'd train. The workout itself is made later, with real times.
  planned?: { name: string; date: string } | null;
};

export type MuscleTestSchedule = {
  before?: MuscleTest;
  after?: MuscleTest;
  next_morning?: MuscleTest;
  next_due: 'after' | 'next_morning' | null;
  next_due_by?: string; // local time, the next-morning test is due by 10 am the day after the after test
};

/** One point of the live signal while holding, about 50 a second. level is 0 to 1. */
export type LiveSample = { t_ms: number; level: number };

// The raw EMG test: rest 2 s, hold 6 s, relax 2 s
export const HOLD_SECONDS = 6;
export const REST_SECONDS = 2;
export const RELAX_SECONDS = 2;
export const TEST_SETUP = { position: 'Same position each test', load: 'Body weight' };

export type TestMuscle = 'quads' | 'biceps' | 'triceps' | 'chest' | 'lats';
export type Side = 'left' | 'right';
const PRESS = 'Press firmly for 10 seconds so both pads touch the skin.';
// The muscles the patch can test, with where it goes. Values match the body map's names.
export const TEST_MUSCLES: { value: TestMuscle; label: string; said: string; place: string[] }[] = [
  { value: 'quads', label: 'Quads', said: 'quads', place: [
    'Clean and dry the skin on the front of your thigh.',
    'Stick it lengthwise, halfway between hip and knee, on the middle of the thigh.', PRESS] },
  { value: 'biceps', label: 'Biceps', said: 'biceps', place: [
    'Clean and dry the skin on the front of your upper arm.',
    'Stick it lengthwise on the middle of the biceps, halfway between the front of the shoulder and the elbow crease.',
    PRESS] },
  { value: 'triceps', label: 'Triceps', said: 'triceps', place: [
    'Clean and dry the skin on the back of your upper arm.',
    'Stick it lengthwise, halfway between the back of the shoulder and the elbow, a little toward the outside.',
    PRESS] },
  { value: 'chest', label: 'Chest', said: 'chest muscles', place: [
    'Clean and dry the skin on the front of your chest.',
    'Stick it on the chest muscle, about 3 finger widths below the middle of the collarbone, pointing toward the armpit.',
    PRESS] },
  { value: 'lats', label: 'Back', said: 'back muscles', place: [
    'Clean and dry the skin on the side of your back, below the armpit. Someone else may need to place it.',
    'Stick it about 4 finger widths below the armpit, angled up toward the armpit.', PRESS] },
];
export const muscleLabel = (m: string) => TEST_MUSCLES.find((x) => x.value === m)?.label ?? m;
/** How a sentence names it: "your chest muscles are tired". */
export const muscleSaid = (m: string) => TEST_MUSCLES.find((x) => x.value === m)?.said ?? m;
export const isTestMuscle = (m: unknown): m is TestMuscle => TEST_MUSCLES.some((x) => x.value === m);
/** "Left quads, marked spot". Kept the same for quads so old before tests still match. */
export const patchSpot = (side: Side, muscle: string) =>
  `${side === 'left' ? 'Left' : 'Right'} ${muscleLabel(muscle).toLowerCase()}, marked spot`;
// A before test linked to a workout has to be from this long before it started, at most.
export const LINK_WINDOW_HOURS = 4;
const NEXT_MORNING_BY_HOUR = 10;

export const STEP: Record<TestWhen, number> = { before: 1, after: 2, next_morning: 3 };

const pad = (n: number) => String(n).padStart(2, '0');
const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];

/** "2026-09-29T18:05" for a moment, in the phone's own time zone. */
export const localIso = (d: Date) =>
  `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
const parse = (iso: string) => {
  const [date, time = '00:00'] = iso.split('T');
  const [y, m, d] = date.split('-').map(Number);
  const [h, mi] = time.split(':').map(Number);
  return new Date(y, m - 1, d, h, mi);
};

/** "6:05 pm" */
export function clockText(iso: string): string {
  const d = parse(iso);
  const h = d.getHours();
  return `${h % 12 === 0 ? 12 : h % 12}:${pad(d.getMinutes())} ${h < 12 ? 'am' : 'pm'}`;
}
/** "Mon 6:05 pm" */
export const dayClockText = (iso: string) => `${DAYS[parse(iso).getDay()]} ${clockText(iso)}`;

/** "+21%" for the big figure. */
export const pctText = (pct: number) => `${pct > 0 ? '+' : pct < 0 ? 'âˆ’' : ''}${Math.abs(Math.round(pct))}%`;
/** "21% harder" or "5% easier", for rows. */
export function harderText(pct: number): string {
  const n = Math.abs(Math.round(pct));
  return pct < 0 ? `${n}% easier` : `${n}% harder`;
}

/** The three tests of one workout in their slots, and which one comes next. The newest of each kind wins. */
export function scheduleFor(tests: MuscleTest[]): MuscleTestSchedule {
  const s: MuscleTestSchedule = { next_due: null };
  for (const t of [...tests].sort((a, b) => a.recorded_at.localeCompare(b.recorded_at))) s[t.when] = t;
  if (!s.after) s.next_due = 'after';
  else if (!s.next_morning) {
    s.next_due = 'next_morning';
    const by = parse(s.after.recorded_at);
    by.setDate(by.getDate() + 1);
    by.setHours(NEXT_MORNING_BY_HOUR, 0, 0, 0);
    s.next_due_by = localIso(by);
  }
  return s;
}

/**
 * Before tests that could belong to a workout starting at this local time: not linked yet, and taken in the
 * hours just before it. Newest first, so the closest one is offered first.
 */
export function linkableBefore(tests: MuscleTest[], workoutStartLocal: string): MuscleTest[] {
  const start = parse(workoutStartLocal).getTime();
  return tests
    .filter((t) => t.when === 'before' && t.workout_id === null)
    .filter((t) => {
      const at = parse(t.recorded_at).getTime();
      return at <= start && start - at <= LINK_WINDOW_HOURS * 3600_000;
    })
    .sort((a, b) => b.recorded_at.localeCompare(a.recorded_at));
}

// Placeholder recovery rule until the team decides it (docs/open_decisions.md, "Muscle recovery").
export const FATIGUED_FROM_PCT = 15;
export const RECOVERING_FROM_PCT = 5;
export const READY_HOURS_PER_PCT = 2;

export type Recovery = { level: 'fatigued' | 'recovering' | 'ready'; pct: number; tested_at: string; ready_at: string };

/**
 * Where a tested muscle is now: from the next-morning test if there is one, else the after test. It's ready again
 * READY_HOURS_PER_PCT hours per % after that test (+21% is about 42 h), and ready once that time has passed.
 * Null before there's an after test.
 */
export function recoveryOf(s: MuscleTestSchedule, now: Date): Recovery | null {
  const latest = s.next_morning ?? s.after;
  if (!latest || latest.vs_before_pct === null) return null;
  const pct = latest.vs_before_pct;
  const ready = parse(latest.recorded_at);
  ready.setMinutes(ready.getMinutes() + Math.max(0, pct) * READY_HOURS_PER_PCT * 60);
  const level = ready <= now || pct < RECOVERING_FROM_PCT ? 'ready' : pct >= FATIGUED_FROM_PCT ? 'fatigued' : 'recovering';
  return { level, pct, tested_at: latest.recorded_at, ready_at: localIso(ready) };
}

// shortcut: score bands picked for the demo, revisit once the muscle model is checked on real testers
export const levelOfScore = (score: number): Recovery['level'] =>
  score < 50 ? 'fatigued' : score < 75 ? 'recovering' : 'ready';

/** "Ready in ~30 h", or "Ready now". */
export function readyText(r: Recovery, now: Date): string {
  const hours = Math.ceil((parse(r.ready_at).getTime() - now.getTime()) / 3600_000);
  return r.level === 'ready' || hours <= 0 ? 'Ready now' : `Ready in ~${hours} h`;
}

/** Before tests taken on this date and not linked to a workout yet, newest first, to pick in Log a workout. */
export function beforeTestsOn(tests: MuscleTest[], date: string): MuscleTest[] {
  return tests
    .filter((t) => t.when === 'before' && t.workout_id === null && t.recorded_at.startsWith(`${date}T`))
    .sort((a, b) => b.recorded_at.localeCompare(a.recorded_at));
}

/** A before test has to come before the workout it's linked to, or "after vs before" means nothing. */
export const testBeforeStart = (t: MuscleTest, startLocal: string) => t.recorded_at <= startLocal;

/** The plan from a before test taken on this date and not linked yet, newest first, for Log a workout. */
export function todaysPlan(tests: MuscleTest[], date: string): { name: string; date: string } | null {
  const t = tests
    .filter((x) => x.when === 'before' && x.workout_id === null && x.planned?.date === date)
    .sort((a, b) => b.recorded_at.localeCompare(a.recorded_at))[0];
  return t?.planned ?? null;
}

/** Only demo results carry the "Demo data, not from a sensor" line. */
export const isDemo = (tests: (MuscleTest | undefined)[]) => tests.some((t) => t?.source === 'demo');

/**
 * The fake signal for the demo: quiet during the rest, a rise when the hold starts, a slow upward drift as the
 * muscle tires, then quiet again when relaxing. noise is a 0 to 1 random number, so tests are repeatable.
 */
export function demoLevel(t_ms: number, noise: number, drift = 0.25): number {
  const s = t_ms / 1000;
  if (s < REST_SECONDS || s >= REST_SECONDS + HOLD_SECONDS) return 0.05 + noise * 0.04;
  const into = s - REST_SECONDS;
  const rise = Math.min(1, into / 1.5);
  return Math.min(1, 0.35 * rise + drift * (into / HOLD_SECONDS) + noise * 0.08);
}

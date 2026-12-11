/**
 * Checks src/health/convert.ts (HealthKit sample -> server upload) and src/lib/weight.ts (kg and lb)
 * without an iPhone.
 * Uses the TypeScript compiler the app already has, so no test framework is needed.
 *
 *   npm test
 */
// A time zone with clock changes, so date maths that assumes 24-hour days fails here and in CI (which runs in UTC).
process.env.TZ = 'America/Chicago';
const assert = require('assert');
const fs = require('fs');
const Module = require('module');
const path = require('path');
const ts = require('typescript');

function load(...parts) {
  const file = path.join(__dirname, '..', 'src', ...parts);
  const js = ts.transpileModule(fs.readFileSync(file, 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  }).outputText;
  const m = new Module(file);
  // App files import each other without the .ts ending, so those are loaded the same way.
  m.require = (id) => (id.startsWith('.')
    ? load(path.relative(path.join(__dirname, '..', 'src'), path.resolve(path.dirname(file), id + '.ts')))
    : require(id));
  m._compile(js, file);
  return m.exports;
}
const c = load('health', 'convert.ts');
const w = load('lib', 'weight.ts');
const s = load('lib', 'sweat.ts');
const lw = load('lib', 'logWorkout.ts');
const mt = load('lib', 'muscleTests.ts');
const ms = load('lib', 'muscleTestSource.ts');
const ci = load('lib', 'checkin.ts');
const us = load('lib', 'usbSerial.ts');

const checks = {
  'muscle tests land in the right schedule slot': () => {
    const t = (id, when, at, pct) => ({ id, when, recorded_at: at, vs_before_pct: pct, workout_id: 'w', source: 'demo' });
    let s = mt.scheduleFor([t('b', 'before', '2026-09-29T18:05', null)]);
    assert.deepStrictEqual([s.before.id, s.after, s.next_due], ['b', undefined, 'after']);
    s = mt.scheduleFor([t('a', 'after', '2026-09-29T19:15', 21), t('b', 'before', '2026-09-29T18:05', null)]);
    assert.deepStrictEqual([s.after.id, s.next_due, s.next_due_by], ['a', 'next_morning', '2026-09-30T10:00']);
    s = mt.scheduleFor([t('b', 'before', '2026-09-29T18:05', null), t('a', 'after', '2026-09-29T19:15', 21),
      t('n', 'next_morning', '2026-09-30T07:50', 8)]);
    assert.deepStrictEqual([s.next_morning.id, s.next_due], ['n', null]);
    assert.deepStrictEqual([mt.pctText(21), mt.harderText(21), mt.harderText(-5), mt.clockText('2026-09-29T18:05')],
      ['+21%', '21% harder', '5% easier', '6:05 pm']);
  },
  'a before test links only to a workout starting within 4 hours after it': () => {
    const before = (id, at, workout_id = null) => ({ id, when: 'before', recorded_at: at, workout_id });
    const all = [before('early', '2026-10-01T12:00'), before('close', '2026-10-01T17:30'),
      before('taken', '2026-10-01T17:40', 'other'), before('after-start', '2026-10-01T18:20')];
    assert.deepStrictEqual(mt.linkableBefore(all, '2026-10-01T18:10').map((x) => x.id), ['close']);
  },
  'the demo source gives the right shapes and only demo results say so': async () => {
    const before = await ms.demoSource.finishHold('before', 'sam', 'w1');
    const after = await ms.demoSource.finishHold('after', 'sam', 'w1');
    assert.deepStrictEqual([before.vs_before_pct, before.workout_id, after.vs_before_pct, after.workout_id, after.source],
      [null, null, 21, 'w1', 'demo']);
    assert.strictEqual(after.hold_seconds, 30);
    ms.demoSettings.weakSignal = true;
    assert.strictEqual((await ms.demoSource.finishHold('after', 'sam', 'w1')).quality_ok, false);
    ms.demoSettings.weakSignal = false;
    assert.strictEqual(mt.isDemo([after]), true);
    assert.strictEqual(mt.isDemo([{ ...after, source: 'device' }, undefined]), false);
    assert.strictEqual(ms.demoSource.listForWorkout('demo-sam', 'demo-legs-0929').length, 2);
  },
  "Sam's demo tests follow Sam's demo clock: Fatigued, or Recovering with the morning test": () => {
    const now = new Date(ms.DEMO_CLOCK);
    const seeded = ms.demoSeed();
    let r = mt.recoveryOf(mt.scheduleFor(seeded), now);
    assert.deepStrictEqual([r.level, mt.readyText(r, now)], ['fatigued', 'Ready in ~5 h']);
    r = mt.recoveryOf(mt.scheduleFor([...seeded, ms.demoMorning()]), now);
    assert.deepStrictEqual([r.level, mt.readyText(r, now)], ['recovering', 'Ready in ~2 h']);
    // The demo clock is only Sam's. Everyone else gets the real one.
    assert.strictEqual(ms.nowFor('tester1').getFullYear(), new Date().getFullYear());
    assert.ok(Math.abs(ms.nowFor('demo-sam') - now) < 60_000);
  },
  'USB lines split across chunks, notes and junk are read right': () => {
    const p = us.newParser();
    let r = us.feed(p, 'garbage from the bootloader\n#ready\n1000,12');
    assert.deepStrictEqual([r.samples, r.ready, p.malformed], [[], true, 1]);
    r = us.feed(p, '\r\n2000,1023\n3000,1024\n1500,5\n4000,x\n,\n\n5000,7\n');
    assert.deepStrictEqual(r.samples, [{ t_us: 1000, adc: 12 }, { t_us: 2000, adc: 1023 }, { t_us: 5000, adc: 7 }]);
    assert.strictEqual(p.malformed, 5); // 1024 too high, 1500 backwards, x, a lone comma, plus the bootloader line
    us.feed(p, '1'.repeat(80)); // a line that never ends is dropped
    assert.strictEqual(p.malformed, 6);
  },
  'the Arduino clock rolling over keeps counting up': () => {
    const p = us.newParser();
    const r = us.feed(p, '4294966000,1\n4294967000,2\n704,3\n');
    assert.deepStrictEqual(r.samples.map((s) => s.t_us), [4294966000, 4294967000, 4294967296 + 704]);
  },
  'USB stats count rate, gaps and clipping': () => {
    const st = us.newStats();
    const samples = [];
    for (let i = 0; i < 2000; i += 1) samples.push({ t_us: i * 1000 + (i >= 1500 ? 5000 : 0), adc: i === 10 ? 1021 : 300 });
    us.addSamples(st, samples);
    assert.deepStrictEqual([st.count, st.gaps, st.clipped, st.min, st.max, st.current], [2000, 1, 1, 300, 1021, 300]);
    assert.ok(Math.abs(st.rate_hz - 995) < 10, st.rate_hz);
    assert.strictEqual(us.signalQuality(st), 'Good');
    assert.strictEqual(us.signalQuality({ ...st, rate_hz: 600 }), 'Poor');
    assert.strictEqual(us.toCsv(samples.slice(0, 2)), 'time_us,adc\n0,300\n1000,300\n');
  },
  'Log a workout offers the unlinked before tests of its date': () => {
    const b = (id, at, workout_id = null) => ({ id, when: 'before', recorded_at: at, workout_id });
    const tests = [b('yesterday', '2026-11-03T18:00'), b('morning', '2026-11-04T07:30'), b('linked', '2026-11-04T08:00', 'w1'),
      b('evening', '2026-11-04T17:45'), { ...b('after', '2026-11-04T19:00'), when: 'after' }];
    assert.deepStrictEqual(mt.beforeTestsOn(tests, '2026-11-04').map((t) => t.id), ['evening', 'morning']);
    assert.strictEqual(mt.testBeforeStart(tests[3], '2026-11-04T18:00'), true);
    assert.strictEqual(mt.testBeforeStart(tests[3], '2026-11-04T17:30'), false);
  },
  'a planned workout from a before test taken today fills in Log a workout': () => {
    const b = (id, at, planned, workout_id = null) => ({ id, when: 'before', recorded_at: at, planned, workout_id });
    const tests = [b('old', '2026-11-03T18:00', { name: 'Run', date: '2026-11-03' }),
      b('linked', '2026-11-04T07:00', { name: 'Ride', date: '2026-11-04' }, 'w1'),
      b('early', '2026-11-04T08:00', { name: 'Upper body', date: '2026-11-04' }),
      b('late', '2026-11-04T17:00', { name: 'Leg day', date: '2026-11-04' }), b('none', '2026-11-04T18:00', null)];
    assert.deepStrictEqual(mt.todaysPlan(tests, '2026-11-04'), { name: 'Leg day', date: '2026-11-04' });
    assert.strictEqual(mt.todaysPlan(tests, '2026-11-05'), null);
  },
  'the placeholder recovery rule: level from the newest test, ready time from its %': () => {
    const t = (when, at, pct) => ({ when, recorded_at: at, vs_before_pct: pct });
    const after = mt.scheduleFor([t('before', '2026-09-29T18:05', null), t('after', '2026-09-29T19:15', 21)]);
    const night = new Date(2026, 8, 29, 22, 0);
    let r = mt.recoveryOf(after, night);
    assert.deepStrictEqual([r.level, r.pct, r.ready_at], ['fatigued', 21, '2026-10-01T13:15']);
    assert.strictEqual(mt.readyText(r, night), 'Ready in ~40 h');
    const morning = mt.scheduleFor([t('before', '2026-09-29T18:05', null), t('after', '2026-09-29T19:15', 21),
      t('next_morning', '2026-09-30T07:50', 8)]);
    r = mt.recoveryOf(morning, new Date(2026, 8, 30, 8, 0));
    assert.deepStrictEqual([r.level, r.pct], ['recovering', 8]);
    r = mt.recoveryOf(morning, new Date(2026, 9, 5, 8, 0));
    assert.deepStrictEqual([r.level, mt.readyText(r, new Date(2026, 9, 5, 8, 0))], ['ready', 'Ready now']);
    assert.strictEqual(mt.recoveryOf(mt.scheduleFor([t('before', '2026-09-29T18:05', null)]), night), null);
  },
  'each muscle has placement steps, and quads keep the old patch label so saved tests still match': () => {
    assert.deepStrictEqual(mt.TEST_MUSCLES.map((m) => m.value), ['quads', 'biceps', 'triceps', 'chest', 'lats']);
    assert.ok(mt.TEST_MUSCLES.every((m) => m.place.length === 3));
    assert.strictEqual(mt.patchSpot('left', 'quads'), 'Left quads, marked spot');
    assert.strictEqual(mt.patchSpot('right', 'lats'), 'Right back, marked spot');
    assert.strictEqual(mt.muscleSaid('chest'), 'chest muscles');
  },
  'a recovery score picks the body map colour': () => {
    assert.strictEqual(mt.levelOfScore(49.1), 'fatigued');
    assert.strictEqual(mt.levelOfScore(50), 'recovering');
    assert.strictEqual(mt.levelOfScore(75), 'ready');
  },
  'the signal rises for the 6-second hold, drops when relaxing, and the test lasts 10 seconds': () => {
    assert.ok(mt.demoLevel(1000, 0.5) < 0.1);
    assert.ok(mt.demoLevel(4000, 0.5) > 0.3);
    assert.ok(mt.demoLevel(7500, 0.5) > mt.demoLevel(4000, 0.5));
    assert.ok(mt.demoLevel(9000, 0.5) < 0.1);
    assert.strictEqual(ms.TEST_MS, 10000);
  },
  'a logged workout reports every problem at once': () => {
    const now = new Date(2026, 9, 1, 8, 30);
    assert.deepStrictEqual(lw.checkWorkout({ name: ' ', date: '2026-10-01', time: '09:00', length: '0' }, now), {
      name: 'Type a name for the workout.',
      length: 'Type a length between 1 and 1,440 minutes.',
      time: 'The workout can’t start in the future.',
    });
    assert.deepStrictEqual(lw.checkWorkout({ name: 'Leg day', date: '2026-10-01', time: '', length: '45' }, now),
      { time: 'Pick a start time.' });
    for (const bad of ['1441', '4.5', '-3', 'abc', '']) {
      assert.ok(lw.checkWorkout({ name: 'Run', date: '2026-09-30', time: '18:10', length: bad }, now).length, bad);
    }
    assert.deepStrictEqual(lw.checkWorkout({ name: 'Run', date: '2026-09-30', time: '18:10', length: '1440' }, now), {});
  },
  'a logged workout keeps each end in its own UTC offset': () => {
    // Clocks go back in Chicago at 2 am on 1 Nov 2026, so this workout starts in CDT and ends in CST.
    const b = lw.workoutBody({ name: ' Night run ', date: '2026-11-01', time: '01:30', length: '90' }, 'logged-x');
    assert.strictEqual(b.end_ms - b.start_ms, 90 * 60000);
    assert.deepStrictEqual([b.start_tz_min, b.end_tz_min, b.type, b.source], [-300, -360, 'Night run', 'manual']);
    assert.strictEqual(lw.dateText('2026-10-01'), 'Thu 1 Oct');
    assert.deepStrictEqual([lw.timeText('18:10'), lw.timeText('00:05'), lw.timeText('12:00')], ['6:10 pm', '12:05 am', '12:00 pm']);
  },
  'a check-in needs "How ready" and leaves the rest unanswered': () => {
    const now = new Date(2026, 10, 1, 8, 0);  // the morning after clocks go back in Chicago
    assert.strictEqual(ci.checkinBody(ci.EMPTY_FORM, now, false), null);
    const b = ci.checkinBody({ ...ci.EMPTY_FORM, scales: { ready_to_train: 7, soreness: 4 }, rehydrated: 'fully' }, now, false);
    assert.deepStrictEqual([b.tz_offset_min, b.survey_version, b.answers.ready_to_train, b.answers.soreness], [-360, 'v2', 7, 4]);
    // No workout yesterday, so a leftover rehydrate answer isn't sent. Nothing tapped on the map isn't "none".
    assert.deepStrictEqual([b.answers.rehydrated, b.answers.sore_muscles, b.answers.unusual, b.answers.energy], [null, null, null, null]);
    // The night comes from the person's clock (Today's now_local), not the phone's date.
    assert.strictEqual(ci.nightFor('2026-11-01T08:00'), '2026-10-31');
    assert.strictEqual(ci.nightFor('2026-03-01T00:05'), '2026-02-28');
    assert.strictEqual(ci.nightFor('2026-10-01T08:30'), '2026-09-30');  // a demo clock
  },
  'Change answers fills the form back in, and the summary shows the rating': () => {
    const f = ci.formFrom({ ready_to_train: 7, soreness: 4, energy: null, sore_muscles: ['quads'], unusual: [], rehydrated: null });
    assert.deepStrictEqual(f, { scales: { ready_to_train: 7, soreness: 4 }, sore: ['quads'], unusual: [], rehydrated: null });
    assert.strictEqual(ci.ratingText({ effort: 8, satisfaction: 7 }), 'Effort 8 · Happy 7');
    assert.strictEqual(ci.ratingText({ effort: 8, satisfaction: null }), 'Effort 8');
    assert.strictEqual(ci.ratingText({ effort: null, satisfaction: null }), null);
  },
  'check-in picks: "None" clears the rest, muscles stay in the server order': () => {
    assert.deepStrictEqual(ci.toggleUnusual(['alcohol', 'travel'], 'none'), []);
    assert.deepStrictEqual(ci.toggleUnusual([], 'travel'), ['travel']);
    assert.strictEqual(ci.toggleUnusual([], 'none'), null);
    assert.strictEqual(ci.toggleUnusual(['travel'], 'travel'), null);
    assert.deepStrictEqual(ci.toggleMuscle(['glutes'], 'quads'), ['quads', 'glutes']);
    assert.deepStrictEqual(ci.toggleMuscle(['quads', 'glutes'], 'quads'), ['glutes']);
  },
  'the rehydrate question follows yesterday’s latest workout': () => {
    const now = '2026-10-02T07:00';
    const ws =[{ start_local: '2026-09-30T18:00', type: 'Ride' }, { start_local: '2026-10-01T07:00', type: 'Run' },
      { start_local: '2026-10-01T18:10', type: 'Leg day' }, { start_local: '2026-10-02T06:00', type: 'Swim' }];
    assert.strictEqual(ci.yesterdaysWorkout(ws, now).type, 'Leg day');
    assert.strictEqual(ci.yesterdaysWorkout(ws.slice(3), now), null);
  },
  'UTC offset in a named time zone': () => {
    assert.strictEqual(c.offsetInZone('America/Chicago', Date.UTC(2026, 6, 1, 12)), -300);  // summer
    assert.strictEqual(c.offsetInZone('America/Chicago', Date.UTC(2026, 0, 1, 12)), -360);  // winter
    assert.strictEqual(c.offsetInZone('Asia/Tokyo', Date.UTC(2026, 6, 1, 12)), 540);
    assert.strictEqual(c.offsetInZone('Asia/Kolkata', Date.UTC(2026, 6, 1, 12, 0, 30, 500)), 330);
  },
  'unknown time zone gives null so the caller can fall back': () => {
    assert.strictEqual(c.offsetInZone('Not/AZone', Date.now()), null);
  },
  'a night across the clock change keeps two offsets': () => {
    const night = { uuid: 'a', value: 3, startDate: new Date(Date.UTC(2026, 10, 1, 5)),
      endDate: new Date(Date.UTC(2026, 10, 1, 12)), metadata: { HKTimeZone: 'America/Chicago' },
      sourceRevision: { source: { name: 'Sam’s Apple Watch' } } };
    const s = c.toUploadStage(night);
    assert.deepStrictEqual([s.stage, s.start_tz_min, s.end_tz_min, s.source], ['core', -300, -360, 'Sam’s Apple Watch']);
  },
  'unknown sleep values are skipped': () => {
    assert.strictEqual(c.toUploadStage({ uuid: 'x', value: 99, startDate: new Date(), endDate: new Date() }), null);
  },
  'without HKTimeZone the phone offset at that moment is used': () => {
    const when = '2026-07-01T03:00:00Z';
    const s = c.toUploadSample('heart_rate', { uuid: 'b', quantity: 52, startDate: when, endDate: when });
    assert.strictEqual(s.tz_offset_min, -new Date(when).getTimezoneOffset());
    assert.deepStrictEqual([s.metric, s.value, s.source], ['heart_rate', 52, null]);
  },
  'uploads are split into pieces': () => {
    assert.deepStrictEqual(c.chunks([1, 2, 3, 4, 5], 2), [[1, 2], [3, 4], [5]]);
  },
  'weight shows in the units from Settings': () => {
    assert.strictEqual(w.weightText(72.1, 'imperial'), '159 lb');
    assert.strictEqual(w.weightText(72.1, 'metric'), '72.1 kg');
    assert.strictEqual(w.weightText(null, 'metric'), 'Choose');
    assert.strictEqual(w.weightInput(80, 'metric'), '80');
  },
  'typed weight becomes kg and stays in range': () => {
    assert.deepStrictEqual(w.parseWeight('159', 'imperial'), { kg: 72.1 });
    assert.deepStrictEqual(w.parseWeight('72,5', 'metric'), { kg: 72.5 });
    assert.deepStrictEqual(w.parseWeight('66', 'imperial'), { kg: 30 });  // 29.94 kg, kept inside the server's range
    assert.deepStrictEqual(w.parseWeight('', 'metric'), { kg: null });
    assert.deepStrictEqual(w.parseWeight('15', 'imperial'), { error: 'Type a weight between 66 and 660 lb.' });
    assert.deepStrictEqual(w.parseWeight('abc', 'metric'), { error: 'Type a weight between 30 and 300 kg.' });
  },
  'the heaviest weights still show a value the box accepts': () => {
    assert.strictEqual(w.weightInput(300, 'imperial'), '660');
    assert.deepStrictEqual(w.parseWeight(w.weightInput(300, 'imperial'), 'imperial'), { kg: 299.4 });
  },
  'a trailing or leading dot is fine': () => {
    assert.deepStrictEqual(w.parseWeight('72.', 'metric'), { kg: 72 });
    assert.deepStrictEqual(w.parseWeight('.5', 'metric'), { error: 'Type a weight between 30 and 300 kg.' });
    assert.deepStrictEqual(w.parseWeight('150.', 'imperial'), { kg: 68 });
  },
  'sweat amounts show in the units from Settings': () => {
    assert.deepStrictEqual(s.fluid(640, 'metric'), { value: '640', unit: 'ml' });
    assert.deepStrictEqual(s.fluid(1400, 'metric'), { value: '1.4', unit: 'L' });
    assert.deepStrictEqual(s.fluid(62, 'imperial'), { value: '2.1', unit: 'oz' });
    assert.deepStrictEqual(s.fluid(1400, 'imperial'), { value: '47', unit: 'oz' });
    assert.deepStrictEqual(s.rate(1.45, 'metric'), { value: '1.45', unit: 'L/h' });
    assert.deepStrictEqual(s.rate(1.45, 'imperial'), { value: '49', unit: 'oz/h' });
    assert.deepStrictEqual(s.sodium(1150), { value: '1,150', unit: 'mg' });
  },
  'rehydrate amounts are rounded the way people pour': () => {
    assert.strictEqual(s.about(2100, 'metric'), 'around 2 L');
    assert.strictEqual(s.about(2300, 'metric'), 'around 2.5 L');
    assert.strictEqual(s.about(640, 'metric'), 'around 600 ml');
    assert.strictEqual(s.about(30, 'metric'), 'around 100 ml');
    assert.strictEqual(s.about(2100, 'imperial'), 'around 71 oz');
  },
  'durations and workout times': () => {
    assert.strictEqual(s.duration(35), '35 min');
    assert.strictEqual(s.duration(74), '1 h 14 min');
    assert.strictEqual(s.duration(120), '2 h');
    assert.strictEqual(s.startLabel('2026-09-30T07:05'), 'Wed 30 Sep · 7:05 am');
    assert.strictEqual(s.spanLabel('2026-09-29T18:10', '2026-09-29T19:08'), 'Tue 29 Sep · 6:10–7:08 pm');
    assert.strictEqual(s.spanLabel('2026-09-29T11:30', '2026-09-29T12:15'), 'Tue 29 Sep · 11:30 am–12:15 pm');
    assert.strictEqual(s.sourceText('apple_health'), 'Apple Watch');
    assert.strictEqual(s.sourceText('patch'), 'Added in the app');
  },
  'workouts in this week, last week and by month, newest first': () => {
    const at = (start_local) => ({ start_local });
    const all = ['2026-09-15T18:05', '2026-09-30T18:05', '2026-09-27T10:20', '2026-09-29T18:10', '2025-12-30T08:00']
      .map(at);
    const got = s.sections(all, '2026-10-01T08:30').map((x) => [x.title, x.items.map((w) => w.start_local)]);
    assert.deepStrictEqual(got, [
      ['This week', ['2026-09-30T18:05', '2026-09-29T18:10']],
      ['Last week', ['2026-09-27T10:20']],
      ['September', ['2026-09-15T18:05']],
      ['December 2025', ['2025-12-30T08:00']],
    ]);
    const week = s.lastSevenDays(all, '2026-10-01T08:30').map((w) => w.start_local);
    assert.deepStrictEqual(week, ['2026-09-30T18:05', '2026-09-29T18:10', '2026-09-27T10:20']);
  },
  'amounts just under a litre or 10 oz pick the unit after rounding': () => {
    assert.strictEqual(s.about(960, 'metric'), 'around 1 L');
    assert.strictEqual(s.about(999, 'metric'), 'around 1 L');
    assert.deepStrictEqual(s.fluid(999.5, 'metric'), { value: '1.0', unit: 'L' });
    assert.deepStrictEqual(s.fluid(9.97 * 29.5735, 'imperial'), { value: '10', unit: 'oz' });
  },
  'the last 7 days keep their oldest day when clocks go back': () => {
    // 1 Nov 2026 is 25 hours long in the US. Only matters where the computer running this has that time zone,
    // but the count is by calendar day either way.
    const at = (start_local) => ({ start_local });
    const got = s.lastSevenDays([at('2026-10-30T10:00'), at('2026-10-31T10:00')], '2026-11-05T08:00');
    assert.deepStrictEqual(got.map((w) => w.start_local), ['2026-10-31T10:00', '2026-10-30T10:00']);
  },
  'time ranges show the day change and single moments': () => {
    assert.strictEqual(s.spanLabel('2026-09-29T23:30', '2026-09-30T00:30'), 'Tue 29 Sep · 11:30 pm – Wed 30 Sep 12:30 am');
    assert.strictEqual(s.spanLabel('2026-09-29T08:00', '2026-09-29T08:00'), 'Tue 29 Sep · 8:00 am');
  },
  'future workouts go under Upcoming': () => {
    const got = s.sections([{ start_local: '2026-10-20T08:00' }, { start_local: '2026-09-30T08:00' }], '2026-10-01T08:30');
    assert.deepStrictEqual(got.map((x) => x.title), ['Upcoming', 'This week']);
  },
  'bad numbers and dates show a dash, not NaN': () => {
    assert.deepStrictEqual(s.fluid(NaN, 'metric'), { value: '–', unit: '' });
    assert.deepStrictEqual(s.fluid(-5, 'metric'), { value: '–', unit: '' });
    assert.deepStrictEqual(s.rate(-1, 'imperial'), { value: '–', unit: '' });
    assert.deepStrictEqual(s.sodium(NaN), { value: '–', unit: '' });
    assert.strictEqual(s.about(0, 'metric'), null);
    assert.strictEqual(s.about(NaN, 'imperial'), null);
    assert.strictEqual(s.duration(NaN), '–');
    assert.strictEqual(s.startLabel('not a date'), '–');
    assert.deepStrictEqual(s.sections([{ start_local: 'garbage' }], '2026-10-01T08:30').map((x) => x.title), ['Unknown date']);
  },
  'durations read out in words': () => {
    assert.strictEqual(s.durationWords(74), '1 hour 14 minutes');
    assert.strictEqual(s.durationWords(120), '2 hours');
    assert.strictEqual(s.durationWords(1), '1 minute');
  },
  'no-sweat sessions show breathing loss, muted, with no sodium': () => {
    const dry = { sweat_detected: false, fluid_loss_ml: 27, sweat_rate_l_h: 0.03, sodium_mg: null };
    assert.deepStrictEqual(s.sessionStats(dry, 'metric'), [
      { label: 'Breathing loss', shown: { value: '27', unit: 'ml' }, tone: 'muted' },
      { label: 'Breathing rate', shown: { value: '0.03', unit: 'L/h' }, tone: 'muted' },
    ]);
    const wet = { sweat_detected: true, fluid_loss_ml: 1400, sweat_rate_l_h: 1.45, sodium_mg: null };
    assert.deepStrictEqual(s.sessionStats(wet, 'metric').map((x) => [x.label, x.shown && x.shown.value, x.tone]), [
      ['Fluid lost', '1.4', 'sweat'],
      ['Sweat rate', '1.45', 'sweat'],
      ['Sodium lost', null, 'sweat'],
    ]);
  },
  'typed-in sweat amounts become ml, mg and L/h': () => {
    assert.deepStrictEqual(s.parseAmount('900', 'fluid', 'metric'), { value: 900 });
    assert.deepStrictEqual(s.parseAmount(' 1,150 ', 'fluid', 'metric'), { value: 1150 });
    assert.deepStrictEqual(s.parseAmount('30.5', 'fluid', 'imperial'), { value: 902 });
    assert.deepStrictEqual(s.parseAmount('1,5', 'rate', 'metric'), { value: 1.5 });
    assert.deepStrictEqual(s.parseAmount('49', 'rate', 'imperial'), { value: 1.4491 });
    assert.deepStrictEqual(s.parseAmount('640', 'sodium', 'imperial'), { value: 640 });
    assert.deepStrictEqual(s.parseAmount('', 'sodium', 'metric'), { value: null });
    assert.deepStrictEqual(s.parseAmount('  ', 'rate', 'metric'), { value: null });
  },
  'typed-in amounts outside what the server takes get a message in your units': () => {
    assert.deepStrictEqual(s.parseAmount('', 'fluid', 'metric'), { error: 'Type how much sweat you lost.' });
    assert.deepStrictEqual(s.parseAmount('0', 'fluid', 'metric'), { error: 'Type a sweat loss between 1 and 30,000 ml.' });
    assert.deepStrictEqual(s.parseAmount('2000', 'fluid', 'imperial'),
      { error: 'Type a sweat loss between 0.1 and 1,014 oz.' });
    assert.deepStrictEqual(s.parseAmount('-5', 'sodium', 'metric'),
      { error: 'Type a sodium loss between 1 and 100,000 mg, or leave it empty.' });
    assert.deepStrictEqual(s.parseAmount('0.001', 'rate', 'metric'),
      { error: 'Type a sweat rate between 0.01 and 10 L/h, or leave it empty.' });
    assert.deepStrictEqual(s.parseAmount('abc', 'rate', 'imperial'),
      { error: 'Type a sweat rate between 1 and 338 oz/h, or leave it empty.' });
    assert.deepStrictEqual(s.parseAmount('1e3', 'fluid', 'metric'), { error: 'Type a sweat loss between 1 and 30,000 ml.' });
  },
  'the smallest and largest typed-in amounts stay inside the server limits': () => {
    assert.ok(s.parseAmount('0.1', 'fluid', 'imperial').value >= 1);
    assert.ok(s.parseAmount('1014', 'fluid', 'imperial').value <= 30000);
    assert.ok(s.parseAmount('1', 'rate', 'imperial').value >= 0.01);
    assert.ok(s.parseAmount('338', 'rate', 'imperial').value <= 10);
  },
  'notes on the Check your import screen': () => {
    assert.strictEqual(s.existingNote('none'), null);
    assert.strictEqual(s.existingNote('replaces_less_precise'), 'Replaces your earlier sweat data with more precise numbers.');
    assert.strictEqual(s.existingNote('keeps_more_precise'),
      'This workout already has more precise sweat data, so saving this file won’t change it.');
    assert.strictEqual(s.notThisWorkout('2026-09-28T09:10'), 'This file is from Mon 28 Sep at 9:10 am, not this workout.');
    const all = { sweat_detected: true, electrolytes_mg: 860, electrolyte_rate_mg_h: null, sodium_rate_mg_h: 403.4,
      sweat_composition_mg_l: 1344.2, nix_index: 74 };
    // Shown on the preview, before anything is saved, so it says what's in the file.
    assert.strictEqual(s.alsoSaved(all),
      'Also in the file: electrolytes 860 mg, sodium rate 403 mg/h, sweat composition 1,344 mg/L, Nix index 74.');
    assert.deepStrictEqual(s.fileExtras({ ...all, nix_index: null }), [
      { label: 'Electrolyte loss', value: '860 mg' },
      { label: 'Sodium rate', value: '403 mg/h' },
      { label: 'Sweat composition', value: '1,344 mg/L' },
    ]);
    const none = { ...all, electrolytes_mg: null, sodium_rate_mg_h: null, sweat_composition_mg_l: null, nix_index: null };
    assert.strictEqual(s.alsoSaved(none), null);
    assert.deepStrictEqual(s.fileExtras(none), []);
  },
  'a comma after a leading zero is a decimal, not thousands': () => {
    assert.deepStrictEqual(s.parseAmount('0,500', 'rate', 'metric'), { value: 0.5 });
    assert.deepStrictEqual(s.parseAmount('0,5', 'fluid', 'imperial'), { value: 14.8 });
    assert.deepStrictEqual(s.parseAmount('0,500', 'fluid', 'imperial'), { value: 14.8 });
    assert.deepStrictEqual(s.parseAmount('1,500', 'fluid', 'metric'), { value: 1500 });
  },
  'notes for keeping sweat data and moving a file off another workout': () => {
    assert.strictEqual(s.existingNote('keeps_sweat_data'),
      'This workout already has sweat data, and Nix picked up no sweat in this file, so saving won’t change it.');
    assert.strictEqual(s.movesNote('Thu 25 Sep · Leg day'),
      'This file is saved on Thu 25 Sep · Leg day. Saving here moves it off that workout.');
    assert.strictEqual(s.isRefused('keeps_sweat_data'), true);
    assert.strictEqual(s.isRefused('keeps_more_precise'), true);
    assert.strictEqual(s.isRefused('replaces'), false);
  },
  'typed-in numbers already saved fill the boxes in your units': () => {
    assert.strictEqual(s.amountInput(900, 'fluid', 'metric'), '900');
    assert.strictEqual(s.amountInput(900, 'fluid', 'imperial'), '30.4');
    assert.strictEqual(s.amountInput(1.2, 'rate', 'metric'), '1.2');
    assert.strictEqual(s.amountInput(1.2, 'rate', 'imperial'), '41');
    assert.strictEqual(s.amountInput(410, 'sodium', 'imperial'), '410');
    assert.strictEqual(s.amountInput(null, 'sodium', 'metric'), '');
    // What a box shows reads back to (about) the same stored value.
    assert.deepStrictEqual(s.parseAmount(s.amountInput(900, 'fluid', 'imperial'), 'fluid', 'imperial'), { value: 899 });
  },
  'example values fit the unit': () => {
    assert.strictEqual(s.amountHint('rate', 'metric'), 'e.g. 1.2');
    assert.strictEqual(s.amountHint('rate', 'imperial'), 'e.g. 40');
    assert.strictEqual(s.amountHint('fluid', 'imperial'), 'e.g. 30');
  },
  'only workouts with real sweat data get the SWEAT tag': () => {
    const ids = s.sweatWorkoutIds([
      { workout_id: 'wet', sweat_detected: true },
      { workout_id: 'dry', sweat_detected: false },
      { workout_id: null, sweat_detected: true },
    ]);
    assert.deepStrictEqual([...ids], ['wet']);
  },
  'a box left as it was keeps the exact saved number': () => {
    // 640 ml shows as 21.6 oz, and reading 21.6 oz back gives 638.8 ml, so untouched boxes keep 640.
    assert.deepStrictEqual(s.typedValue('21.6', 'fluid', 'imperial', 640), { value: 640 });
    assert.deepStrictEqual(s.typedValue('22', 'fluid', 'imperial', 640), { value: 650.6 });
    assert.deepStrictEqual(s.typedValue('', 'sodium', 'metric', 410), { value: null });
    assert.deepStrictEqual(s.typedValue('900', 'fluid', 'metric', null), { value: 900 });
  },
  'Check your import uses Figma labels for the numbers': () => {
    assert.strictEqual(s.checkLabel('Fluid lost'), 'Sweat loss');
    assert.strictEqual(s.checkLabel('Sodium lost'), 'Sodium loss');
    assert.strictEqual(s.checkLabel('Sweat rate'), 'Sweat rate');
    assert.strictEqual(s.checkLabel('Breathing loss'), 'Breathing loss');
  },
  'the suggestion follows the readiness status, and needs one': () => {
    assert.strictEqual(s.suggestion('low').effort, 'Easy');
    assert.strictEqual(s.suggestion('ready').title, 'Good day to train hard.');
    assert.strictEqual(s.suggestion('building_baseline'), null);
    assert.strictEqual(s.suggestion(null), null);
  },
};

let failed = 0;
for (const [name, run] of Object.entries(checks)) {
  try {
    run();
    console.log(`pass  ${name}`);
  } catch (e) {
    failed += 1;
    console.log(`FAIL  ${name}\n      ${e.message}`);
  }
}
console.log(failed ? `${failed} failed` : 'all passed');
process.exit(failed ? 1 : 0);

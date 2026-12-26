import { describe, expect, it } from 'vitest';
import { ApiError } from '../api/client';
import { aboutMinutes, checkCalibrate, detailRows, lostScreen, PROBLEMS, problemAsk, screenOf, setupScreen, type CalibrateRecord } from './calibrate';
import { FIXTURES } from './gallery/fixtures';
import { CalibrateStore } from './store.svelte';

const fx = (id: string): CalibrateRecord => {
  const r = FIXTURES.find((f) => f.id === id)?.record;
  if (!r) throw new Error(id);
  return r;
};

/** The example of the contract, as the server sends it. */
const WIRE = {
  state: 'idle', kind: null, run: 0, step: null, message: null, problem: null,
  done: 0, total: 0, position: 1,
  exposure_s: null, level_adu: null, target_adu: [25000, 35000],
  settings: { gain: 80, filter: 'IR', exposure_s: 10.0, source: 'last_run' },
  estimate_s: { darks: 780, flats: 360 },
  available: true, reason: null,
  folder: null, result: null, started_utc: null, ended_utc: null,
};

describe('the record', () => {
  it('reads the contract’s example, flat or nested, and refuses anything else', () => {
    expect(checkCalibrate({ type: 'calibrate', ...WIRE })).toEqual(fx('idle'));
    expect(checkCalibrate({ type: 'calibrate', calibrate: WIRE })).toEqual(fx('idle'));
    expect(checkCalibrate({ state: 'dancing' })).toBeNull();
    expect(checkCalibrate(null)).toBeNull();
  });

  it('shows a problem it does not know as a device problem, never as nothing', () => {
    expect(checkCalibrate({ ...WIRE, state: 'failed', problem: 'moon' })?.problem).toBe('device');
  });
});

describe('the words', () => {
  it('has a fixture for every problem, and an instruction for each', () => {
    for (const p of PROBLEMS) {
      expect(FIXTURES.some((f) => f.record?.problem === p), p).toBe(true);
      expect(problemAsk(p, { message: null, result: null }).say).toMatch(/\.$/);
    }
  });

  it('never shows more than two buttons, nor a technical value outside Details', () => {
    for (const f of FIXTURES) {
      const s = f.stale ? lostScreen(f.record) : f.record ? screenOf(f.record) : null;
      if (!s) continue;
      expect(s.actions.length, f.id).toBeLessThanOrEqual(2);
      expect(`${s.why} ${s.say} ${s.more ?? ''}`, f.id).not.toMatch(/ADU|\bgain\b|exposure \d/i);
    }
  });

  it('asks for the quarter turn, then counts on', () => {
    expect(screenOf(fx('turn'))).toMatchObject({ say: 'Turn the tablet a quarter turn.', drawing: 'turn', actions: [{ id: 'next', label: 'Done' }, { id: 'stop' }] });
    expect(screenOf(fx('frames-2'))).toMatchObject({ say: 'Keep the tablet still.', progress: { done: 17, total: 20 } });
  });

  it('prepares the tablet in three lines at most, then says how to hold it, before Take flats', () => {
    expect(setupScreen('ready').lines?.length).toBeLessThanOrEqual(3);
    expect(setupScreen('ready').actions.map((a) => a.id)).toEqual(['place', 'list']);
    expect(setupScreen('place').actions[0]).toEqual({ id: 'take', label: 'Take flats' });
  });

  it('says nothing of flicker unless the server reports it', () => {
    for (const f of FIXTURES) {
      if (!f.record || f.record.problem === 'flicker') continue;
      expect(JSON.stringify(screenOf(f.record)), f.id).not.toMatch(/flicker/i);
    }
  });

  it('gives the disagreement when the server measured it', () => {
    expect(screenOf(fx('uneven'))?.why).toBe('The two positions disagree by 4.0 %');
    expect(problemAsk('uneven', { message: null, result: null }).why).toBe('The two positions disagree');
  });

  it('goes back to the list once an ended set was read, and only that one', () => {
    const done = fx('done');
    expect(screenOf(done)?.say).toBe('Take the tablet off.');
    expect(screenOf(done, done.run)).toBeNull();
    expect(screenOf(done, done.run - 1)).not.toBeNull();
    // A set under way is never hidden.
    expect(screenOf(fx('frames'), fx('frames').run)).not.toBeNull();
  });

  it('a done set the server judged bad is not called good', () => {
    const bad = { ...fx('done'), result: { ok: false, frames: 20, evenness_pct: 4, level_adu: 30000 } };
    expect(screenOf(bad)?.tone).toBe('error');
  });

  it('writes times and details', () => {
    expect(aboutMinutes(780)).toBe('About 13 min');
    expect(aboutMinutes(10)).toBe('About 1 min');
    expect(aboutMinutes(null)).toBeNull();
    const rows = detailRows(fx('done'));
    expect(rows.find((r) => r.k === 'Level')?.v).toBe('30\u202f120 ADU');
    expect(rows.find((r) => r.k === 'Folder')?.v).toBe('2026-12-26_IR_g80/flats');
  });
});

describe('the store', () => {
  function rig(answer: () => Promise<unknown>) {
    const calls: string[] = [];
    let emit: (m: Record<string, unknown>) => void = () => {};
    const store = new CalibrateStore();
    store.attach(
      { on: (_t, fn) => ((emit = fn), () => {}) },
      {
        request: <T>(method: string, path: string) => {
          calls.push(`${method} ${path}`);
          return answer() as Promise<T>;
        },
      },
    );
    return { store, calls, emit: (m: Record<string, unknown>) => emit(m) };
  }

  it('calls the routes of the contract', async () => {
    const { store, calls } = rig(() => Promise.resolve(WIRE));
    await store.refresh();
    await store.start('darks');
    await store.start('flats');
    await store.next();
    await store.stop();
    expect(calls).toEqual(['GET /api/calibrate', 'POST /api/calibrate/darks', 'POST /api/calibrate/flats', 'POST /api/calibrate/continue', 'POST /api/calibrate/stop']);
  });

  it('keeps the event that arrived before the answer', async () => {
    let release: (v: unknown) => void = () => {};
    const { store, emit } = rig(() => new Promise((r) => (release = r)));
    const p = store.start('flats');
    emit({ type: 'calibrate', ...WIRE, state: 'running', kind: 'flats', step: 'frames', done: 3, total: 20 });
    release(WIRE);
    await p;
    expect(store.record?.done).toBe(3);
  });

  it('holds a refusal in the server’s words, and gives a known problem its own screen', async () => {
    let code = 'camera_busy';
    const { store, emit } = rig(() => Promise.reject(new ApiError(409, code, 'The camera is busy.')));
    emit({ type: 'calibrate', ...WIRE });
    await store.start('flats');
    expect(store.refused).toBe('The camera is busy.');
    expect(store.busy).toBeNull();
    code = 'arm_closed';
    await store.start('flats');
    expect(store.refused).toBeNull();
    expect(store.record && screenOf(store.record, store.read)?.say).toBe('Open the arm in the Seestar app first.');
  });

  it('says so when the server is too old', async () => {
    const { store } = rig(() => Promise.reject(new ApiError(404, 'not_found', 'Not found')));
    await store.refresh();
    expect(store.unsupported).toBe(true);
  });
});

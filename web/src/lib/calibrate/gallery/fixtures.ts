/** Every state of the Calibrate contract, for the gallery and the tests. Invented numbers, no real session. */

import type { CalibrateRecord, Setup } from '../calibrate';

const base: CalibrateRecord = {
  state: 'idle',
  kind: null,
  run: 0,
  step: null,
  message: null,
  problem: null,
  done: 0,
  total: 0,
  position: 1,
  exposure_s: null,
  level_adu: null,
  target_adu: [25000, 35000],
  settings: { gain: 80, filter: 'IR', exposure_s: 10, source: 'last_run' },
  estimate_s: { darks: 780, flats: 360 },
  available: true,
  reason: null,
  folder: null,
  result: null,
  started_utc: null,
  ended_utc: null,
};

const FOLDER = '/Users/observer/Argos/calibration/2026-12-26_IR_g80/flats';
const flats: CalibrateRecord = { ...base, kind: 'flats', run: 2, total: 20, folder: FOLDER, started_utc: '2026-12-26T22:10:00Z' };
const lit: CalibrateRecord = { ...flats, exposure_s: 0.82, level_adu: 30120 };
const ask: CalibrateRecord = { ...flats, state: 'waiting', step: 'adjust', exposure_s: 0.5, level_adu: 48200 };
const failed: CalibrateRecord = { ...lit, state: 'failed', done: 7, ended_utc: '2026-12-26T22:16:00Z' };

export interface Fixture {
  id: string;
  cap: string;
  record: CalibrateRecord | null;
  stale?: boolean;
  unsupported?: boolean;
  refused?: string;
  details?: boolean;
  setup?: Setup;
}

export const FIXTURES: readonly Fixture[] = [
  { id: 'idle', cap: 'idle: the two tasks', record: base },
  { id: 'unavailable', cap: 'not available, with the reason', record: { ...base, available: false, reason: 'Available when the run ends.' } },
  { id: 'ready', cap: 'flats: the tablet made ready (this page only)', record: base, setup: 'ready' },
  { id: 'place', cap: 'flats: how to hold it, then Take flats', record: base, setup: 'place' },
  { id: 'refused', cap: 'the server refused the press', record: base, refused: 'The camera is busy with another exposure.' },
  { id: 'darks', cap: 'darks under way', record: { ...base, state: 'running', kind: 'darks', run: 1, step: 'frames', done: 12, total: 50, exposure_s: 10 } },
  { id: 'darks-done', cap: 'darks done', record: { ...base, state: 'done', kind: 'darks', run: 1, done: 50, total: 50, result: { ok: true, frames: 50, evenness_pct: null, level_adu: null } } },
  { id: 'light', cap: 'flats: finding the light', record: { ...flats, state: 'running', step: 'light' } },
  { id: 'frames', cap: 'flats: first position', record: { ...lit, state: 'running', step: 'frames', done: 7 } },
  { id: 'turn', cap: 'flats: the quarter turn', record: { ...lit, state: 'waiting', step: 'turn', done: 10 } },
  { id: 'frames-2', cap: 'flats: second position', record: { ...lit, state: 'running', step: 'frames', done: 17, position: 2 } },
  { id: 'bright', cap: 'adjust: too bright', record: { ...ask, problem: 'too_bright' } },
  { id: 'dark', cap: 'adjust: too dark', record: { ...ask, problem: 'too_dark', exposure_s: 5, level_adu: 9100 } },
  { id: 'flicker', cap: 'adjust: flicker', record: { ...ask, problem: 'flicker', level_adu: 30100 } },
  { id: 'saturated', cap: 'adjust: saturated', record: { ...ask, problem: 'saturated', level_adu: 65535 } },
  { id: 'unstable', cap: 'adjust: the light changes', record: { ...ask, problem: 'unstable', level_adu: 28800 } },
  { id: 'uneven', cap: 'uneven', record: { ...lit, state: 'failed', done: 20, problem: 'uneven', result: { ok: false, frames: 20, evenness_pct: 4, level_adu: 30120 } } },
  { id: 'arm', cap: 'arm closed', record: { ...failed, done: 0, total: 0, exposure_s: null, level_adu: null, problem: 'arm_closed' } },
  { id: 'focus', cap: 'focus moved since the run', record: { ...ask, problem: 'focus_moved', exposure_s: null, level_adu: null } },
  { id: 'wheel', cap: 'filter wheel', record: { ...failed, problem: 'wheel', done: 0, message: 'Connect the filter wheel first.' } },
  { id: 'device', cap: 'device error, in the device’s words', record: { ...failed, problem: 'device', message: 'The camera did not answer for 30 s. Check that the telescope is switched on and connected.' } },
  { id: 'stopped', cap: 'stopped by the observer', record: { ...lit, state: 'stopped', done: 7 } },
  { id: 'done', cap: 'flats done, Details open', record: { ...lit, state: 'done', done: 20, position: 2, result: { ok: true, frames: 20, evenness_pct: 1.1, level_adu: 30120 } }, details: true },
  { id: 'stale', cap: 'server link lost during a set', record: { ...lit, state: 'running', step: 'frames', done: 7 }, stale: true },
  { id: 'old-server', cap: 'a server without calibration', record: null, unsupported: true },
];

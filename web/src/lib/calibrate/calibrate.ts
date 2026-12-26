/**
 * Calibrate mode, the client part: the server's one record (GET /api/calibrate and the
 * `calibrate` event), its calls, and the words of the panel. The SERVER finds the exposure,
 * takes and checks the frames; this file only turns each state into one instruction.
 * Contract: notes/roadmap/design/09-calibration-panel.md, "Contract between server and panel".
 *
 * The rule of the panel: one instruction at a time (`say`), the reason or the activity above
 * it (`why`), at most one more line (`more`). No exposure, gain or level in these words: they
 * are in Details, closed by default.
 */

import type { RequestOptions } from '../api/client';
import { fixed, int, seconds } from '../format/number';

export type CalibrateState = 'idle' | 'running' | 'waiting' | 'done' | 'stopped' | 'failed';
export type CalibrateKind = 'darks' | 'flats';
export type CalibrateStep = 'light' | 'frames' | 'turn' | 'adjust';
export const PROBLEMS = [
  'too_bright',
  'too_dark',
  'flicker',
  'uneven',
  'saturated',
  'unstable',
  'arm_closed',
  'focus_moved',
  'wheel',
  'device',
] as const;
export type CalibrateProblem = (typeof PROBLEMS)[number];

export interface CalibrateRecord {
  state: CalibrateState;
  kind: CalibrateKind | null;
  /** Number of the set (a new one at each start): what the page has already read. */
  run: number;
  step: CalibrateStep | null;
  message: string | null;
  problem: CalibrateProblem | null;
  done: number;
  total: number;
  position: number;
  exposure_s: number | null;
  level_adu: number | null;
  target_adu: [number, number] | null;
  settings: { gain: number | null; filter: string | null; exposure_s: number | null; source: string | null } | null;
  estimate_s: { darks: number | null; flats: number | null };
  available: boolean;
  reason: string | null;
  folder: string | null;
  result: { ok: boolean; frames: number | null; evenness_pct: number | null; level_adu: number | null } | null;
  started_utc: string | null;
  ended_utc: string | null;
}

const STATES: readonly unknown[] = ['idle', 'running', 'waiting', 'done', 'stopped', 'failed'];
const STEPS: readonly unknown[] = ['light', 'frames', 'turn', 'adjust'];
const isObj = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v);
const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);
const count = (v: unknown): number => Math.max(0, Math.round(num(v) ?? 0));
const str = (v: unknown): string | null => (typeof v === 'string' && v !== '' ? v : null);
export const isProblem = (v: unknown): v is CalibrateProblem => (PROBLEMS as readonly unknown[]).includes(v);

/** The record of a `calibrate` message or of an answer, flat or under `calibrate`; null when it is not one. */
export function checkCalibrate(m: unknown): CalibrateRecord | null {
  if (!isObj(m)) return null;
  const v = isObj(m.calibrate) ? m.calibrate : m;
  if (!STATES.includes(v.state)) return null;
  const s = isObj(v.settings) ? v.settings : null;
  const est = isObj(v.estimate_s) ? v.estimate_s : {};
  const r = isObj(v.result) ? v.result : null;
  const t = Array.isArray(v.target_adu) ? v.target_adu.map(num) : [];
  return {
    state: v.state as CalibrateState,
    kind: v.kind === 'darks' || v.kind === 'flats' ? v.kind : null,
    run: count(v.run),
    step: STEPS.includes(v.step) ? (v.step as CalibrateStep) : null,
    message: str(v.message),
    // A problem this version does not know still stops the set: shown with the server's words.
    problem: isProblem(v.problem) ? v.problem : str(v.problem) ? 'device' : null,
    done: count(v.done),
    total: count(v.total),
    position: count(v.position) || 1,
    exposure_s: num(v.exposure_s),
    level_adu: num(v.level_adu),
    target_adu: t.length === 2 && t[0] !== null && t[1] !== null ? [t[0], t[1]] : null,
    settings: s ? { gain: num(s.gain), filter: str(s.filter), exposure_s: num(s.exposure_s), source: str(s.source) } : null,
    estimate_s: { darks: num(est.darks), flats: num(est.flats) },
    available: v.available === true,
    reason: str(v.reason),
    folder: str(v.folder),
    result: r ? { ok: r.ok === true, frames: num(r.frames), evenness_pct: num(r.evenness_pct), level_adu: num(r.level_adu) } : null,
    started_utc: str(v.started_utc),
    ended_utc: str(v.ended_utc),
  };
}

/** What the calls need from ArgosClient (tests and the gallery pass a fake). */
export interface CalibrateClient {
  request<T>(method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string, body?: unknown, options?: RequestOptions): Promise<T>;
}

/** The calls of the contract, kept out of client.ts. Refusals reject with the server's words (ApiError, 409). */
export const calibrateApi = {
  get: (c: CalibrateClient): Promise<unknown> => c.request('GET', '/api/calibrate'),
  start: (c: CalibrateClient, kind: CalibrateKind): Promise<unknown> => c.request('POST', `/api/calibrate/${kind}`),
  next: (c: CalibrateClient): Promise<unknown> => c.request('POST', '/api/calibrate/continue'),
  stop: (c: CalibrateClient): Promise<unknown> => c.request('POST', '/api/calibrate/stop'),
};

// -- Words -----------------------------------------------------------------------------------

export const TASKS: Record<CalibrateKind, { title: string; how: string; button: string }> = {
  darks: { title: 'Darks', how: 'Cover the telescope with a dark cloth.', button: 'Take darks' },
  flats: { title: 'Flats', how: 'You need a tablet that can show a white screen.', button: 'Set up the tablet' },
};

/** "About 13 min"; null when the server has no estimate. */
export function aboutMinutes(s: number | null): string | null {
  return s === null || !(s > 0) ? null : `About ${int(Math.max(1, Math.round(s / 60)))} min`;
}

/** The small drawing beside an instruction (Drawing.svelte). */
export type DrawingId = 'lit' | 'cloth' | 'tablet' | 'turn' | 'dim' | 'raise' | 'paper' | 'arm' | 'cloth-off' | 'tablet-off' | null;
export type ActionId = 'next' | 'stop' | 'again' | 'back' | 'place' | 'take' | 'list';

export interface Screen {
  tone: 'busy' | 'act' | 'ok' | 'idle' | 'error';
  /** Above the instruction: what goes on, or why the observer is asked. */
  why: string;
  /** THE instruction, in large text. */
  say: string;
  more: string | null;
  /** The preparation only: at most three short lines instead of `more`. */
  lines?: string[];
  drawing: DrawingId;
  /** Frames taken; null: nothing to count (finding the light). */
  progress: { done: number; total: number } | null;
  /** The first is the main one. Never more than two. */
  actions: { id: ActionId; label: string }[];
}

const STOP = { id: 'stop', label: 'Stop' } as const;

interface Ask {
  why: string;
  say: string;
  more?: string;
  drawing: DrawingId;
}

/** One sentence per problem (the panel owns them; only `device` speaks with the server's words). */
export function problemAsk(p: CalibrateProblem, rec: Pick<CalibrateRecord, 'message' | 'result'>): Ask {
  switch (p) {
    case 'too_bright':
      return { why: 'Too bright', say: 'Dim the tablet a little.', drawing: 'dim' };
    case 'too_dark':
      return { why: 'Too dark', say: 'Raise the tablet’s brightness.', drawing: 'raise' };
    case 'flicker':
      return { why: 'The light flickers', say: 'Dim the tablet.', more: 'A longer exposure hides the flicker.', drawing: 'dim' };
    case 'saturated':
      return { why: 'Part of the image is too bright', say: 'Dim the tablet.', drawing: 'dim' };
    case 'unstable':
      return { why: 'The light keeps changing', say: 'Turn off the tablet’s automatic brightness.', more: 'Its screen must stay on.', drawing: 'tablet' };
    case 'uneven': {
      const e = rec.result?.evenness_pct;
      return {
        why: e != null ? `The two positions disagree by ${fixed(e, 1)} %` : 'The two positions disagree',
        say: 'Put a sheet of white paper between the tablet and the lens, and try again.',
        drawing: 'paper',
      };
    }
    case 'arm_closed':
      return { why: 'The telescope’s arm is closed', say: 'Open the arm in the Seestar app first.', drawing: 'arm' };
    case 'focus_moved':
      // The server has tried to go back once; Continue makes it try again, then go on as it is.
      return { why: 'Focus has moved since your run', say: 'Press Try again to go back to it.', more: 'If it still does not move, the flats are taken with the focus as it is.', drawing: null };
    case 'wheel':
      return { why: 'The filter wheel is not ready', say: 'Check the filter wheel, then try again.', more: rec.message ?? undefined, drawing: null };
    case 'device':
      return { why: 'The telescope reported a problem', say: rec.message ?? 'Check the connection and try again.', drawing: null };
  }
}

const NAME: Record<CalibrateKind, string> = { darks: 'darks', flats: 'flats' };

/**
 * What the panel shows for a record; null: the list of the two tasks. `read`: the last ended
 * set the observer has closed with Back (its number), so the list comes back.
 */
export function screenOf(rec: CalibrateRecord, read: number | null = null): Screen | null {
  const kind = rec.kind ?? 'flats';
  const what = NAME[kind];
  const progress = rec.total > 0 ? { done: Math.min(rec.done, rec.total), total: rec.total } : null;
  if (rec.state === 'idle') return null;

  if (rec.state === 'running') {
    // After an answer (turn, adjust) the light is set again before the next flat.
    const light = kind === 'flats' && rec.step !== 'frames';
    return {
      tone: 'busy',
      why: light ? 'Setting the light…' : `Taking ${what}`,
      say: kind === 'darks' ? 'Keep the telescope covered.' : 'Keep the tablet still.',
      more: kind === 'darks' ? null : 'Flat, close to the lens, covering it fully.',
      drawing: kind === 'darks' ? 'cloth' : 'tablet',
      progress: light ? null : progress,
      actions: [STOP],
    };
  }

  if (rec.state === 'waiting') {
    if (rec.step === 'turn' && !rec.problem) {
      return {
        tone: 'act',
        why: progress ? `${progress.done} of ${progress.total} flats taken` : 'Half of the flats are taken',
        say: 'Turn the tablet a quarter turn.',
        more: 'Keep it flat and close to the lens, covering it fully. Then press Done.',
        drawing: 'turn',
        progress: null,
        actions: [{ id: 'next', label: 'Done' }, STOP],
      };
    }
    const ask = problemAsk(rec.problem ?? 'device', rec);
    return { tone: 'act', ...ask, more: ask.more ?? 'Press Done when it is ready.', progress: null, actions: [{ id: 'next', label: rec.problem === 'focus_moved' ? 'Try again' : 'Done' }, STOP] };
  }

  // Ended: shown until the observer goes back to the list.
  if (read === rec.run) return null;
  const back = { id: 'back', label: 'Back' } as const;
  const again = { id: 'again', label: 'Try again' } as const;

  if (rec.state === 'stopped') {
    return {
      tone: 'idle',
      why: `Stopped at ${int(rec.done)}`,
      say: 'This set is not complete.',
      more: rec.done > 0 ? 'The frames taken are kept.' : null,
      drawing: null,
      progress: null,
      actions: [{ id: 'again', label: 'Start again' }, back],
    };
  }

  if (rec.state === 'failed' || (rec.result && !rec.result.ok)) {
    const ask = problemAsk(rec.problem ?? (rec.state === 'done' ? 'uneven' : 'device'), rec);
    return { tone: 'error', ...ask, more: ask.more ?? null, progress: null, actions: [again, back] };
  }

  const e = rec.result?.evenness_pct;
  return {
    tone: 'ok',
    why: kind === 'darks' ? 'Darks are done' : 'Flats are good',
    say: kind === 'darks' ? 'Take the cloth off.' : 'Take the tablet off.',
    more: kind === 'flats' && e != null ? `Even to ${fixed(e, 1)} % between the two positions.` : null,
    drawing: kind === 'darks' ? 'cloth-off' : 'tablet-off',
    progress: null,
    actions: [{ id: 'back', label: 'OK' }],
  };
}

/**
 * Before the flats, on this page only (nothing is sent until Take flats): the tablet made
 * ready, then held in place. A tablet weighs about half a kilo: its weight never goes on the
 * telescope. "Tablet" on screen; the settings named are an iPad's, where they exist.
 */
export type Setup = 'ready' | 'place';
export function setupScreen(step: Setup): Screen {
  const list = { id: 'list', label: 'Back' } as const;
  if (step === 'ready') {
    return {
      tone: 'idle',
      why: 'Flats',
      say: 'Get the tablet ready.',
      more: null,
      lines: ['Show a white image, full screen.', 'Turn off automatic brightness, True Tone and Night Shift.', 'Turn off the screen lock until the flats are done.'],
      drawing: 'lit',
      progress: null,
      actions: [{ id: 'place', label: 'Next' }, list],
    };
  }
  return {
    tone: 'idle',
    why: 'Screen facing down, covering the lens fully',
    say: 'Hold the tablet flat, close to the lens.',
    more: 'Or rest it on a support. Do not put its weight on the telescope.',
    drawing: 'tablet',
    progress: null,
    actions: [{ id: 'take', label: 'Take flats' }, list],
  };
}

/** The Seestar's or the camera's last known activity while the server cannot be reached. */
export function lostScreen(rec: CalibrateRecord | null): Screen {
  const active = rec?.state === 'running' || rec?.state === 'waiting';
  return {
    tone: 'error',
    why: 'The link to the ARGOS server is lost',
    say: active ? 'Leave everything in place.' : 'Wait for the link to come back.',
    more:
      active && rec && rec.total > 0
        ? `Last news: ${int(rec.done)} of ${int(rec.total)} ${NAME[rec.kind ?? 'flats']}. This page reconnects by itself.`
        : 'This page reconnects by itself.',
    drawing: null,
    progress: null,
    actions: [],
  };
}

/** Details (closed by default): the technical facts, each with its unit; unknown ones are left out. */
export function detailRows(rec: CalibrateRecord): { k: string; v: string; title?: string }[] {
  const out: { k: string; v: string; title?: string }[] = [];
  const active = rec.state !== 'idle';
  const s = rec.settings;
  const exp = active ? rec.exposure_s : null;
  if (exp !== null) out.push({ k: 'Exposure', v: seconds(exp) });
  else if (s?.exposure_s != null) out.push({ k: 'Darks', v: seconds(s.exposure_s) });
  const level = active ? (rec.level_adu ?? rec.result?.level_adu ?? null) : null;
  if (level !== null) out.push({ k: 'Level', v: `${int(level)} ADU` });
  if (rec.target_adu && rec.kind !== 'darks') out.push({ k: 'Wanted', v: `${int(rec.target_adu[0])}–${int(rec.target_adu[1])} ADU` });
  if (s?.gain != null) out.push({ k: 'Gain', v: int(s.gain) });
  if (s?.filter) out.push({ k: 'Filter', v: s.filter });
  if (s?.source) out.push({ k: 'From', v: s.source === 'last_run' ? 'your last run' : 'the camera settings' });
  if (active && rec.total > 0) out.push({ k: 'Frames', v: `${int(rec.done)} / ${int(rec.total)}` });
  // A remark that does not stop the set (the tablet's light leans): said here, not as an instruction.
  if (rec.state === 'done' && rec.message) out.push({ k: 'Note', v: rec.message });
  if (rec.folder) out.push({ k: 'Folder', v: rec.folder.split(/[\\/]/).filter(Boolean).slice(-2).join('/'), title: rec.folder });
  return out;
}

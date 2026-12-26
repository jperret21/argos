/**
 * The Calibrate record on the client: `calibrate` events, GET /api/calibrate after a
 * (re)connection, and the four calls. One instance in the app state (the WrapUpStore pattern).
 *
 *   const cal = new CalibrateStore();
 *   cal.attach(events, client);
 *   await cal.refresh();     // after each (re)connection
 *   await cal.start('flats'); await cal.next(); await cal.stop();
 *
 * A refusal (409) never throws: `refused` holds the server's words until the next press.
 */

import { calibrateApi, checkCalibrate, isProblem, type CalibrateClient, type CalibrateKind, type CalibrateRecord } from './calibrate';

export interface CalibrateEvents {
  on(type: string, fn: (msg: Record<string, unknown>) => void): () => void;
}

export class CalibrateStore {
  record: CalibrateRecord | null = $state.raw(null);
  /** The server has no Calibrate routes (an older one). */
  unsupported = $state(false);
  /** The last press the server refused, in its words. */
  refused: string | null = $state(null);
  /** The call on its way. */
  busy: CalibrateKind | 'next' | 'stop' | null = $state(null);
  /** The ended set the observer has closed (its run number). */
  read: number | null = $state(null);

  private client: CalibrateClient | null = null;
  /** Records received: an answer older than an event does not replace it. */
  private received = 0;

  attach(events: CalibrateEvents, client: CalibrateClient | null = null): () => void {
    this.client = client;
    return events.on('calibrate', (m) => this.ingest(m));
  }

  ingest(m: unknown): void {
    const rec = checkCalibrate(m);
    if (!rec) return;
    this.received++;
    this.unsupported = false;
    // The set went on: what was refused before no longer applies.
    if (rec.state !== this.record?.state || rec.step !== this.record?.step) this.refused = null;
    this.record = rec;
  }

  /** A new server process counts its sets from the start again. */
  restart(): void {
    this.read = null;
  }

  async refresh(): Promise<void> {
    if (!this.client) return;
    const before = this.received;
    try {
      const answer = await calibrateApi.get(this.client);
      if (this.received === before) this.ingest(answer);
    } catch (err) {
      if ((err as { status?: number } | null)?.status === 404) this.unsupported = true;
      // Anything else: the link is down or comes back; the next connection reads it again.
    }
  }

  start(kind: CalibrateKind): Promise<void> {
    return this.call(kind, (c) => calibrateApi.start(c, kind));
  }

  next(): Promise<void> {
    return this.call('next', (c) => calibrateApi.next(c));
  }

  stop(): Promise<void> {
    return this.call('stop', (c) => calibrateApi.stop(c));
  }

  /** Back to the two tasks. */
  close(): void {
    this.read = this.record?.run ?? null;
    this.refused = null;
  }

  private async call(what: NonNullable<CalibrateStore['busy']>, fn: (c: CalibrateClient) => Promise<unknown>): Promise<void> {
    // Stop always goes through, whatever else is on its way.
    if (!this.client || (this.busy && what !== 'stop') || this.busy === 'stop') return;
    this.busy = what;
    this.refused = null;
    const before = this.received;
    try {
      const answer = await fn(this.client);
      if (this.received === before) this.ingest(answer);
    } catch (err) {
      this.refused = err instanceof Error ? err.message : String(err);
      const code = (err as { code?: unknown } | null)?.code;
      // A refusal that is one of the panel's problems gets the panel's sentence.
      if (isProblem(code) && this.record && (what === 'darks' || what === 'flats')) {
        this.record = { ...this.record, state: 'failed', kind: what, problem: code, message: this.refused, result: null };
        this.read = null;
        this.refused = null;
      }
    } finally {
      if (this.busy === what) this.busy = null;
    }
  }
}

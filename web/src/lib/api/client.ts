/**
 * Typed REST client for the ARGOS server.
 *
 * Every call sends the bearer token (except /api/health, which the server
 * leaves open so the UI can tell "server down" from "bad token"). Failures of
 * any kind surface as one error type, ApiError, so callers only need a single
 * catch branch: HTTP errors carry the server's {"error": {code, message}},
 * transport problems use the synthetic codes below with status 0.
 */

import type { ArgosConfig } from '../config';
import type { FsListing, FsListRequest } from '../components/filepicker';
import type { BundleRequest } from '../components/supportbundle';
import type {
  AppInfo,
  AstapState,
  AutofocusBody,
  AutofocusState,
  CacheInfo,
  CameraState,
  Candidate,
  CaptureBody,
  CaptureSettings,
  CaptureSettingsBody,
  FilterWheelState,
  FocuserCommand,
  FocuserState,
  FrameSaved,
  Observation,
  ObservationTargetBody,
  Resolved,
  TrackingRate,
  ConfigPatchResult,
  ConfigSnapshot,
  ConfigValue,
  ConnectRequest,
  ConnectionState,
  CrashReports,
  DeviceConnectBody,
  DeviceId,
  DevicesState,
  DiscoveryBody,
  ErrorBody,
  EssentialCatalogue,
  ExposureRequest,
  Health,
  JobWire,
  LogPage,
  MountState,
  NetworkState,
  ProfilesState,
  SessionPage,
  SiteCheck,
  Status,
  StellariumState,
} from './types';

/** Synthetic codes for failures that never reached a server answer. */
export const NETWORK_ERROR = 'network_error';
export const TIMEOUT = 'timeout';
export const ABORTED = 'aborted';
export const BAD_RESPONSE = 'bad_response';

export class ApiError extends Error {
  /** HTTP status, or 0 when the request never got an HTTP answer. */
  readonly status: number;
  /** Server error code (snake_case, e.g. "not_connected") or a synthetic one. */
  readonly code: string;
  /** API 2: per-key messages of a refused `PATCH /api/config`. */
  readonly fields: Record<string, string> | null;
  /** API 2: id of the job holding the resource (`409 busy` on a job start). */
  readonly owner: string | null;
  /** API 2: the whole `error` member, for refusals with more members (W8: A7's `409 busy` `what`). */
  readonly body: Record<string, unknown> | null;

  constructor(
    status: number,
    code: string,
    message: string,
    extra: { fields?: Record<string, string> | null; owner?: string | null; body?: Record<string, unknown> | null } = {},
  ) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.fields = extra.fields ?? null;
    this.owner = extra.owner ?? null;
    this.body = extra.body ?? null;
  }

  get isUnauthorized(): boolean {
    return this.status === 401;
  }

  get isNetwork(): boolean {
    return this.status === 0;
  }
}

function isErrorBody(value: unknown): value is ErrorBody {
  if (typeof value !== 'object' || value === null) return false;
  const err = (value as { error?: unknown }).error;
  return (
    typeof err === 'object' &&
    err !== null &&
    typeof (err as { code?: unknown }).code === 'string' &&
    typeof (err as { message?: unknown }).message === 'string'
  );
}

/**
 * Build an ApiError from a non-2xx response. Exported for tests: the body may
 * be the contract's JSON, some other JSON, plain text or empty (e.g. a proxy).
 */
export function errorFromResponse(status: number, statusText: string, bodyText: string): ApiError {
  let parsed: unknown = undefined;
  try {
    parsed = bodyText ? JSON.parse(bodyText) : undefined;
  } catch {
    parsed = undefined;
  }
  if (isErrorBody(parsed)) {
    const { fields, owner } = parsed.error;
    return new ApiError(status, parsed.error.code, parsed.error.message, {
      fields: fields && typeof fields === 'object' ? fields : null,
      owner: typeof owner === 'string' ? owner : null,
      body: parsed.error as unknown as Record<string, unknown>,
    });
  }
  const fallbackCode = status === 401 ? 'unauthorized' : `http_${status}`;
  const message = bodyText.trim().slice(0, 200) || statusText || `HTTP ${status}`;
  return new ApiError(status, fallbackCode, message);
}

export interface RequestOptions {
  /** Abort after this many milliseconds (default: client default). */
  timeoutMs?: number;
  /** External cancellation (e.g. component unmount). */
  signal?: AbortSignal;
}

type FetchLike = (input: string, init?: RequestInit) => Promise<Response>;

export interface ClientOptions {
  /** Default per-request timeout. */
  timeoutMs?: number;
  /** Injected fetch (tests). */
  fetch?: FetchLike;
}

export class ArgosClient {
  private readonly config: ArgosConfig;
  private readonly timeoutMs: number;
  private readonly fetchImpl: FetchLike;

  constructor(config: ArgosConfig, options: ClientOptions = {}) {
    this.config = config;
    this.timeoutMs = options.timeoutMs ?? 15_000;
    this.fetchImpl = options.fetch ?? ((input, init) => globalThis.fetch(input, init));
  }

  /** Low-level typed request. `path` starts with "/api/". */
  async request<T>(
    method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE',
    path: string,
    body?: unknown,
    options: RequestOptions = {},
  ): Promise<T> {
    const headers: Record<string, string> = { Accept: 'application/json' };
    if (path !== '/api/health') headers.Authorization = `Bearer ${this.config.token}`;
    if (body !== undefined) headers['Content-Type'] = 'application/json';

    const timeoutMs = options.timeoutMs ?? this.timeoutMs;
    const controller = new AbortController();
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, timeoutMs);
    const onExternalAbort = () => controller.abort();
    options.signal?.addEventListener('abort', onExternalAbort, { once: true });

    let response: Response;
    try {
      response = await this.fetchImpl(`${this.config.apiBase}${path}`, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
        signal: controller.signal,
      });
    } catch (err) {
      if (timedOut) throw new ApiError(0, TIMEOUT, `No answer from the server after ${timeoutMs} ms`);
      if (options.signal?.aborted) throw new ApiError(0, ABORTED, 'Request cancelled');
      const detail = err instanceof Error ? err.message : String(err);
      throw new ApiError(0, NETWORK_ERROR, `Cannot reach the ARGOS server at ${this.config.apiBase} (${detail})`);
    } finally {
      clearTimeout(timer);
      options.signal?.removeEventListener('abort', onExternalAbort);
    }

    const text = await response.text();
    if (!response.ok) throw errorFromResponse(response.status, response.statusText, text);
    try {
      return JSON.parse(text) as T;
    } catch {
      throw new ApiError(response.status, BAD_RESPONSE, `Invalid JSON from ${method} ${path}`);
    }
  }

  // -- Server ---------------------------------------------------------------

  health(options?: RequestOptions): Promise<Health> {
    return this.request('GET', '/api/health', undefined, options);
  }

  status(options?: RequestOptions): Promise<Status> {
    return this.request('GET', '/api/status', undefined, options);
  }

  // -- Connection -----------------------------------------------------------

  connect(body: ConnectRequest, options?: RequestOptions): Promise<ConnectionState> {
    // Alpaca discovery + handshake can take a while on a field Wi-Fi.
    return this.request('POST', '/api/connection', body, { timeoutMs: 60_000, ...options });
  }

  connectSimulator(options?: RequestOptions): Promise<ConnectionState> {
    return this.connect({ mode: 'simulator' }, options);
  }

  disconnect(options?: RequestOptions): Promise<ConnectionState> {
    return this.request('DELETE', '/api/connection', undefined, options);
  }

  // -- Camera ---------------------------------------------------------------

  /** v1 body (exposure, gain) or wave 3 (`frame_type`, `save`: a Take shot, A23). */
  capture(body: ExposureRequest | CaptureBody, options?: RequestOptions): Promise<CameraState> {
    return this.request('POST', '/api/camera/capture', body, options);
  }

  // -- Wave 3: capture settings, saves, filter wheel (A21-A24, A28) ------------

  cameraSettings(options?: RequestOptions): Promise<CaptureSettings> {
    return this.request('GET', '/api/camera/settings', undefined, options);
  }

  /** One commit: every field checked first, never clamped (400 with the reason). */
  putCameraSettings(body: CaptureSettingsBody, options?: RequestOptions): Promise<CameraState> {
    return this.request('PUT', '/api/camera/settings', body, options);
  }

  savedFrames(after: number | null, options?: RequestOptions): Promise<{ saves: FrameSaved[]; last_seq: number | null }> {
    return this.request('GET', `/api/camera/saved${after !== null ? `?after=${after}` : ''}`, undefined, options);
  }

  selectFilter(name: string, options?: RequestOptions): Promise<FilterWheelState> {
    return this.request('POST', '/api/filterwheel/select', { name }, options);
  }

  // -- Wave 3: focuser and autofocus (A34-A36) ----------------------------------

  focuser(options?: RequestOptions): Promise<FocuserState> {
    return this.request('GET', '/api/focuser', undefined, options);
  }

  focuserMove(position: number, options?: RequestOptions): Promise<FocuserCommand> {
    return this.request('POST', '/api/focuser/move', { position }, options);
  }

  focuserStep(delta: number, options?: RequestOptions): Promise<FocuserCommand> {
    return this.request('POST', '/api/focuser/step', { delta }, options);
  }

  focuserHalt(options?: RequestOptions): Promise<FocuserCommand> {
    return this.request('POST', '/api/focuser/halt', undefined, options);
  }

  startAutofocus(body: AutofocusBody = {}, options?: RequestOptions): Promise<AutofocusState> {
    return this.request('POST', '/api/autofocus/start', body, options);
  }

  stopAutofocus(options?: RequestOptions): Promise<AutofocusState> {
    return this.request('POST', '/api/autofocus/stop', undefined, options);
  }

  // -- Wave 3: observation and catalogue lookup (A20, A38-A41) -------------------

  observation(options?: RequestOptions): Promise<Observation> {
    return this.request('GET', '/api/observation', undefined, options);
  }

  setObjectName(objectName: string, options?: RequestOptions): Promise<Observation> {
    return this.request('PUT', '/api/observation', { object_name: objectName }, options);
  }

  setObservationTarget(body: ObservationTargetBody, options?: RequestOptions): Promise<Observation> {
    return this.request('POST', '/api/observation/target', body, options);
  }

  clearObservationTarget(options?: RequestOptions): Promise<Observation> {
    return this.request('DELETE', '/api/observation/target', undefined, options);
  }

  /** Bundled catalogue, cache, then CDS Sesame online (8 s): 404 not_found, 502 lookup_failed. */
  resolve(q: string, options?: RequestOptions): Promise<Resolved> {
    return this.request('GET', `/api/catalog/resolve?q=${encodeURIComponent(q)}`, undefined, { timeoutMs: 20_000, ...options });
  }

  /** Offline names (bundled catalogue and earlier lookups). */
  suggest(q: string, limit = 8, options?: RequestOptions): Promise<{ query: string; names: string[] }> {
    return this.request('GET', `/api/catalog/suggest?q=${encodeURIComponent(q)}&limit=${limit}`, undefined, options);
  }

  nearby(
    q: { ra_hours: number; dec_deg: number; network?: boolean; radius_arcsec?: number },
    options?: RequestOptions,
  ): Promise<{ candidates: Candidate[]; network: boolean }> {
    const params = `ra_hours=${q.ra_hours}&dec_deg=${q.dec_deg}&network=${q.network ? 'true' : 'false'}${q.radius_arcsec ? `&radius_arcsec=${q.radius_arcsec}` : ''}`;
    return this.request('GET', `/api/catalog/nearby?${params}`, undefined, options);
  }

  startLive(body: ExposureRequest, options?: RequestOptions): Promise<CameraState> {
    return this.request('POST', '/api/camera/live', body, options);
  }

  /**
   * Change the running live view's exposure and gain. They apply from the next
   * frame: the answer still shows the settings of the exposure in progress, and
   * a `camera` event follows when the new ones are in use (409 not_live if
   * live view is not running).
   */
  updateLive(body: ExposureRequest, options?: RequestOptions): Promise<CameraState> {
    return this.request('PATCH', '/api/camera/live', body, options);
  }

  stopCamera(options?: RequestOptions): Promise<CameraState> {
    return this.request('POST', '/api/camera/stop', undefined, options);
  }

  openFits(path: string, options?: RequestOptions): Promise<CameraState> {
    return this.request('POST', '/api/camera/open-fits', { path }, options);
  }

  // -- Mount ----------------------------------------------------------------

  /** `pause_run` (wave 6a interlock): "Pause the run and slew" (protocol.md "Mount-motion interlock"). */
  goto(target: { ra_hours: number; dec_deg: number; pause_run?: boolean }, options?: RequestOptions): Promise<MountState> {
    return this.request('POST', '/api/mount/goto', target, options);
  }

  stopMount(options?: RequestOptions): Promise<MountState> {
    return this.request('POST', '/api/mount/stop', undefined, options);
  }

  park(options?: RequestOptions, pauseRun = false): Promise<MountState> {
    return this.request('POST', '/api/mount/park', pauseRun ? { pause_run: true } : undefined, options);
  }

  unpark(options?: RequestOptions, pauseRun = false): Promise<MountState> {
    return this.request('POST', '/api/mount/unpark', pauseRun ? { pause_run: true } : undefined, options);
  }

  setTracking(enabled: boolean, options?: RequestOptions, pauseRun = false): Promise<MountState> {
    return this.request('POST', '/api/mount/tracking', pauseRun ? { enabled, pause_run: true } : { enabled }, options);
  }

  /** A31: set the ASCOM TrackingRate; the answer is what the driver then reports (H6). */
  setTrackingRate(rate: TrackingRate, options?: RequestOptions, pauseRun = false): Promise<MountState> {
    return this.request('POST', '/api/mount/tracking-rate', pauseRun ? { rate, pause_run: true } : { rate }, options);
  }

  /** A30: start an axis, or with the same rate renew it (the server's dead-man). */
  jog(body: { axis: 'primary' | 'secondary'; rate_deg_s: number; client?: string; seq?: number; renew?: boolean }, options?: RequestOptions): Promise<MountState & { jog_command?: { outcome: string; why: string | null } }> {
    return this.request('POST', '/api/mount/jog', body, { timeoutMs: 4000, ...options });
  }

  /** A30: stop one axis, or without `axis` both "whatever the server believes". */
  jogStop(body: { axis?: 'primary' | 'secondary'; client?: string; seq?: number }, options?: RequestOptions): Promise<MountState> {
    return this.request('POST', '/api/mount/jog/stop', body, { timeoutMs: 4000, ...options });
  }

  // -- API 2: application, log, configuration --------------------------------

  appInfo(options?: RequestOptions): Promise<AppInfo> {
    return this.request('GET', '/api/app/info', undefined, options);
  }

  /** Log lines with `seq > after`, oldest first (protocol.md A2). */
  logs(query: { after?: number; limit?: number; level?: string } = {}, options?: RequestOptions): Promise<LogPage> {
    const q = new URLSearchParams();
    if (query.after !== undefined) q.set('after', String(Math.max(0, Math.floor(query.after))));
    if (query.limit !== undefined) q.set('limit', String(Math.floor(query.limit)));
    if (query.level) q.set('level', query.level);
    const qs = q.toString();
    return this.request('GET', `/api/logs${qs ? `?${qs}` : ''}`, undefined, options);
  }

  getConfig(options?: RequestOptions): Promise<ConfigSnapshot> {
    return this.request('GET', '/api/config', undefined, options);
  }

  /** One validated, all-or-nothing commit (400 with `fields` when a key is refused). */
  patchConfig(changes: Record<string, ConfigValue>, options?: RequestOptions): Promise<ConfigPatchResult> {
    return this.request('PATCH', '/api/config', changes, options);
  }

  // -- API 2: devices (A13-A15) ----------------------------------------------

  devices(options?: RequestOptions): Promise<DevicesState> {
    return this.request('GET', '/api/devices', undefined, options);
  }

  /**
   * Connect one device. The server answers once that device is connected or
   * failed (≤ connect-timeout + 10 s on Alpaca; it never blocks the other
   * routes meanwhile).
   */
  connectDevice(id: DeviceId, body?: DeviceConnectBody, options?: RequestOptions): Promise<DevicesState> {
    return this.request('POST', `/api/devices/${id}/connect`, body, { timeoutMs: 45_000, ...options });
  }

  disconnectDevice(id: DeviceId, options?: RequestOptions): Promise<DevicesState> {
    return this.request('DELETE', `/api/devices/${id}`, undefined, { timeoutMs: 30_000, ...options });
  }

  /** Connect the four devices in order, skipping those already connected; 200 with every state. */
  connectAll(body?: DeviceConnectBody, options?: RequestOptions): Promise<DevicesState> {
    return this.request('POST', '/api/devices/connect-all', body, { timeoutMs: 120_000, ...options });
  }

  disconnectAll(options?: RequestOptions): Promise<DevicesState> {
    return this.request('DELETE', '/api/devices', undefined, { timeoutMs: 30_000, ...options });
  }

  // -- API 2: discovery (A16), profiles (A17), network (A18), jobs (A80) ------

  /** Starts a cancellable `discovery` job (409 busy with `owner` while one runs). */
  startDiscovery(body?: DiscoveryBody, options?: RequestOptions): Promise<{ job_id: string; job: JobWire }> {
    return this.request('POST', '/api/discovery', body, options);
  }

  profiles(options?: RequestOptions): Promise<ProfilesState> {
    return this.request('GET', '/api/profiles', undefined, options);
  }

  /** 409 busy while a device is connected (the message says why). */
  setProfile(key: string, options?: RequestOptions): Promise<ProfilesState> {
    return this.request('PUT', '/api/profile', { key }, options);
  }

  network(options?: RequestOptions): Promise<NetworkState> {
    return this.request('GET', '/api/network', undefined, options);
  }

  /** Re-probe the Seestar; with `internet: true`, also check the internet (on demand only, Q-G13). */
  checkNetwork(internet = false, options?: RequestOptions): Promise<NetworkState> {
    return this.request('POST', '/api/network/check', { internet }, { timeoutMs: 20_000, ...options });
  }

  jobs(options?: RequestOptions): Promise<{ jobs: JobWire[] }> {
    return this.request('GET', '/api/jobs', undefined, options);
  }

  job(id: string, options?: RequestOptions): Promise<JobWire> {
    return this.request('GET', `/api/jobs/${encodeURIComponent(id)}`, undefined, options);
  }

  /** Asks for a cancel; the final `cancelled` state follows on /ws/events. */
  cancelJob(id: string, options?: RequestOptions): Promise<JobWire> {
    return this.request('DELETE', `/api/jobs/${encodeURIComponent(id)}`, undefined, options);
  }

  // -- API 2: Stellarium bridge (A19) ----------------------------------------------

  stellarium(options?: RequestOptions): Promise<StellariumState> {
    return this.request('GET', '/api/stellarium', undefined, options);
  }

  /** Start listening (host and port default to the config); 502 bind_failed with the reason. */
  startStellarium(body: { host?: string; port?: number } = {}, options?: RequestOptions): Promise<StellariumState> {
    return this.request('POST', '/api/stellarium', body, options);
  }

  stopStellarium(options?: RequestOptions): Promise<StellariumState> {
    return this.request('DELETE', '/api/stellarium', undefined, options);
  }

  // -- API 2, wave 2: files, sessions, support bundle, settings helpers, site check --

  /** Read-only listing of home and the ARGOS data folders (A11); 403 forbidden_path outside them. */
  fsList(req: FsListRequest, options?: RequestOptions): Promise<FsListing> {
    const q = new URLSearchParams();
    if (req.path) q.set('path', req.path);
    q.set('kind', req.kind);
    if (req.ext && req.ext.length) q.set('ext', req.ext.join(','));
    if (req.counts) q.set('counts', req.counts);
    if (req.hidden) q.set('hidden', 'true');
    return this.request('GET', `/api/fs/list?${q.toString()}`, undefined, options);
  }

  /** Sessions under sessions_path, newest first (A67, list only). */
  sessions(query: { offset?: number; limit?: number } = {}, options?: RequestOptions): Promise<SessionPage> {
    const q = new URLSearchParams();
    if (query.offset !== undefined) q.set('offset', String(query.offset));
    if (query.limit !== undefined) q.set('limit', String(query.limit));
    const qs = q.toString();
    return this.request('GET', `/api/sessions${qs ? `?${qs}` : ''}`, undefined, options);
  }

  /** Starts a `support_bundle` job (A5); 409 file_exists / busy, 403 forbidden_path. */
  startSupportBundle(body: BundleRequest, options?: RequestOptions): Promise<{ job_id: string; job: JobWire }> {
    return this.request('POST', '/api/support-bundle', body, options);
  }

  /** The ZIP a finished job kept for the browser (GET /api/jobs/{id}/download), as a Blob. */
  async jobDownload(id: string, options: RequestOptions = {}): Promise<{ blob: Blob; name: string | null }> {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), options.timeoutMs ?? 60_000);
    let response: Response;
    try {
      response = await this.fetchImpl(`${this.config.apiBase}/api/jobs/${encodeURIComponent(id)}/download`, {
        method: 'GET',
        headers: { Authorization: `Bearer ${this.config.token}` },
        signal: controller.signal,
      });
    } catch (err) {
      const detail = err instanceof Error ? err.message : String(err);
      throw new ApiError(0, NETWORK_ERROR, `Cannot reach the ARGOS server at ${this.config.apiBase} (${detail})`);
    } finally {
      clearTimeout(timer);
    }
    if (!response.ok) throw errorFromResponse(response.status, response.statusText, await response.text());
    const disposition = response.headers.get('Content-Disposition') ?? '';
    const name = /filename="?([^";]+)"?/i.exec(disposition)?.[1] ?? null;
    return { blob: await response.blob(), name };
  }

  crashReports(since?: string, options?: RequestOptions): Promise<CrashReports> {
    const qs = since ? `?since=${encodeURIComponent(since)}` : '';
    return this.request('GET', `/api/diagnostics/crash-reports${qs}`, undefined, options);
  }

  /** What ASTAP would run with these settings (A81; each defaults to the config's). */
  astap(query: { path?: string; database_path?: string; database?: string } = {}, options?: RequestOptions): Promise<AstapState> {
    const q = new URLSearchParams();
    for (const [k, v] of Object.entries(query)) if (v !== undefined) q.set(k, v);
    const qs = q.toString();
    return this.request('GET', `/api/astrometry/astap${qs ? `?${qs}` : ''}`, undefined, options);
  }

  /** Starts the cancellable `astap_install` job: the ASTAP program, and D05 if no star database is found. */
  startAstapInstall(options?: RequestOptions): Promise<{ job_id: string; job: JobWire }> {
    return this.request('POST', '/api/astrometry/astap/install', undefined, options);
  }

  /** Starts the cancellable `star_database` job: ASTAP's D05 set, 102 MB, from the ASTAP project. */
  startStarDatabase(options?: RequestOptions): Promise<{ job_id: string; job: JobWire }> {
    return this.request('POST', '/api/astrometry/star-database', undefined, options);
  }

  /** Starts a cancellable `site_search` job (A82; online: Nominatim, Open-Meteo). */
  startSiteSearch(query: string, options?: RequestOptions): Promise<{ job_id: string; job: JobWire }> {
    return this.request('POST', '/api/site/search', { query }, options);
  }

  caches(options?: RequestOptions): Promise<{ caches: CacheInfo[] }> {
    return this.request('GET', '/api/caches', undefined, options);
  }

  /** Clears one catalogue cache (local, synchronous; the UI confirms first). */
  clearCache(kind: string, options?: RequestOptions): Promise<{ cache: CacheInfo; removed: number }> {
    return this.request('DELETE', `/api/caches/${encodeURIComponent(kind)}`, undefined, options);
  }

  essentialCatalogue(options?: RequestOptions): Promise<EssentialCatalogue> {
    return this.request('GET', '/api/catalogues/essential', undefined, options);
  }

  siteCheck(options?: RequestOptions): Promise<SiteCheck> {
    return this.request('GET', '/api/site/check', undefined, options);
  }

  /** Check the Settings site against the latest mount reading now (409 not_connected without a mount). */
  checkSiteNow(options?: RequestOptions): Promise<SiteCheck> {
    return this.request('POST', '/api/site/check', undefined, options);
  }
}

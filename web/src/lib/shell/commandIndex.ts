/**
 * The command palette's index (Mod+K; PROPOSAL 3.1 and 6, BRAND 7), promoted
 * from src/lab/workspace/overlays/commandIndex.ts and fed by the app:
 *
 * - the shortcut registry (lib/app/keymap.ts: the one table that already
 *   feeds tooltips and the "?" sheet), every built, non-local binding by its
 *   label and key; an Observe key opens Observe first;
 * - the sections and the nine Settings categories;
 * - every Settings key of the server's config meta ("Observer & site ›
 *   Latitude"), which opens Settings at that field;
 * - the actions that have no key on purpose: equipment and mount (Connect
 *   all, Disconnect all, Park, Unpark, Tracking): these are `hardware`, so
 *   Enter opens their confirmation in place and never runs them alone;
 *   their unavailable reason uses the same words as the buttons;
 * - Help (shortcuts, documentation, support bundle, About) and Appearance.
 *
 * `IndexSource` is the slice of the app it reads (ArgosApp satisfies it),
 * so the index is unit-tested without a server.
 */

import type { CaptureSettings, ConfigValue, FilterWheelState, FocuserState, FrameType, KeyMeta, MountState, TrackingRate } from '../api/types';
import type { Section } from '../app/state.svelte';
import type { ShortcutDef } from '../app/shortcuts';
import { THEME_LABELS, THEMES, type Theme } from '../app/theme';
import { DENSITY_LABELS, DENSITIES, type Density } from '../app/viewerprefs';
import { formatValue } from '../components/settings';
import { CATEGORIES, CATEGORY_BY_ID, homeCategory, type SettingsCategoryId } from '../settings/categories';
import type { Command } from './commands';

export interface IndexSource {
  section: Section;
  configMeta: Record<string, KeyMeta> | null;
  configValues: Record<string, ConfigValue> | null;
  mount: MountState | null;
  theme: Theme;
  density: Density;
  linkOpen: boolean;
  canMount: boolean;
  canCamera: boolean;
  live: boolean;
  slewing: boolean;
  cameraBusy: boolean;
  equipment: { ready: number; anyLinked: boolean };
  appInfo: { docs_url: string } | null;
  shortcuts: {
    list(): ShortcutDef[];
    canTrigger(id: string, scopes?: readonly string[]): boolean;
    trigger(id: string, scopes?: readonly string[]): boolean;
    desktop: boolean;
  };
  connectProblem(): string | null;
  exposureProblem(): string | null;
  go(section: Section): void;
  openSettings(category: SettingsCategoryId, key?: string): void;
  connectAll(): Promise<unknown>;
  disconnectAll(): Promise<unknown>;
  park(): Promise<unknown>;
  unpark(): Promise<unknown>;
  setTracking(on: boolean): Promise<unknown>;
  stopMount(): Promise<unknown>;
  capture(): Promise<unknown>;
  toggleLive(): Promise<unknown>;
  startDiscovery(): Promise<unknown>;
  checkSite(): Promise<unknown>;
  setTheme(t: Theme): void;
  setDensity(d: Density): void;
  resetAllLayouts(): void;
  shortcutSheetOpen: boolean;
  supportBundleOpen: boolean;
  // -- Wave 3 (optional: the unit tests' fake app may leave them out) --
  autofocusRunning?: boolean;
  autofocusProblem?(): string | null;
  runAutofocus?(): Promise<unknown>;
  focuser?: FocuserState | null;
  canFocuser?: boolean;
  focuserHalt?(): Promise<unknown>;
  filterwheel?: FilterWheelState | null;
  chooseFilter?(name: string): Promise<unknown>;
  settings?: CaptureSettings | null;
  setFrameType?(t: FrameType): Promise<unknown>;
  setTrackingRate?(r: TrackingRate): Promise<unknown>;
  darkGuard?(t?: FrameType): string | null;
  // -- Wave 4 (optional, as above): field identification, Centre target, Sync --
  fieldCommands?(): FieldCommands | null;
  // -- Wave 5 (optional, as above): live photometry --
  photometryCommands?(): PhotometryCommands | null;
  // -- Wave 6a (optional, as above): the run --
  sequenceCommands?(): SequenceCommands | null;
  // -- Wave 6b (optional, as above): Watch, the attention list, the alert sound --
  nightCommands?(): NightCommands | null;
  // -- Wave 7 (optional, as above): Review's dialogs --
  reviewCommands?(): ReviewCommands | null;
  // -- Wave 8 (optional, as above): the desktop app's window --
  desktopCommands?(): DesktopCommands | null;
}

/** What the palette needs from the desktop app (W8; null in a browser). */
export interface DesktopCommands {
  /** macOS: the sections' key is ⌘1-⌘5 (F-keys need Fn; the View menu says ⌘1-⌘5). */
  mac: boolean;
  fullscreen: boolean;
  toggleFullscreen(): void;
}

/** What the palette needs from Review (W7; M8 "Re-run subs…", D2; M92 exports). */
export interface ReviewCommands {
  /** The source R1 holds, in words ("20260925T200453Z_RR_Lyr"), or null. */
  source: string | null;
  /** Why the Re-run dialog cannot open (null: it can). */
  rerunReason: string | null;
  /** Why the export dialogs cannot open (null: they can). */
  exportReason: string | null;
  rerun(): void;
  exportAavso(): void;
  exportCsv(): void;
  /** R0, the sessions list. */
  sessions(): void;
}

/** What the palette needs from the night (W6b, D3): Watch, acknowledge all, the sound level. */
export interface NightCommands {
  watchOpen: boolean;
  toggleWatch(): void;
  /** Open Critical and Attention items nobody acknowledged. */
  unacked: number;
  ackAll(): Promise<unknown>;
  /** alerts.sound: 'off' | 'soft' | 'normal'. */
  sound: string;
  setSound(level: 'off' | 'soft' | 'normal'): void;
}

/**
 * What the palette needs from the run (W6a, A62-A64). No single key starts, pauses or stops
 * a run (06 2.4, BRAND 7): Start and Stop ask first, as the hardware entries do.
 */
export interface SequenceCommands {
  /** The server's state word, null before the first record. */
  state: string | null;
  /** Running, pausing, paused, in autofocus or stopping. */
  active: boolean;
  /** Active, or waiting for its start time. */
  engaged: boolean;
  /** Why Start cannot run (null: it can): a preflight block or a run already engaged. */
  startReason: string | null;
  /** Frames of the plan (the preflight's count). */
  frames: number | null;
  /** The Stop confirmation's words (null: nothing to stop). */
  stop: { question: string; consequence: string; confirm: string } | null;
  start(): Promise<unknown>;
  pause(): Promise<unknown>;
  resume(): Promise<unknown>;
  stopRun(): Promise<unknown>;
  /** Open Plan, and one of its popovers. */
  openPlan(what: 'presets' | 'preflight' | null): void;
}

/** What the palette needs from live photometry (W5, A50, A54-A58). */
export interface PhotometryCommands {
  /** Why Recommend cannot run (null: it can). */
  recommendReason: string | null;
  /** A sequence owns the observation: Replace asks first on the card, not from the palette. */
  running: boolean;
  /** The comparison count Complete fills up to (photometry.auto_comparisons). */
  count: number;
  /** Open the Observe drawer on one of the live photometry tabs. */
  openTab(tab: 'light-curve' | 'variables' | 'ensemble'): void;
  recommend(mode: 'complete' | 'replace'): Promise<unknown>;
}

/** What the palette needs from the field (W4, A32-A33, A43-A44). */
export interface FieldCommands {
  /** A solve runs (manual or automatic). */
  solving: boolean;
  auto: boolean;
  /** Why Centre target cannot run (null: it can). */
  centerReason: string | null;
  /** Who Centre target aims at, in words ("RR Lyr"). */
  centerTarget: string | null;
  syncReason: string | null;
  cancelSolve(): Promise<unknown>;
  setAuto(on: boolean): Promise<unknown>;
  center(): Promise<unknown>;
  sync(): Promise<unknown>;
}

/** After a section change, the screen binds its keys once it is mounted. */
export type AfterMount = () => Promise<void>;

const SECTION_ICONS: Record<Section, string> = {
  connection: 'nav-connection',
  imaging: 'nav-imaging',
  sequencer: 'nav-sequencer',
  analyze: 'nav-analyze',
  configuration: 'nav-configuration',
};

const NAV: Record<string, Section> = {
  'nav.connection': 'connection',
  'nav.observe': 'imaging',
  'nav.plan': 'sequencer',
  'nav.review': 'analyze',
  'nav.settings': 'configuration',
};

const ICON: Record<string, string> = {
  'view.zoom-in': 'zoom-in',
  'view.zoom-out': 'zoom-out',
  'view.fit': 'zoom-fit',
  'view.fill': 'zoom-fill',
  'view.one-to-one': 'zoom-1to1',
  'view.stretch-auto': 'stretch-auto',
  'view.stretch-reset': 'stretch-reset',
  'view.levels': 'histogram',
  'view.crosshair': 'crosshair',
  'view.loupe': 'loupe',
  'view.saturation': 'saturation',
  'view.region': 'region-stats',
  'view.statistics': 'statistics',
  'field.solve': 'plate-solve',
  'field.grid': 'sky-grid',
  'field.labels': 'labels',
  'field.catalogue': 'catalogue',
  'observe.mode.field': 'plate-solve',
  'observe.mode.run': 'light-curve',
  'observe.mode.calibrate': 'calibrate',
  'observe.watch': 'watch',
  'log.toggle': 'log',
  'observe.live': 'live',
  'observe.capture': 'capture',
  'file.open-fits': 'open-image',
  'observe.jog-arm': 'jog-pad',
  'help.shortcuts': 'help',
  'rail.toggle': 'panels',
  'settings.filter': 'search',
  'app.quit': 'quit',
};

/**
 * Bindings the palette does not list: Escape is not a command, the palette is itself; the
 * desktop app's Mod+1-5 are the Sections' own commands (listed once, with F1-F5).
 */
const SKIP = new Set([
  'motion.abort',
  'palette.open',
  'nav.settings.mod',
  'nav.connection.desktop',
  'nav.observe.desktop',
  'nav.plan.desktop',
  'nav.review.desktop',
  'nav.settings.desktop',
]);

/** The scope a binding needs, mapped to the section that provides it. */
function sectionOf(def: ShortcutDef): Section | null {
  const scopes = typeof def.scope === 'string' ? [def.scope] : def.scope;
  if (scopes.includes('global')) return null;
  const first = scopes[0].split('.')[0];
  return (['connection', 'imaging', 'sequencer', 'analyze', 'configuration'] as const).find((s) => s === first) ?? null;
}

const SECTION_WORDS: Record<Section, string> = {
  connection: 'Connection',
  imaging: 'Observe',
  sequencer: 'Plan',
  analyze: 'Review',
  configuration: 'Settings',
};

export function buildIndex(app: IndexSource, afterMount: AfterMount): Command[] {
  const out: Command[] = [];
  const serverDown = app.linkOpen ? null : 'the ARGOS server is not reachable';
  const mountReason = serverDown ?? (app.canMount ? null : 'connect the mount first (Connection, F1)');

  // -- Hardware (BRAND 7: no single key; Enter opens the confirmation) ------------------
  const parked = app.mount?.state === 'parked';
  out.push(
    {
      id: 'hw.connect-all',
      title: 'Connect all equipment',
      group: 'Hardware',
      icon: 'connect',
      keywords: 'devices mount camera seestar link',
      hint: 'Connection',
      hardware: {
        question: 'Connect the equipment?',
        consequence: 'Connects every device not connected yet, with the link chosen on the Connection screen.',
        confirm: 'Connect all',
      },
      disabled: app.connectProblem() ?? (app.equipment.ready >= 4 ? 'the four devices are ready already' : null),
      run: () => app.connectAll(),
    },
    {
      id: 'hw.disconnect-all',
      title: 'Disconnect all equipment',
      group: 'Hardware',
      icon: 'disconnect',
      keywords: 'devices release link',
      hint: 'Connection',
      hardware: {
        question: 'Disconnect the equipment?',
        consequence:
          app.cameraBusy || app.slewing
            ? 'Something is running: the exposure, live view or slew stops and is lost.'
            : 'Releases the four devices; nothing is running.',
        confirm: 'Disconnect all',
      },
      disabled: serverDown ?? (app.equipment.anyLinked ? null : 'no device is connected'),
      run: () => app.disconnectAll(),
    },
    {
      id: 'hw.park',
      title: 'Park the mount',
      group: 'Hardware',
      icon: 'park',
      keywords: 'close arm stop tracking end of night',
      hint: 'Mount',
      hardware: { question: 'Park the mount?', consequence: 'Parking physically closes the Seestar arm and stops tracking.', confirm: 'Park' },
      disabled: mountReason ?? (parked ? 'the mount is parked already' : app.slewing ? 'the mount is slewing (Esc aborts)' : null),
      run: () => app.park(),
    },
    {
      id: 'hw.unpark',
      title: 'Unpark the mount',
      group: 'Hardware',
      icon: 'unpark',
      keywords: 'open arm start',
      hint: 'Mount',
      hardware: { question: 'Unpark the mount?', consequence: 'The Seestar arm opens and the mount can slew again.', confirm: 'Unpark' },
      disabled: mountReason ?? (parked ? null : 'the mount is not parked'),
      run: () => app.unpark(),
    },
    {
      id: 'hw.tracking',
      title: app.mount?.tracking ? 'Stop tracking' : 'Start tracking',
      group: 'Hardware',
      icon: 'tracking',
      keywords: 'sidereal follow stars',
      hint: 'Mount',
      hardware: app.mount?.tracking
        ? { question: 'Stop tracking?', consequence: 'Stars drift out of the field until tracking starts again.', confirm: 'Stop tracking' }
        : { question: 'Start tracking?', consequence: 'The mount follows the sky at the sidereal rate.', confirm: 'Start tracking' },
      disabled: mountReason ?? (parked ? 'unpark the mount first' : null),
      run: () => app.setTracking(!app.mount?.tracking),
    },
  );
  if (app.slewing) {
    // Stopping motion is the safe direction: it runs at once (and Esc does the same from anywhere).
    out.push({ id: 'hw.abort', title: 'Abort the slew', group: 'Hardware', icon: 'abort', keys: 'Escape', run: () => app.stopMount() });
  }

  // -- Wave 3: autofocus, focuser, filter wheel, tracking rate (no single key, BRAND 7) ---------
  if (app.runAutofocus) {
    if (app.autofocusRunning) {
      // Stopping is the safe direction: at once (it returns the focuser to its start, S23).
      out.push({ id: 'hw.autofocus-stop', title: 'Stop autofocus (return to the start)', group: 'Hardware', icon: 'stop', keywords: 'af cancel focus', hint: 'Focuser', run: () => app.runAutofocus!() });
    } else {
      out.push({
        id: 'hw.autofocus',
        title: 'Run autofocus',
        group: 'Hardware',
        icon: 'autofocus',
        keywords: 'af focus v-curve hfd sweep',
        hint: 'Focuser',
        hardware: {
          question: 'Run autofocus?',
          consequence: 'The focuser sweeps around its position with exposures of the Camera card (at most 10 s); live view stops. Stop AF returns it to its start.',
          confirm: 'Run autofocus',
        },
        disabled: app.autofocusProblem?.() ?? null,
        run: () => app.runAutofocus!(),
      });
    }
  }
  if (app.focuserHalt && app.focuser?.state === 'moving') {
    out.push({ id: 'hw.focuser-halt', title: 'Halt the focuser', group: 'Hardware', icon: 'stop', keys: 'Escape', keywords: 'stop focus', hint: 'Focuser', run: () => app.focuserHalt!() });
  }
  const wheel = app.filterwheel;
  if (app.chooseFilter && wheel && wheel.state !== 'disconnected') {
    for (const slot of wheel.slots) {
      out.push({
        id: `hw.filter.${slot}`,
        title: `Filter: ${slot}`,
        group: 'Hardware',
        icon: 'filter-wheel',
        keywords: 'filter wheel slot dark ir lp',
        hint: wheel.slot === slot ? 'current' : 'Camera',
        hardware: { question: `Turn the filter wheel to ${slot}?`, consequence: 'The next frames use this filter (FITS FILTER is read back from the wheel).', confirm: `Filter ${slot}` },
        disabled: serverDown ?? (wheel.state === 'moving' ? 'the wheel is turning' : wheel.slot === slot ? `the wheel is on ${slot} already` : null),
        run: () => app.chooseFilter!(slot),
      });
    }
  }
  if (app.setFrameType && app.settings) {
    for (const t of ['light', 'dark', 'flat', 'bias'] as FrameType[]) {
      const word = t.charAt(0).toUpperCase() + t.slice(1);
      out.push({
        id: `act.frame.${t}`,
        title: `Frame type: ${word}`,
        group: 'Actions',
        icon: 'capture',
        keywords: 'take shot capture calibration',
        hint: app.settings.frame_type === t ? 'current' : t === 'dark' || t === 'bias' ? 'wheel to Dark first' : 'Camera',
        disabled: serverDown ?? (app.settings.frame_type === t ? 'it is the frame type already' : null),
        run: () => app.setFrameType!(t),
      });
    }
  }
  const rates = (app.mount?.tracking_rates ?? []).filter((r) => r !== app.mount?.tracking_rate);
  if (app.setTrackingRate && rates.length) {
    for (const r of rates) {
      const word = r.charAt(0).toUpperCase() + r.slice(1);
      out.push({
        id: `hw.rate.${r}`,
        title: `Tracking rate: ${word}`,
        group: 'Hardware',
        icon: 'tracking',
        keywords: 'sidereal lunar solar king',
        hint: 'Mount',
        hardware: { question: `Track at the ${r} rate?`, consequence: 'The mount reads the rate back; tracking keeps its on / off state.', confirm: `${word} rate` },
        disabled: mountReason ?? (parked ? 'unpark the mount first' : null),
        run: () => app.setTrackingRate!(r),
      });
    }
  }

  // -- Field (W4): Centre target and Sync move or re-point the mount, so they confirm ----------
  const field = app.fieldCommands?.() ?? null;
  if (field) {
    out.push({
      id: 'hw.center',
      title: field.centerTarget ? `Centre ${field.centerTarget} (sync, then slew)` : 'Centre the target (sync, then slew)',
      group: 'Hardware',
      icon: 'center-target',
      keywords: 'center centre target plate solve recenter goto',
      hint: 'Mount',
      hardware: {
        question: field.centerTarget ? `Centre ${field.centerTarget}?` : 'Centre the target?',
        consequence: 'Syncs the mount on the identified field, then slews to the target; the field must be identified again.',
        confirm: 'Centre target',
      },
      disabled: serverDown ?? field.centerReason,
      run: () => field.center(),
    });
    out.push({
      id: 'hw.sync',
      title: 'Sync the mount to the plate solution',
      group: 'Hardware',
      icon: 'sync',
      keywords: 'sync plate solution pointing model align',
      hint: 'Mount',
      hardware: {
        question: 'Sync the mount to the plate solution?',
        consequence: 'The mount takes the identified centre of the frame on screen as its position; it does not move.',
        confirm: 'Sync',
      },
      disabled: serverDown ?? field.syncReason,
      run: () => field.sync(),
    });
    out.push({
      id: 'act.field-auto',
      title: field.auto ? 'Stop keeping the field identified automatically' : 'Keep the field identified automatically',
      group: 'Actions',
      icon: 'plate-solve-auto',
      keywords: 'plate solve auto astap automatic identify',
      hint: 'Observe',
      disabled: serverDown,
      run: () => field.setAuto(!field.auto),
    });
    if (field.solving) {
      out.push({ id: 'act.field-cancel', title: 'Cancel the field identification', group: 'Actions', icon: 'stop', keywords: 'astap plate solve stop', hint: 'Observe', disabled: serverDown, run: () => field.cancelSolve() });
    }
  }

  // -- Live photometry (W5): the drawer tabs and the comparison recommendation (A58) ----------
  const phot = app.photometryCommands?.() ?? null;
  if (phot) {
    const tabs = [
      { tab: 'light-curve', title: 'Show the light curve', icon: 'light-curve', keywords: 'photometry curve magnitude target check bjd' },
      { tab: 'variables', title: 'Show the variable stars of the field', icon: 'variable-star', keywords: 'vsx variables target choose photometry' },
      { tab: 'ensemble', title: 'Show the comparison ensemble', icon: 'comparison-quality', keywords: 'comparisons leave-one-out quality stable photometry' },
    ] as const;
    for (const t of tabs) {
      out.push({ id: `act.phot-${t.tab}`, title: t.title, group: 'Actions', icon: t.icon, keywords: t.keywords, hint: 'Observe drawer', run: () => phot.openTab(t.tab) });
    }
    out.push({
      id: 'act.phot-complete',
      title: `Complete the comparison ensemble (up to ${phot.count})`,
      group: 'Actions',
      icon: 'recommend-comparisons',
      keywords: 'recommend comparisons vsp add pilot photometry',
      hint: 'Photometry',
      disabled: serverDown ?? phot.recommendReason,
      run: () => phot.recommend('complete'),
    });
    out.push({
      id: 'act.phot-replace',
      title: 'Replace the VSP comparisons (recommend from pilot)',
      group: 'Actions',
      icon: 'recommend-comparisons',
      keywords: 'recommend comparisons vsp reselect pilot photometry',
      hint: 'Photometry',
      disabled: serverDown ?? phot.recommendReason ?? (phot.running ? 'a run is measuring: use Recommend… on the Photometry card, it asks first' : null),
      run: () => phot.recommend('replace'),
    });
  }

  // -- The run (W6a): transport, presets, preflight; Start and Stop ask first -----------------
  const run = app.sequenceCommands?.() ?? null;
  if (run) {
    const s = run.state;
    out.push({
      id: 'run.start',
      title: 'Start the sequence',
      group: 'Actions',
      icon: 'start',
      keywords: 'run plan begin acquisition sequencer',
      hint: 'Plan',
      hardware: {
        question: 'Start the sequence?',
        consequence: `The camera belongs to the run until it ends${run.frames ? ` (${run.frames} frame${run.frames === 1 ? '' : 's'} planned)` : ''}; a start time in the plan schedules it instead. Mount motions are refused while it runs.`,
        confirm: 'Start',
      },
      disabled: serverDown ?? run.startReason,
      run: () => run.start(),
    });
    if (s === 'running' || s === 'autofocus') {
      out.push({ id: 'run.pause', title: 'Pause the sequence', group: 'Actions', icon: 'pause', keywords: 'run hold break', hint: 'after the frame in progress', disabled: serverDown, run: () => run.pause() });
    }
    if (s === 'paused' || s === 'pausing') {
      out.push({ id: 'run.resume', title: 'Resume the sequence', group: 'Actions', icon: 'start', keywords: 'run continue', hint: 'Plan', disabled: serverDown, run: () => run.resume() });
    }
    if (run.stop) {
      out.push({
        id: 'run.stop',
        title: s === 'waiting' ? 'Cancel the scheduled start' : 'Stop the sequence',
        group: 'Actions',
        icon: 'stop',
        keywords: 'run end abort cancel',
        hint: 'Plan',
        hardware: run.stop,
        disabled: serverDown ?? (s === 'stopping' ? 'the run is stopping already' : null),
        run: () => run.stopRun(),
      });
    }
    out.push(
      { id: 'run.presets', title: 'Open a sequence preset…', group: 'Actions', icon: 'bookmark', keywords: 'plan load preset saved sequences', hint: 'Plan', run: () => run.openPlan('presets') },
      { id: 'run.preflight', title: 'Check the run before starting (preflight)', group: 'Actions', icon: 'attention', keywords: 'readiness ready disk calibration altitude lid plan', hint: 'Plan', disabled: serverDown, run: () => run.openPlan('preflight') },
    );
  }

  // -- The night (W6b, D3): acknowledge all, the alert sound (Watch is in the registry below) --
  const night = app.nightCommands?.() ?? null;
  if (night) {
    out.push({
      id: 'attention.ack-all',
      title: night.unacked ? `Acknowledge all alerts (${night.unacked} open)` : 'Acknowledge all alerts',
      group: 'Actions',
      icon: 'attention',
      keywords: 'attention alert alarm acknowledge ack silence critical',
      hint: 'every client',
      disabled: serverDown ?? (night.unacked ? null : 'no alert is waiting for you'),
      run: () => night.ackAll(),
    });
    for (const [level, word] of [['off', 'Off'], ['soft', 'Soft'], ['normal', 'Normal']] as const) {
      out.push({
        id: `attention.sound.${level}`,
        title: `Alert sound: ${word}`,
        group: 'Actions',
        icon: 'attention',
        keywords: 'alert sound tone volume mute quiet beep audio',
        hint: night.sound === level ? 'in force' : 'Settings › Alerts',
        disabled: serverDown ?? (night.sound === level ? 'already in force' : null),
        run: () => night.setSound(level),
      });
    }
  }

  // -- Review (W7): R1's dialogs; R0 is the registry's "Review sessions" (Mod+Shift+O) --------
  const review = app.reviewCommands?.() ?? null;
  if (review) {
    const on = review.source ? `Review · ${review.source}` : 'Review';
    out.push(
      { id: 'review.rerun', title: 'Re-run photometry…', group: 'Actions', icon: 'rerun-photometry', keywords: 're-run subs batch photometry measure again frames session new folder', hint: on, disabled: serverDown ?? review.rerunReason, run: () => review.rerun() },
      { id: 'review.export-aavso', title: 'Export AAVSO…', group: 'Actions', icon: 'export-aavso', keywords: 'aavso extended format report submit webobs obscode', hint: on, disabled: serverDown ?? review.exportReason, run: () => review.exportAavso() },
      { id: 'review.export-csv', title: 'Export CSV…', group: 'Actions', icon: 'export', keywords: 'csv measurements curves save export light curve', hint: on, disabled: serverDown ?? review.exportReason, run: () => review.exportCsv() },
    );
  }

  // -- Actions that work from any section ---------------------------------------------
  const cameraReason = serverDown ?? (app.canCamera ? null : 'connect the camera first (Connection, F1)');
  const direct: Record<string, Pick<Command, 'disabled' | 'run'> & { title?: string }> = {
    'observe.capture': {
      title: app.settings ? `Take shot (${app.settings.frame_type}, saved as FITS)` : 'Take shot (saved as FITS)',
      disabled: cameraReason ?? (app.autofocusRunning ? 'autofocus owns the camera' : app.exposureProblem() ?? app.darkGuard?.() ?? null),
      run: () => app.capture(),
    },
    'observe.live': {
      title: app.live ? 'Stop live view' : 'Start live view',
      disabled: cameraReason ?? (!app.live && app.cameraBusy ? 'the camera is busy' : app.live ? null : app.exposureProblem()),
      run: () => app.toggleLive(),
    },
    // W6b (D3): Watch from any section (the key W acts in Observe).
    ...(night
      ? {
          'observe.watch': {
            title: night.watchOpen ? 'Close the Watch view' : 'Open the Watch view (read the run from 2 m)',
            disabled: null,
            run: () => night.toggleWatch(),
          },
        }
      : {}),
    'help.shortcuts': {
      disabled: null,
      run: () => {
        app.shortcutSheetOpen = true;
      },
    },
  };

  // -- The registry: every built binding, by its label -------------------------------------
  const seen = new Set<string>();
  const desktop = app.desktopCommands?.() ?? null;
  const defs = app.shortcuts.list();
  // macOS app: ⌘1-⌘5 (the sections' desktop binding) instead of F1-F5.
  const navKey = (d: ShortcutDef) => (desktop?.mac ? defs.find((x) => x.id === `${d.id}.desktop`)?.keys[0] : undefined) ?? d.keys[0];
  for (const d of defs) {
    if (d.planned || d.local || SKIP.has(d.id) || (d.desktopOnly && !app.shortcuts.desktop)) continue;
    const nav = NAV[d.id];
    if (nav) {
      out.push({
        id: `nav.${nav}`,
        title: SECTION_WORDS[nav],
        group: 'Sections',
        icon: SECTION_ICONS[nav],
        keys: navKey(d),
        keywords: d.label,
        hint: app.section === nav ? 'you are here' : undefined,
        run: () => app.go(nav),
      });
      continue;
    }
    if (seen.has(d.label)) continue;
    seen.add(d.label);
    const own = direct[d.id];
    if (own) {
      out.push({ id: `km.${d.id}`, title: own.title ?? d.label, group: d.id.startsWith('help.') ? 'Help' : 'Actions', icon: ICON[d.id], keys: d.keys[0], disabled: own.disabled, run: own.run });
      continue;
    }
    const section = sectionOf(d);
    const here = !section || app.section === section;
    // In its section the active scopes decide (Review's keys live in analyze.r0 / .r1 / .r2);
    // from elsewhere, the binding's own scopes once its section is shown.
    const scopes = section && !here ? (typeof d.scope === 'string' ? [d.scope] : [...d.scope]) : undefined;
    out.push({
      id: `km.${d.id}`,
      title: d.label,
      group: 'Actions',
      icon: ICON[d.id],
      keys: d.keys[0],
      hint: here ? undefined : `opens ${SECTION_WORDS[section!]}`,
      disabled: here && !app.shortcuts.canTrigger(d.id, scopes) ? 'not available right now' : null,
      run: async () => {
        if (!here && section) {
          app.go(section);
          await afterMount();
        }
        app.shortcuts.trigger(d.id, scopes);
      },
    });
  }

  out.push(
    {
      id: 'act.discover',
      title: 'Discover Seestar devices on the network',
      group: 'Actions',
      icon: 'discover',
      keywords: 'alpaca search find address',
      hint: 'Connection',
      disabled: serverDown,
      run: () => {
        app.go('connection');
        return app.startDiscovery();
      },
    },
    {
      id: 'act.site-check',
      title: 'Check the site against the mount now',
      group: 'Actions',
      icon: 'site',
      keywords: 'location latitude longitude altitude airmass wrong site',
      hint: 'Observer & site',
      disabled: mountReason,
      run: () => {
        app.openSettings('observer_site');
        return app.checkSite();
      },
    },
  );

  // -- Settings: categories, then every key of the config meta ------------------------------
  for (const c of CATEGORIES) {
    out.push({
      id: `cat.${c.id}`,
      title: `Settings › ${c.label}`,
      group: 'Settings',
      icon: c.icon,
      keywords: c.intro,
      run: () => app.openSettings(c.id),
    });
  }
  const meta = app.configMeta ?? {};
  for (const [key, m] of Object.entries(meta)) {
    const home = homeCategory(key, m);
    const where = home ? CATEGORY_BY_ID[home].label : 'Connection';
    const value = app.configValues?.[key];
    out.push({
      id: `set.${key}`,
      title: `${where} › ${m.label}`,
      group: 'Settings',
      icon: home ? CATEGORY_BY_ID[home].icon : 'nav-connection',
      keywords: `${key} ${m.help} ${m.unit ?? ''} ${m.used_by.join(' ')}`,
      hint: value === undefined ? undefined : formatValue(value, m, key),
      run: () => (home ? app.openSettings(home, key) : app.go('connection')),
    });
  }

  // -- Appearance ---------------------------------------------------------------------------
  for (const t of THEMES) {
    out.push({
      id: `theme.${t}`,
      title: `Theme: ${THEME_LABELS[t]}`,
      group: 'Appearance',
      icon: 'theme',
      keywords: 'colour color dark red night',
      hint: app.theme === t ? 'current' : undefined,
      run: () => app.setTheme(t),
    });
  }
  for (const d of DENSITIES) {
    out.push({
      id: `density.${d}`,
      title: `Density: ${DENSITY_LABELS[d]}`,
      group: 'Appearance',
      icon: 'layout-tile',
      keywords: 'size large readable distance',
      hint: app.density === d ? 'current' : undefined,
      run: () => app.setDensity(d),
    });
  }
  out.push({
    id: 'layout.reset-all',
    title: 'Reset all layouts',
    group: 'Appearance',
    icon: 'layout-reset',
    keywords: 'panels drawer rail cards default',
    hint: 'Undo for 6 s',
    run: () => app.resetAllLayouts(),
  });

  // -- Help -----------------------------------------------------------------------------------
  out.push(
    {
      id: 'help.docs',
      title: 'Documentation & website',
      group: 'Help',
      icon: 'help',
      keywords: 'manual guide web',
      hint: 'opens in your browser',
      run: () => void window.open(app.appInfo?.docs_url ?? 'https://perretjules.com/argos/', '_blank', 'noopener,noreferrer'),
    },
    {
      id: 'help.bundle',
      title: 'Create a support bundle…',
      group: 'Help',
      icon: 'support-bundle',
      keywords: 'bug report logs zip diagnostics',
      disabled: serverDown,
      run: () => {
        app.supportBundleOpen = true;
      },
    },
    {
      id: 'help.about',
      title: 'About ARGOS',
      group: 'Help',
      icon: 'about',
      keywords: 'version credits licence',
      run: () => app.openSettings('about'),
    },
  );
  // -- The desktop app's window (W8): full screen hides the menu bar and the Dock, which
  // macOS draws in grey (Night Red at the telescope). ⌃⌘F is the native menu's key.
  if (desktop) {
    out.push({
      id: 'window.fullscreen',
      title: desktop.fullscreen ? 'Exit full screen' : 'Enter full screen',
      group: 'Appearance',
      icon: 'expand-pane',
      // The native menu's key (the shortcut grammar has no separate Control on macOS).
      hint: desktop.mac ? '⌃⌘F' : undefined,
      keywords: 'window menu bar dock hide night telescope',
      run: () => desktop.toggleFullscreen(),
    });
  }
  return out;
}

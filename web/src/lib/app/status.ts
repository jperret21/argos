/**
 * Device states -> badge tone + observer wording.
 *
 * Tones map to the status tokens (BRAND 4.1): idle = --status-idle,
 * ok = --status-ok, busy = --status-busy, error = --status-error, and active
 * = --accent (kept for the one thing that must stand out; live view is "ok",
 * its brass is on the image chip and the toolbar toggle). A tone is only the
 * dot; the label always says the state in words (Night Red: dots fall below
 * 3:1, the label carries the state).
 *
 * `stale` = the server link is down: the device records on screen are the
 * last ones received, so no device state is claimed ("No link").
 */

import type { LinkState } from '../api/socket';
import type { CameraState, ConnectionState, DeviceId, DevicesState, MountState } from '../api/types';

/**
 * The device is open and can take commands: its own API 2 record says
 * connected or busy. The v1 connection record is NOT enough: since API 2 it
 * reads "connected" when either the camera or the mount is, so a camera
 * alone would make the placeholder mount record (RA 0, Dec 0) look real.
 * An API 1 server has no per-device record: its connection is the pair.
 */
export function deviceUsable(
  devices: DevicesState | null | undefined,
  id: DeviceId,
  connection: ConnectionState | null | undefined,
): boolean {
  const d = devices?.[id];
  if (!d) return connection?.state === 'connected';
  return d.state === 'connected' || d.state === 'busy';
}

export type Tone = 'idle' | 'ok' | 'busy' | 'error' | 'active';

export interface StatusView {
  tone: Tone;
  label: string;
}

export function connectionStatus(c: ConnectionState | null, link: LinkState): StatusView {
  if (link === 'unauthorized') return { tone: 'error', label: 'Token rejected' };
  if (link === 'forbidden') return { tone: 'error', label: 'Origin refused' };
  if (link !== 'open') {
    return link === 'idle' || link === 'connecting'
      ? { tone: 'busy', label: 'Reaching server' }
      : { tone: 'error', label: 'Server offline' };
  }
  switch (c?.state) {
    case 'connected':
      return { tone: 'ok', label: 'Connected' };
    case 'connecting':
      return { tone: 'busy', label: 'Connecting' };
    case 'error':
      return { tone: 'error', label: 'Connection error' };
    default:
      return { tone: 'idle', label: 'Disconnected' };
  }
}

export const NO_LINK: StatusView = { tone: 'idle', label: 'No link' };

export function cameraStatus(cam: CameraState | null, connected: boolean, stale = false): StatusView {
  if (stale) return NO_LINK;
  if (!connected || !cam) return { tone: 'idle', label: 'Offline' };
  // Wave 3 (A21): who owns the camera says more than its phase.
  if (cam.owner === 'autofocus') return { tone: 'busy', label: 'Autofocus' };
  if (cam.owner === 'sequence') return { tone: 'busy', label: 'Sequence' };
  if (cam.owner === 'calibrate') return { tone: 'busy', label: 'Calibration' };
  if (cam.waiting_for === 'filterwheel') return { tone: 'busy', label: 'Wheel to Dark' };
  switch (cam.state) {
    case 'exposing':
      return { tone: 'busy', label: 'Exposing' };
    case 'downloading':
      return { tone: 'busy', label: 'Downloading' };
    case 'live':
      // Running as asked: --status-ok. The LIVE chip and the toolbar toggle
      // already carry the brass; a third brass dot would dilute it (BRAND 3).
      return { tone: 'ok', label: 'Live' };
    case 'error':
      return { tone: 'error', label: 'Error' };
    default:
      return { tone: 'ok', label: 'Idle' };
  }
}

export function mountStatus(m: MountState | null, connected: boolean, stale = false): StatusView {
  if (stale) return NO_LINK;
  if (!connected || !m) return { tone: 'idle', label: 'Offline' };
  switch (m.state) {
    case 'parked':
      return { tone: 'idle', label: 'Parked' };
    case 'slewing':
      return { tone: 'busy', label: 'Slewing' };
    case 'tracking':
      return { tone: 'ok', label: 'Tracking' };
    case 'error':
      return { tone: 'error', label: 'Error' };
    default:
      // Unparked and not tracking: the field drifts (Qt shows "Tracking OFF" in warning).
      return m.tracking ? { tone: 'ok', label: 'Tracking' } : { tone: 'busy', label: 'Not tracking' };
  }
}

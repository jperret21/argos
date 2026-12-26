<!--
  The small drawings of the Calibrate panel: what the hands do. Original ARGOS drawings in the
  icon grammar (BRAND 6): one 1.5 stroke, round caps and joins, currentColor, 0 / 45 / 90
  degrees, circular arcs, explicit dashes, no text. Drawn 1:1 on a 120 x 96 grid (they are
  pictures, not icons: no inventory id). Always beside the words that say the same thing, so
  they are hidden from screen readers.

  The quarter turn is seen from above: the tablet before (dashes), after (solid), and the dot
  that marks its top edge, which moves from the top to the right along the arrow.
-->
<script lang="ts">
  import type { DrawingId } from './calibrate';

  let { id, width = 120 }: { id: NonNullable<DrawingId>; width?: number } = $props();
  const side = $derived(id !== 'turn' && id !== 'dim' && id !== 'raise' && id !== 'lit' && id !== 'arm');
  const cloth = $derived(id === 'cloth' || id === 'cloth-off');
  const off = $derived(id === 'cloth-off' || id === 'tablet-off');
</script>

<svg viewBox="0 0 120 96" {width} height={width * 0.8} fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" data-drawing={id}>
  {#if side}
    <!-- The telescope from the side: the tube looking up, its lens, its foot. -->
    {#if id === 'cloth'}
      <path d="M42 78V88.5M78 78V88.5M30 88.5H90" />
      <!-- The cloth hangs over the tube, down to its foot. -->
      <path class="hand" d="M36 27H84Q88.5 27 89.25 31.5L95.25 72Q90 78 84 73.5T72 73.5T60 73.5T48 73.5T36 73.5T24.75 72L30.75 31.5Q31.5 27 36 27z" />
      <path class="hand" d="M45 42L42 63M60 39V63M75 42L78 63" />
    {:else}
      <path d="M42 48V88.5M78 48V88.5M{cloth || off ? '30 88.5H90' : '18 88.5H102'}" />
      <!-- The tablet rests on a support, never on the telescope. -->
      {#if !cloth && !off}<path d="M27 40.5V88.5M93 40.5V88.5" />{/if}
      <ellipse cx="60" cy="48" rx="18" ry="4.5" />
      {#if cloth}
        <path class="hand" d="M36 12H84Q87 12 87.75 15L90.75 27Q85.5 31.5 80.25 28.5T69.75 28.5T60 28.5T50.25 28.5T39.75 28.5T29.25 27L32.25 15Q33 12 36 12z" />
      {:else}
        <rect class="hand" x="24" y={off ? 13.5 : id === 'paper' ? 27 : 33} width="72" height="6" rx="2.25" />
        {#if id === 'paper'}<path class="hand" d="M18 38.25H102" />{/if}
        {#if id === 'tablet'}<path d="M51 58.5V66M60 58.5V72M69 58.5V66" />{/if}
      {/if}
      {#if off}<path class="hand" d="M105 39V15M99.75 20.25L105 15L110.25 20.25" />{/if}
    {/if}
  {:else if id === 'turn'}
    <circle cx="54" cy="51" r="9" />
    <circle cx="54" cy="51" r="1.5" fill="currentColor" stroke="none" />
    <!-- Before: portrait, in dashes. -->
    <path d="M36 33V28.5Q36 24 40.5 24H45M51 24H57M63 24H67.5Q72 24 72 28.5V33M36 69V73.5Q36 78 40.5 78H45M51 78H57M63 78H67.5Q72 78 72 73.5V69" />
    <!-- After: landscape. -->
    <rect class="hand" x="27" y="33" width="54" height="36" rx="4.5" />
    <circle cx="54" cy="28.5" r="1.875" fill="currentColor" stroke="none" />
    <circle class="hand dot" cx="75.75" cy="51" r="2.25" />
    <!-- The quarter turn itself, top to right. -->
    <path class="hand" d="M54 12A39 39 0 0 1 93 51M86.25 44.25L93 51L99.75 44.25" />
  {:else if id === 'lit'}
    <!-- The tablet's face, white from edge to edge. -->
    <rect class="hand" x="30" y="27" width="60" height="42" rx="4.5" />
    <path d="M60 18V10.5M60 78V85.5M21 48H13.5M99 48H106.5M23.25 20.25L18 15M96.75 20.25L102 15M23.25 75.75L18 81M96.75 75.75L102 81" />
  {:else if id === 'dim' || id === 'raise'}
    <!-- The tablet's face, its brightness slider, and the way to push it. -->
    <rect x="18" y="16.5" width="84" height="63" rx="4.5" />
    <path d={id === 'dim' ? 'M30 60H37.5M54 60H90' : 'M30 60H66M82.5 60H90'} />
    <circle class="hand" cx={id === 'dim' ? 45.75 : 74.25} cy="60" r="6" />
    <path class="hand" d={id === 'dim' ? 'M78 37.5H45M50.25 32.25L45 37.5L50.25 42.75' : 'M42 37.5H75M69.75 32.25L75 37.5L69.75 42.75'} />
  {:else if id === 'arm'}
    <!-- Closed (dashes, folded on the body) and open (upright). -->
    <path d="M24 84H78M33 84V48H48V84" />
    <path d="M51 78H57M63 78H69M75 78H81M87 78H93M96 75V69M96 63V60H90M84 60H78M72 60H66M60 60H54" />
    <path class="hand" d="M31.5 48V13.5Q31.5 9 36 9H45Q49.5 9 49.5 13.5V48z" />
    <path class="hand" d="M90 48A34.5 34.5 0 0 0 61.5 15M68.25 11.25L61.5 15L64.5 21.75" />
  {/if}
</svg>

<style>
  svg {
    display: block;
    flex: none;
    color: var(--fg-muted);
  }
  /* What the hands move is brighter than what stays: a second cue besides the arrow. */
  .hand {
    stroke: var(--fg);
  }
  .dot {
    fill: var(--fg);
    stroke: none;
  }
</style>

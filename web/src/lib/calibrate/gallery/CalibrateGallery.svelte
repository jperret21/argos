<!--
  Component gallery, Calibrate mode (development only, part of /?gallery=1): the panel in every
  state of the contract, at the band's size at 1440 x 900 (947 px) and 1280 x 800 (787 px), then
  as the one-row summary. Sections [data-gallery="calibrate"], one figure per state
  ([data-cal="<id>"]).
-->
<script lang="ts">
  import CalibratePanel from '../CalibratePanel.svelte';
  import { FIXTURES, type Fixture } from './fixtures';

  const pick = (ids: string[]) => FIXTURES.filter((f) => ids.includes(f.id));
  const small = pick(['idle', 'unavailable', 'ready', 'place', 'frames', 'turn', 'uneven', 'done', 'device']);
  const row = pick(['idle', 'unavailable', 'ready', 'place', 'frames', 'turn', 'uneven', 'done', 'stale']);
  const noop = () => {};
</script>

{#snippet panel(f: Fixture, w: number, h: number, compact: boolean, key: string)}
  <figure data-cal="{key}{f.id}">
    <div class="frame" style:width="{w}px" style:height="{h}px">
      <CalibratePanel record={f.record} stale={f.stale} unsupported={f.unsupported} refused={f.refused} details={f.details} setup={f.setup} {compact} onstart={noop} onnext={noop} onstop={noop} onclose={noop} />
    </div>
    <figcaption>{f.cap}</figcaption>
  </figure>
{/snippet}

<section data-gallery="calibrate" id="calibrate">
  <h2>Calibrate mode <span>darks and flats: one instruction at a time, at most two buttons, Details closed by default</span></h2>
  <div class="grid">
    {#each FIXTURES as f (f.id)}{@render panel(f, 947, 266, false, '')}{/each}
  </div>
</section>
<section data-gallery="calibrate-1280" id="calibrate-1280">
  <h2>Calibrate mode at 1280 x 800</h2>
  <div class="grid">
    {#each small as f (f.id)}{@render panel(f, 787, 256, false, '1280-')}{/each}
  </div>
</section>
<section data-gallery="calibrate-compact" id="calibrate-compact">
  <h2>Calibrate mode, one row <span>the drawer is open</span></h2>
  <div class="grid">
    {#each row as f (f.id)}{@render panel(f, 787, 78, true, 'row-')}{/each}
  </div>
</section>

<style>
  .grid {
    display: flex;
    flex-wrap: wrap;
    gap: var(--space-5);
  }
  figure {
    margin: 0;
  }
  .frame {
    border: var(--border-w) solid var(--border-soft);
    background: var(--bg-2);
  }
  figcaption {
    margin-top: var(--space-1);
    color: var(--text-muted);
    font-size: var(--text-xs);
  }
</style>

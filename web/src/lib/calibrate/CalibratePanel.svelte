<!--
  Calibrate mode (notes/roadmap/design/09-calibration-panel.md): darks and flats for a person
  who has never taken a flat. Content of the task band under the image.
  - Idle: the two tasks, each with a drawing, one line of instruction, its time and one button.
  - Flats first show the tablet's preparation (three lines), then how to hold it.
  - A set under way: ONE instruction in large text (--watch-s: read from about 1 m, the
    observer stands at the telescope), what goes on above it, at most two buttons.
  - Details, closed by default: the exposure found, level, gain, filter, counts, folder.
  - The words come from calibrate.ts (screenOf); nothing is decided here.
  - The instruction is a polite live region; the frame counter is not. When the pressed button
    goes away with its screen, the focus goes to the instruction, never to another button (a
    second Enter must not stop the set).
-->
<script lang="ts">
  import { tick } from 'svelte';
  import Control from '../components/Control.svelte';
  import { reducedMotion } from '../components/motion.svelte';
  import NumText from '../components/NumText.svelte';
  import { int } from '../format/number';
  import { aboutMinutes, detailRows, lostScreen, screenOf, setupScreen, TASKS, type ActionId, type CalibrateKind, type CalibrateRecord, type Setup } from './calibrate';
  import Drawing from './Drawing.svelte';

  interface Props {
    record: CalibrateRecord | null;
    /** The server link is down: the record is the last one received. */
    stale?: boolean;
    unsupported?: boolean;
    refused?: string | null;
    busy?: CalibrateKind | 'next' | 'stop' | null;
    read?: number | null;
    /** One short row (the drawer is open, or the band was dragged low). */
    compact?: boolean;
    /** Gallery: Details open. */
    details?: boolean;
    /** Gallery: a page of the tablet's preparation. */
    setup?: Setup | null;
    onstart: (kind: CalibrateKind) => void;
    onnext: () => void;
    onstop: () => void;
    onclose: () => void;
  }
  let {
    record,
    stale = false,
    unsupported = false,
    refused = null,
    busy = null,
    read = null,
    compact = false,
    details = false,
    setup = null,
    onstart,
    onnext,
    onstop,
    onclose,
  }: Props = $props();

  const KINDS: readonly CalibrateKind[] = ['darks', 'flats'];
  // svelte-ignore state_referenced_locally (the gallery's starting value; the observer owns it after)
  let page = $state<Setup | null>(setup);
  const setScreen = $derived(record ? screenOf(record, read) : null);
  const screen = $derived(stale ? lostScreen(record) : (setScreen ?? (page ? setupScreen(page) : null)));
  // A set started (here or on another screen): the preparation is over.
  $effect(() => {
    if (setScreen) page = null;
  });
  /** Why nothing can start now: visible text, not only the buttons' tooltip. */
  const blocked = $derived(
    unsupported
      ? 'This ARGOS server cannot take calibration frames.'
      : !record
        ? 'Waiting for the telescope’s state.'
        : record.available
          ? null
          : (record.reason ?? 'Not available now.'),
  );
  // svelte-ignore state_referenced_locally (the gallery's starting value; the observer owns it after)
  let open = $state(details);
  const rows = $derived(record ? detailRows(record) : []);
  const uid = $props.id();

  let root: HTMLElement | undefined = $state();
  let sayEl: HTMLElement | undefined = $state();

  function act(id: ActionId): void {
    if (id === 'next') onnext();
    else if (id === 'stop') onstop();
    else if (id === 'again') onstart(record?.kind ?? 'flats');
    else if (id === 'place') page = 'place';
    else if (id === 'take') onstart('flats');
    else if (id === 'list') page = null;
    else onclose();
  }
  const isBusy = (id: ActionId) => (id === 'next' && busy === 'next') || (id === 'stop' && busy === 'stop') || ((id === 'again' || id === 'take') && (busy === 'darks' || busy === 'flats'));

  // The pressed button went away with its screen: keep the keyboard in the panel.
  let hadFocus = false;
  $effect.pre(() => {
    void screen;
    hadFocus = !!root?.contains(document.activeElement);
    void tick().then(() => {
      if (hadFocus && root && !root.contains(document.activeElement)) (sayEl ?? root).focus({ preventScroll: true });
    });
  });
</script>

{#snippet refusal()}
  {#if refused}<p class="refused" role="alert"><span class="mark t-act" aria-hidden="true"></span><span><NumText text={refused} /></span></p>{/if}
{/snippet}

<div class="cal" class:compact class:listing={!screen} bind:this={root} role="group" aria-label="Darks and flats" tabindex="-1" data-calibrate={stale ? 'stale' : (record?.state ?? 'none')} data-problem={record?.problem ?? undefined}>
  <div class="main" class:drawn={!!screen?.drawing && !compact}>
    {#if screen?.drawing && !compact}<div class="pic" style:grid-row="1 / span {1 + (screen.progress ? 1 : 0) + (screen.actions.length ? 1 : 0)}"><Drawing id={screen.drawing} width={150} /></div>{/if}
    <div class="live" aria-live="polite">
      {#if screen}
        <div class="words">
          <p class="why">
            {#if screen.tone === 'busy'}
              <svg class="spinner" class:still={reducedMotion()} viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3.75a8.25 8.25 0 1 1 -8.25 8.25" /></svg>
            {:else}
              <span class="mark t-{screen.tone}" aria-hidden="true"></span>
            {/if}
            <span><NumText text={compact && screen.lines ? screen.lines.join(' ') : screen.why} /></span>
          </p>
          <p class="say" class:long={screen.say.length > 70} bind:this={sayEl} tabindex="-1"><NumText text={screen.say} /></p>
          {#if screen.lines && !compact}<ol class="lines">{#each screen.lines as l (l)}<li>{l}</li>{/each}</ol>{/if}
          {#if screen.more && !compact}<p class="more"><NumText text={screen.more} /></p>{/if}
        </div>
      {:else if blocked}
        <p class="blocked"><span class="mark t-act" aria-hidden="true"></span><span><NumText text={blocked} /></span></p>
      {/if}
    </div>

    {#if screen}
      {#if screen.progress}
        {@const p = screen.progress}
        <div class="progress">
          <div class="bar" role="progressbar" aria-label={screen.why} aria-valuemin={0} aria-valuemax={p.total} aria-valuenow={p.done}>
            <span style:width="{(100 * p.done) / p.total}%"></span>
          </div>
          <span class="count num">{int(p.done)} / {int(p.total)}</span>
        </div>
      {/if}
      {#if screen.actions.length}
        <div class="actions">
          {#each screen.actions as a, i (a.id)}
            {#if a.id === 'stop'}
              <Control icon="stop" label="Stop" showLabel variant="secondary" glyphTone="danger" size={compact ? 's' : 'l'} tooltip="none" busy={isBusy('stop')} onclick={() => act('stop')} />
            {:else}
              <Control
                label={a.label}
                variant={i === 0 ? 'primary' : 'secondary'}
                size={compact ? 's' : 'l'}
                tooltip="top"
                busy={isBusy(a.id)}
                disabledReason={a.id === 'again' || a.id === 'take' ? blocked : null}
                onclick={() => act(a.id)}
              />
            {/if}
          {/each}
        </div>
      {/if}
    {:else}
      <ol class="tasks">
        {#each KINDS as kind (kind)}
          {@const t = TASKS[kind]}
          {@const time = aboutMinutes(record?.estimate_s[kind] ?? null)}
          <li>
            {#if !compact}<Drawing id={kind === 'darks' ? 'cloth' : 'tablet'} width={90} />{/if}
            <div class="task">
              <p class="title" id="{uid}-{kind}">{t.title}{#if time}<span class="time"><NumText text={time} /></span>{/if}</p>
              {#if !compact}<p class="how" id="{uid}-{kind}-how">{t.how}</p>{/if}
            </div>
            {#if kind === 'darks'}
              <Control icon="capture" label={t.button} showLabel variant="primary" size={compact ? 's' : 'l'} tooltip="top" busy={busy === kind} disabledReason={blocked} onclick={() => onstart(kind)} />
            {:else}
              <Control label={t.button} variant="primary" size={compact ? 's' : 'l'} tooltip="top" disabledReason={blocked} onclick={() => (page = 'ready')} />
            {/if}
          </li>
        {/each}
      </ol>
    {/if}
    {@render refusal()}
  </div>

  {#if rows.length && !compact}
    <div class="details">
      <button type="button" class="toggle" aria-expanded={open} aria-controls="{uid}-details" onclick={() => (open = !open)}>
        <svg class="chev" class:open viewBox="0 0 24 24" aria-hidden="true"><path d="M9.75 6.75L15 12L9.75 17.25" /></svg>Details
      </button>
      <dl id="{uid}-details" hidden={!open}>
        {#each rows as r (r.k)}<div><dt>{r.k}</dt><dd class="num" title={r.title}>{r.v}</dd></div>{/each}
      </dl>
    </div>
  {/if}
</div>

<style>
  .cal {
    display: flex;
    flex-direction: column;
    height: 100%;
    min-height: 0;
    padding: var(--space-3) var(--space-5) var(--space-2);
    overflow-y: auto;
    color: var(--fg);
    outline: none;
  }
  p {
    margin: 0;
  }
  .main {
    display: flex;
    flex: 1 0 auto;
    flex-direction: column;
    justify-content: center;
    gap: var(--space-3);
  }
  /* The drawing on the left, everything to read and press on one left edge beside it. */
  .main.drawn {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr);
    align-content: center;
    column-gap: var(--space-6);
  }
  .drawn > :global(*) {
    grid-column: 2;
  }
  .drawn > .pic {
    grid-column: 1;
    align-self: center;
  }
  .listing .live:empty {
    display: none;
  }
  .why {
    display: flex;
    align-items: center;
    gap: var(--space-3);
    color: var(--text-muted);
    font-size: var(--text-xl);
    line-height: var(--leading-normal);
  }
  .say {
    color: var(--fg);
    font-size: var(--watch-s);
    font-weight: var(--weight-semibold);
    line-height: var(--leading-tight);
    text-wrap: balance;
  }
  .say.long {
    font-size: var(--text-2xl);
  }
  .say:focus-visible {
    outline: var(--focus-ring-w) solid var(--focus-ring);
    outline-offset: var(--focus-ring-offset);
  }
  .more {
    margin-top: var(--space-1);
    color: var(--text-muted);
    font-size: var(--text-xl);
    line-height: var(--leading-normal);
  }

  /* The levels of BRAND 8, each beside its words: attention = a bar over a dot. */
  .mark {
    flex: none;
    width: 10px;
    height: 10px;
    border-radius: var(--radius-round);
  }
  .t-ok {
    background: var(--status-ok);
  }
  .t-idle {
    box-shadow: inset 0 0 0 1.5px var(--status-idle);
  }
  .t-error {
    background: var(--danger);
  }
  .t-act {
    width: 3px;
    height: 15px;
    border-radius: 0;
    background: linear-gradient(var(--warning) 0 9px, transparent 9px 12px, var(--warning) 12px 15px);
  }

  .spinner,
  .chev {
    flex: none;
    width: 16px;
    height: 16px;
    fill: none;
    stroke: currentColor;
    stroke-width: 1.5;
    stroke-linecap: round;
    stroke-linejoin: round;
  }
  .spinner {
    animation: turn 0.9s linear infinite;
  }
  .spinner.still {
    animation: none;
  }
  @keyframes turn {
    to {
      transform: rotate(360deg);
    }
  }

  .progress {
    display: flex;
    align-items: center;
    gap: var(--space-4);
  }
  .bar {
    flex: 1;
    height: var(--space-2);
    border-radius: var(--radius-s);
    background: var(--border-soft);
    overflow: hidden;
  }
  .bar span {
    display: block;
    height: 100%;
    background: var(--fg-muted);
  }
  .count {
    color: var(--fg);
    font-size: var(--text-2xl);
    white-space: nowrap;
  }
  .actions {
    display: flex;
    gap: var(--space-3);
  }
  .actions :global(.ctl) {
    min-width: 112px;
  }

  .lines {
    margin: var(--space-1) 0 0;
    padding-left: var(--space-6);
    font-size: var(--text-xl);
    line-height: var(--leading-normal);
  }
  .lines li::marker {
    color: var(--text-muted);
    font-family: var(--font-mono);
  }
  .tasks {
    display: flex;
    flex-direction: column;
    gap: var(--space-3);
    margin: 0;
    padding: 0;
    list-style: none;
  }
  .tasks li {
    display: flex;
    align-items: center;
    gap: var(--space-5);
  }
  .tasks li + li {
    padding-top: var(--space-3);
    border-top: var(--border-w) solid var(--border-soft);
  }
  .task {
    flex: 1;
    min-width: 0;
  }
  .title {
    display: flex;
    align-items: baseline;
    gap: var(--space-4);
    font-size: var(--text-2xl);
    font-weight: var(--weight-semibold);
    line-height: var(--leading-tight);
  }
  .time {
    color: var(--text-muted);
    font-size: var(--text-m);
    font-weight: var(--weight-regular);
  }
  .how {
    color: var(--fg);
    font-size: var(--text-xl);
    line-height: var(--leading-tight);
    margin-top: var(--space-1);
  }
  .blocked,
  .refused {
    display: flex;
    align-items: center;
    gap: var(--space-3);
    color: var(--fg);
    font-size: var(--text-xl);
    line-height: var(--leading-tight);
  }
  .refused {
    font-size: var(--text-m);
  }

  .details {
    display: flex;
    flex: none;
    align-items: baseline;
    gap: var(--space-4);
    margin-top: var(--space-2);
  }
  .toggle {
    display: inline-flex;
    flex: none;
    align-items: center;
    gap: var(--space-1);
    height: 24px;
    padding: 0 var(--space-2) 0 0;
    border: none;
    border-radius: var(--radius-s);
    background: transparent;
    color: var(--text-muted);
    font: inherit;
    font-size: var(--text-s);
    cursor: pointer;
  }
  .toggle:hover {
    background: var(--hover-bg);
    color: var(--fg);
  }
  .toggle:focus-visible {
    outline: var(--focus-ring-w) solid var(--focus-ring);
    outline-offset: 1px;
  }
  .chev.open {
    transform: rotate(90deg);
  }
  dl {
    display: flex;
    flex-wrap: wrap;
    gap: 2px var(--space-4);
    margin: 0;
    font-size: var(--text-s);
  }
  dl[hidden] {
    display: none;
  }
  dl div {
    display: flex;
    gap: var(--space-2);
  }
  dt {
    color: var(--text-muted);
  }
  dd {
    margin: 0;
    overflow-wrap: anywhere;
  }
  .num {
    font-family: var(--font-mono);
    font-variant-numeric: var(--numeric);
  }

  /* One short row: the words, the count, the buttons. */
  .compact {
    padding: var(--space-1) var(--space-4);
  }
  .compact .main {
    flex: 1;
    flex-direction: row;
    align-items: center;
    justify-content: flex-start;
    gap: var(--space-4);
  }
  .compact .live {
    flex: 1 1 auto;
    min-width: 0;
  }
  .compact.listing .live {
    flex: 0 1 auto;
  }
  .compact .why {
    font-size: var(--text-s);
  }
  .compact .say,
  .compact .blocked {
    font-size: var(--text-xl);
  }
  .compact .progress {
    flex: 0 1 180px;
  }
  .compact .count,
  .compact .title {
    font-size: var(--text-l);
  }
  .compact .actions :global(.ctl) {
    min-width: 0;
  }
  .compact .tasks {
    flex: 1;
    flex-direction: row;
    gap: var(--space-5);
  }
  .compact .tasks li + li {
    padding: 0;
    border: none;
  }
  .compact .tasks li {
    gap: var(--space-3);
  }
  .compact .task {
    flex: none;
  }
</style>

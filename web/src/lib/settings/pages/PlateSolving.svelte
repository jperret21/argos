<!--
  Settings › Plate solving (02 1.9, 1.14, W5; M30, M35, M37). The ASTAP
  status (A81: the program the solve would run, the star database and the
  -D / -d flags it passes) is re-read after every change of the three ASTAP
  keys, from any client. The database set and a database folder are passed
  together (-D and -d, S24). The automatic-solving keys sit under Advanced
  (Q-C4). With no ASTAP, [Install ASTAP] starts the server's `astap_install` job
  (the program, and D05 when no star database is found); with ASTAP alone,
  [Download star database] starts `star_database` (D05, 102 MB). Only on a press;
  the progress survives a reload.
-->
<script lang="ts">
  import type { AstapState } from '../../api/types';
  import type { JobEntry } from '../../app/jobs';
  import { useApp } from '../../app/state.svelte';
  import Control from '../../components/Control.svelte';
  import JobProgress from '../../components/JobProgress.svelte';
  import StatusBadge from '../../components/StatusBadge.svelte';
  import SettingsBlock from '../SettingsBlock.svelte';

  interface Props {
    query?: string;
  }
  let { query = '' }: Props = $props();

  const app = useApp();
  const KEYS = [
    'astrometry.astap_path',
    'astrometry.database_path',
    'astrometry.database',
    'astrometry.search_radius_deg',
    'astrometry.downsample',
    'astrometry.use_scale_hint',
    'astrometry.grid_spacing_arcmin',
    'astrometry.live_search_radius_deg',
    'astrometry.live_resolve_s',
    'astrometry.live_resolve_arcmin',
    'astrometry.live_timeout_s',
  ];

  let astap = $state.raw<AstapState | null>(null);
  let loading = $state(false);
  let error: string | null = $state(null);

  const watched = $derived(
    [
      app.configValues?.['astrometry.astap_path'],
      app.configValues?.['astrometry.database_path'],
      app.configValues?.['astrometry.database'],
    ].join('|'),
  );

  async function refresh(): Promise<void> {
    loading = true;
    try {
      astap = await app.client.astap();
      error = null;
    } catch (err) {
      error = err instanceof Error ? err.message : String(err);
    } finally {
      loading = false;
    }
  }

  $effect(() => {
    void watched;
    if (app.linkOpen) void refresh();
  });

  const found = $derived(!!astap?.astap);

  // -- Installing ASTAP, or its star database alone ----------------------------
  const active = (j: JobEntry | null): boolean => j?.state === 'queued' || j?.state === 'running';
  const programJob = $derived(app.jobs.latest('astap_install'));
  const databaseJob = $derived(app.jobs.latest('star_database'));
  const programShown = $derived(
    active(programJob) || (!active(databaseJob) && (!found || (programJob?.state === 'failed' && !databaseJob))),
  );
  const job = $derived(programShown ? programJob : databaseJob);
  const downloading = $derived(active(job));
  let starting = $state(false);
  let downloadError: string | null = $state(null);

  // Also for a download started before a reload, or in another window.
  // A failed or cancelled install may still have placed the program.
  const ended = $derived(
    [programJob, databaseJob].map((j) => (j && !active(j) ? j.id : '')).join('|'),
  );
  $effect(() => {
    if (ended === '|') return;
    void refresh();
    app.refreshAstap();
  });

  async function download(program: boolean): Promise<void> {
    if (starting || downloading) return;
    starting = true;
    downloadError = null;
    try {
      const answer = await (program ? app.client.startAstapInstall() : app.client.startStarDatabase());
      app.jobs.ingest(answer.job);
      starting = false;
      const final = await app.waitJob(answer.job_id);
      if (final.state !== 'done') return;
      // A folder or set that names a missing database would hide the one just installed.
      const stale = {
        ...(app.configValues?.['astrometry.database_path'] ? { 'astrometry.database_path': '' } : {}),
        ...(![undefined, '', 'D05'].includes(app.configValues?.['astrometry.database'] as string | undefined)
          ? { 'astrometry.database': '' }
          : {}),
      };
      if (Object.keys(stale).length) await app.patchConfig(stale);
    } catch (err) {
      downloadError = err instanceof Error ? err.message : String(err);
    } finally {
      starting = false;
    }
  }
</script>

<div class="page">
  {#if !query}
    <section class="astap" aria-labelledby="astap-title">
      <div class="head">
        <h3 class="title" id="astap-title">ASTAP</h3>
        {#if astap}
          <StatusBadge tone={found ? 'ok' : 'error'} label={found ? 'Found' : 'Not found'} />
          {#if found}
            <StatusBadge tone={astap.database_found ? 'ok' : 'busy'} label={astap.database_found ? 'Star database found' : 'No star database'} />
          {/if}
        {/if}
        <span class="spacer"></span>
        <Control
          icon="refresh"
          label="Detect again"
          size="xs"
          variant="ghost"
          tooltip="top"
          busy={loading}
          disabledReason={app.linkOpen ? null : 'the ARGOS server is not reachable'}
          onclick={() => void refresh()}
        />
      </div>
      {#if error}
        <p class="line bad">{error}</p>
      {:else if astap}
        {#if !found || !astap.database_found}<p class="line">{astap.message}</p>{/if}
        {#if astap.astap}<p class="line"><span class="key">Program</span><span class="mono">{astap.astap}</span></p>{/if}
        {#if astap.database_dir}
          <p class="line">
            <span class="key">Database</span><span class="mono">{astap.database_dir}</span>
            <span class="muted">({astap.database_source === 'configured' ? 'the folder set below' : 'detected'})</span>
          </p>
        {/if}
        {#if astap.database_args.length}
          <p class="line"><span class="key">Solve flags</span><span class="mono">{astap.database_args.join(' ')}</span></p>
        {/if}
        {#if astap.database_ignored}
          <p class="line note">The database set {astap.database} is not passed to ASTAP.</p>
        {/if}
        {#if job && (downloading || job.state === 'failed' || !found || !astap.database_found)}
          <div class="download">
            <JobProgress
              {job}
              title={programShown ? 'ASTAP' : 'Star database'}
              now={app.clock}
              oncancel={(id) => void app.jobs.cancel(id)}
              ondismiss={(id) => app.jobs.dismiss(id)}
              onretry={() => void download(programShown)}
            />
          </div>
        {/if}
        {#if astap.installable && !downloading && job?.state !== 'failed'}
          <div class="download offer">
            <Control
              icon="save"
              label="Install ASTAP"
              showLabel
              size="s"
              tooltip="top"
              tooltipText="The ASTAP program by Han Kleijn (free, MPL 2.0), from its project on SourceForge"
              busy={starting}
              disabledReason={app.linkOpen ? null : 'the ARGOS server is not reachable'}
              onclick={() => void download(true)}
            />
            <span class="muted">
              {astap.database_found ? 'About 1 MB.' : 'With its D05 star database, about 100 MB.'} Needs the internet: the Seestar's own Wi-Fi has none.
            </span>
          </div>
        {:else if !astap.database_found && !downloading && job?.state !== 'failed'}
          <div class="download offer">
            <Control
              icon="save"
              label="Download star database"
              showLabel
              size="s"
              tooltip="top"
              tooltipText="ASTAP's D05 set, about 100 MB, from the ASTAP project on SourceForge"
              busy={starting}
              disabledReason={app.linkOpen ? null : 'the ARGOS server is not reachable'}
              onclick={() => void download(false)}
            />
            <span class="muted">D05, about 100 MB. Needs the internet: the Seestar's own Wi-Fi has none.</span>
          </div>
        {/if}
        {#if downloadError}<p class="line bad" role="alert">{downloadError}</p>{/if}
      {:else}
        <p class="line muted">Detecting ASTAP…</p>
      {/if}
    </section>
  {/if}
  <SettingsBlock title="Solver" keys={KEYS.slice(0, 3)} {query} hideEmpty={!!query} />
  <SettingsBlock title="Solving" keys={KEYS.slice(3)} {query} hideEmpty={!!query} />
</div>

<style>
  .page {
    display: flex;
    flex-direction: column;
    gap: var(--space-5);
  }
  .astap {
    max-width: var(--page-max-w);
    padding: var(--space-3) var(--space-4);
    border: var(--border-w) solid var(--border-soft);
    border-radius: var(--radius-s);
    background: var(--bg-2);
  }
  .head {
    display: flex;
    align-items: center;
    gap: var(--space-3);
    min-height: 26px;
  }
  .title {
    margin: 0;
    color: var(--fg);
    font-size: var(--text-s);
    font-weight: var(--weight-semibold);
  }
  .spacer {
    flex: 1;
  }
  .line {
    display: flex;
    flex-wrap: wrap;
    gap: 0 var(--space-3);
    margin: var(--space-1) 0 0;
    color: var(--fg);
    font-size: var(--text-s);
    overflow-wrap: anywhere;
  }
  .key {
    width: 84px;
    flex: none;
    color: var(--text-muted);
  }
  .mono {
    font-family: var(--font-mono);
    font-size: var(--text-s);
  }
  .muted,
  .note {
    color: var(--text-muted);
  }
  .download {
    margin-top: var(--space-2);
    font-size: var(--text-s);
  }
  .offer {
    display: flex;
    align-items: center;
    gap: var(--space-3);
  }
  .bad {
    color: var(--fg);
  }
</style>

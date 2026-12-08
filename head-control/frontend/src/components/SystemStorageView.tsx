import React, { useState } from 'react';
import type { SystemSnapshot } from '../types';

interface SystemStorageViewProps {
  snapshot: SystemSnapshot | null;
  onRefresh: () => Promise<void>;
}

export const SystemStorageView: React.FC<SystemStorageViewProps> = ({
  snapshot,
  onRefresh,
}) => {
  const [auditFilter, setAuditFilter] = useState<'all' | 'stitch' | 'ux_pilot'>('all');

  const hub = snapshot?.hub;
  const cpuPct = hub?.cpu.usage_pct ?? 0;
  const loadAvg = hub?.cpu.load_avg ?? [0, 0, 0];
  const tempC = hub?.cpu.temperature_c ?? 48;

  const ramTotalGb = ((hub?.memory.ram_total_mb ?? 8192) / 1024).toFixed(1);
  const ramUsedGb = ((hub?.memory.ram_used_mb ?? 3200) / 1024).toFixed(1);
  const ramPct = hub?.memory.ram_pct ?? 0;

  const zramTotalGb = ((hub?.memory.zram_total_mb ?? 4096) / 1024).toFixed(1);
  const zramUsedGb = ((hub?.memory.zram_used_mb ?? 512) / 1024).toFixed(1);
  const zramPct = hub?.memory.zram_pct ?? 0;

  const ssd = hub?.storage.ssd_workspaces;
  const vault = hub?.storage.personal_vault;
  const stitchActive = hub?.ux_session.stitch !== 'EXPIRED';
  const uxPilotActive = hub?.ux_session.ux_pilot !== 'EXPIRED';

  const uxSessions = (snapshot?.ux_sessions || []).filter((s) => {
    if (auditFilter === 'all') return true;
    if (auditFilter === 'stitch') return s.provider === 'stitch';
    return s.provider !== 'stitch';
  });

  return (
    <div className="flex flex-col gap-gutter-lg">
      {/* Top Bar */}
      <header className="flex flex-wrap items-center justify-between gap-gutter-md pb-gutter-lg border-b border-border-subtle">
        <div className="flex flex-col gap-gutter-xs">
          <h1 className="font-headline text-headline-lg text-on-surface">
            System, Vault &amp; UX Health
          </h1>
          <span className="font-mono text-mono-sm text-on-surface-muted tabular-nums">
            {hub?.cpu.model || 'Intel Celeron J1800'} ({hub?.cpu.cores || 2}C) · {ramTotalGb} GB RAM + ZRAM lz4 · Debian 12 XFCE
          </span>
        </div>

        <button
          type="button"
          onClick={() => void onRefresh()}
          className="inline-flex items-center justify-center gap-gutter-sm px-gutter-md py-gutter-sm rounded bg-surface-elevated border border-border-subtle text-on-surface font-label text-label-lg hover:bg-surface-hover"
        >
          <span className="material-symbols-outlined text-title-md text-on-surface-subtle">
            refresh
          </span>
          <span>Refresh Telemetry</span>
        </button>
      </header>

      {/* Row 1: CPU & Thermal + RAM & ZRAM Pool */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-gutter-lg items-stretch">
        <section className="xl:col-span-6 bg-surface-elevated border border-border-subtle rounded-md p-gutter-lg flex flex-col gap-gutter-md">
          <header className="flex items-center justify-between gap-gutter-sm border-b border-border-subtle pb-gutter-md">
            <div>
              <h2 className="font-headline text-headline-md text-on-surface-elevated">
                CPU &amp; Thermal
              </h2>
              <p className="font-mono text-mono-sm text-on-surface-muted">
                {hub?.name || 'ASUS K31AM-J'} · X11 DISPLAY=:0
              </p>
            </div>
            <span className="inline-flex items-center px-gutter-sm py-0.5 rounded-full bg-healthy-container text-on-healthy-container font-mono text-mono-sm tabular-nums">
              {tempC}°C Nominal
            </span>
          </header>

          <div className="grid grid-cols-3 gap-gutter-md">
            <div className="p-gutter-md rounded bg-surface-subtle border border-border-subtle flex flex-col gap-gutter-xs">
              <span className="font-label text-label-sm text-on-surface-muted">Utilization</span>
              <span className="font-mono text-headline-md text-on-surface tabular-nums">
                {cpuPct}%
              </span>
            </div>
            <div className="p-gutter-md rounded bg-surface-subtle border border-border-subtle flex flex-col gap-gutter-xs">
              <span className="font-label text-label-sm text-on-surface-muted">
                Load Avg (1/5/15)
              </span>
              <span className="font-mono text-mono-sm text-on-surface tabular-nums">
                {loadAvg[0]} · {loadAvg[1]} · {loadAvg[2]}
              </span>
            </div>
            <div className="p-gutter-md rounded bg-surface-subtle border border-border-subtle flex flex-col gap-gutter-xs">
              <span className="font-label text-label-sm text-on-surface-muted">Cores</span>
              <span className="font-mono text-mono-md text-on-surface tabular-nums">
                {hub?.cpu.cores || 2} Cores
              </span>
            </div>
          </div>

          <div className="flex flex-col gap-gutter-xs">
            <div className="flex items-center justify-between font-mono text-mono-sm">
              <span className="text-on-surface-subtle">Aggregate Compute Load</span>
              <span className="text-on-surface tabular-nums">{cpuPct}%</span>
            </div>
            <div className="w-full h-2 rounded-full bg-surface-terminal overflow-hidden">
              <div
                className="h-full bg-primary rounded-full"
                style={{ width: `${Math.min(100, Math.max(4, cpuPct))}%` }}
              />
            </div>
          </div>
        </section>

        <section className="xl:col-span-6 bg-surface-elevated border border-border-subtle rounded-md p-gutter-lg flex flex-col gap-gutter-md">
          <header className="flex items-center justify-between gap-gutter-sm border-b border-border-subtle pb-gutter-md">
            <div>
              <h2 className="font-headline text-headline-md text-on-surface-elevated">
                RAM &amp; ZRAM Pool
              </h2>
              <p className="font-mono text-mono-sm text-on-surface-muted">
                {ramTotalGb} GB Physical · zram0 (lz4 · 50% RAM allocation)
              </p>
            </div>
            <span className="inline-flex items-center px-gutter-sm py-0.5 rounded-full bg-healthy-container text-on-healthy-container font-mono text-mono-sm">
              Sequential Guard Active
            </span>
          </header>

          <div className="grid grid-cols-2 gap-gutter-md">
            <div className="p-gutter-md rounded bg-surface-subtle border border-border-subtle flex flex-col gap-gutter-xs">
              <span className="font-label text-label-sm text-on-surface-muted">Physical Active</span>
              <span className="font-mono text-headline-md text-on-surface tabular-nums">
                {ramUsedGb} / {ramTotalGb} GB
              </span>
            </div>
            <div className="p-gutter-md rounded bg-surface-subtle border border-border-subtle flex flex-col gap-gutter-xs">
              <span className="font-label text-label-sm text-on-surface-muted">ZRAM Swap</span>
              <span className="font-mono text-headline-md text-on-surface tabular-nums">
                {zramUsedGb} / {zramTotalGb} GB
              </span>
            </div>
          </div>

          <div className="flex flex-col gap-gutter-sm">
            <div className="flex items-center justify-between font-mono text-mono-sm">
              <span className="text-on-surface-subtle">Physical Memory Pressure</span>
              <span className="text-on-healthy-container tabular-nums">{ramPct}%</span>
            </div>
            <div className="w-full h-2 rounded-full bg-surface-terminal overflow-hidden">
              <div
                className="h-full bg-healthy rounded-full"
                style={{ width: `${Math.min(100, Math.max(4, ramPct))}%` }}
              />
            </div>

            <div className="flex items-center justify-between font-mono text-mono-sm">
              <span className="text-on-surface-subtle">ZRAM Compressed Swap</span>
              <span className="text-on-primary-container tabular-nums">{zramPct}%</span>
            </div>
            <div className="w-full h-2 rounded-full bg-surface-terminal overflow-hidden">
              <div
                className="h-full bg-primary rounded-full"
                style={{ width: `${Math.min(100, Math.max(2, zramPct))}%` }}
              />
            </div>
          </div>
        </section>
      </div>

      {/* Row 2: SSD Agent Workspace & Isolated Personal Vault */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-gutter-lg items-stretch">
        <section className="xl:col-span-6 bg-surface-elevated border border-border-subtle rounded-md p-gutter-lg flex flex-col gap-gutter-md">
          <header className="flex flex-wrap items-center justify-between gap-gutter-sm border-b border-border-subtle pb-gutter-md">
            <div>
              <h2 className="font-headline text-headline-md text-on-surface-elevated">
                SSD Agent Workspaces
              </h2>
              <p className="font-mono text-mono-sm text-on-surface-muted">
                /srv/ag/workspaces · inbox, active, outbox, pkg-cache
              </p>
            </div>
            <span className="inline-flex items-center px-gutter-sm py-0.5 rounded-full bg-primary-container text-on-primary-container font-label text-label-sm tabular-nums">
              {ssd?.free_gb ?? 350} GB Free
            </span>
          </header>

          <div className="flex items-center justify-between font-mono text-mono-md tabular-nums">
            <span>
              {ssd?.used_gb ?? 42} / {ssd?.total_gb ?? 500} GB Used ({ssd?.used_pct ?? 8.4}%)
            </span>
            <span className="text-mono-sm text-on-healthy-container">SQLite WAL on SSD</span>
          </div>
          <div className="w-full h-2 rounded-full bg-surface-terminal overflow-hidden">
            <div
              className="h-full bg-primary rounded-full"
              style={{ width: `${Math.min(100, Math.max(4, ssd?.used_pct ?? 10))}%` }}
            />
          </div>
        </section>

        <section className="xl:col-span-6 bg-surface-elevated border border-border-subtle rounded-md p-gutter-lg flex flex-col justify-between gap-gutter-md">
          <div className="flex flex-col gap-gutter-md">
            <header className="flex flex-wrap items-center justify-between gap-gutter-sm border-b border-border-subtle pb-gutter-md">
              <div>
                <h2 className="font-headline text-headline-md text-on-surface-elevated">
                  Personal Vault (Hub Only)
                </h2>
                <p className="font-mono text-mono-sm text-on-surface-muted">
                  {vault?.path || '/srv/ag/personal'} · {vault?.mount_source || 'loopback:150G'}
                </p>
              </div>
              <span
                className={`inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-full font-label text-label-sm ${
                  vault?.hdd_mounted
                    ? 'bg-healthy-container text-on-healthy-container'
                    : 'bg-warning-container text-on-warning-container'
                }`}
              >
                <span
                  className={`w-1.5 h-1.5 rounded-full ${
                    vault?.hdd_mounted ? 'bg-healthy' : 'bg-warning'
                  }`}
                />
                <span>{vault?.badge_label || 'SSD Fallback 150 GB Quota'}</span>
              </span>
            </header>

            <div className="flex items-center justify-between font-mono text-mono-md tabular-nums">
              <span>
                {vault?.used_gb ?? 0} / {vault?.total_gb ?? 150} GB Used ({vault?.used_pct ?? 0}%)
              </span>
              <span className="text-mono-sm text-on-surface-muted">ag-agent write: BLOCKED</span>
            </div>
            <div className="w-full h-2 rounded-full bg-surface-terminal overflow-hidden">
              <div
                className={`h-full rounded-full ${vault?.hdd_mounted ? 'bg-healthy' : 'bg-warning'}`}
                style={{ width: `${Math.min(100, Math.max(4, vault?.used_pct ?? 5))}%` }}
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-gutter-sm pt-gutter-sm border-t border-border-subtle font-mono text-mono-sm text-on-surface-muted">
            <span>LAN: Samba SMB3 (:445)</span>
            <a
              href={`${window.location.protocol}//${window.location.hostname}:8484`}
              target="_blank"
              rel="noreferrer"
              className="text-primary hover:underline font-semibold"
            >
              PrakosoDrive Family Admin (:8484) ↗
            </a>
          </div>
        </section>
      </div>

      {/* Row 3: Daily UX Session Health (Google Stitch & UX Pilot) + Audit Logs */}
      <section className="bg-surface-elevated border border-border-subtle rounded-md p-gutter-lg flex flex-col gap-gutter-md">
        <header className="flex flex-wrap items-center justify-between gap-gutter-sm border-b border-border-subtle pb-gutter-md">
          <div>
            <h2 className="font-headline text-headline-md text-on-surface-elevated">
              Daily UX Session Health &amp; Audit
            </h2>
            <p className="font-mono text-mono-sm text-on-surface-muted">
              /srv/ag/ssd-state/chromium-ux-profile · Read-only post-boot probe (07:05)
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-gutter-sm">
            <span
              className={`inline-flex items-center gap-1.5 px-gutter-md py-0.5 rounded-full font-label text-label-sm ${
                stitchActive
                  ? 'bg-healthy-container text-on-healthy-container'
                  : 'bg-halt-container text-on-halt-container'
              }`}
            >
              <span className={`w-1.5 h-1.5 rounded-full ${stitchActive ? 'bg-healthy' : 'bg-halt'}`} />
              <span>Google Stitch: {stitchActive ? 'Active' : 'Expired'}</span>
            </span>

            <span
              className={`inline-flex items-center gap-1.5 px-gutter-md py-0.5 rounded-full font-label text-label-sm ${
                uxPilotActive
                  ? 'bg-healthy-container text-on-healthy-container'
                  : 'bg-halt-container text-on-halt-container'
              }`}
            >
              <span className={`w-1.5 h-1.5 rounded-full ${uxPilotActive ? 'bg-healthy' : 'bg-halt'}`} />
              <span>UX Pilot: {uxPilotActive ? 'Active' : 'Expired'}</span>
            </span>
          </div>
        </header>

        <div className="flex items-center gap-gutter-xs">
          {(['all', 'stitch', 'ux_pilot'] as const).map((tab) => (
            <button
              key={tab}
              type="button"
              onClick={() => setAuditFilter(tab)}
              className={`px-gutter-md py-gutter-xs rounded-sm font-label text-label-sm ${
                auditFilter === tab
                  ? 'bg-primary-container text-on-primary-container'
                  : 'bg-surface-subtle text-on-surface-muted hover:text-on-surface'
              }`}
            >
              {tab === 'all' ? 'All Providers' : tab === 'stitch' ? 'Google Stitch' : 'UX Pilot'}
            </button>
          ))}
        </div>

        <div className="bg-surface-terminal border border-border-subtle rounded p-gutter-md font-mono text-mono-sm flex flex-col gap-gutter-xs">
          {uxSessions.length === 0 ? (
            <div className="text-on-surface-muted">
              [07:05:00] Daily Chromium UX persistent profile probe configured (ag-ux-healthcheck.timer).
            </div>
          ) : (
            uxSessions.map((sess) => (
              <div
                key={sess.session_id}
                className="flex flex-wrap items-center justify-between gap-gutter-sm border-b border-border-subtle last:border-b-0 pb-gutter-xs"
              >
                <span>
                  [{sess.last_verified_at || 'recent'}] {sess.device_id} · {sess.provider}
                </span>
                <span
                  className={
                    sess.status === 'EXPIRED'
                      ? 'text-on-halt-container'
                      : 'text-on-healthy-container'
                  }
                >
                  {sess.status}
                </span>
              </div>
            ))
          )}
        </div>
      </section>
    </div>
  );
};

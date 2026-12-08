import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  clearStoredCredentials,
  getStoredCredentials,
  HubApiClient,
  saveStoredCredentials,
} from './api';
import { AgentQueueView } from './components/AgentQueueView';
import { DevicesView } from './components/DevicesView';
import { NetworkWifiView } from './components/NetworkWifiView';
import { OnboardingModal } from './components/OnboardingModal';
import { PowerShutdownView } from './components/PowerShutdownView';
import { RemoteDesktopView } from './components/RemoteDesktopView';
import { SystemStorageView } from './components/SystemStorageView';
import type {
  DeviceItem,
  JobItem,
  NavSection,
  SystemSnapshot,
  ThemeMode,
} from './types';

const THEME_STORAGE_KEY = 'ag_hc_theme_mode';
const PREVIEW_DISMISSED_KEY = 'ag_hc_preview_dismissed';

function applyDomTheme(mode: ThemeMode): void {
  const prefersDark =
    typeof window !== 'undefined' &&
    window.matchMedia &&
    window.matchMedia('(prefers-color-scheme: dark)').matches;
  const isDark = mode === 'dark' || (mode === 'auto' && prefersDark);
  document.documentElement.classList.toggle('dark', isDark);
}

export const App: React.FC = () => {
  const initialCreds = useMemo(() => getStoredCredentials(), []);
  const [hubUrl, setHubUrl] = useState<string>(initialCreds.hubUrl);
  const [bearerToken, setBearerToken] = useState<string>(initialCreds.bearerToken);
  const [setupOpen, setSetupOpen] = useState<boolean>(
    () =>
      !initialCreds.bearerToken &&
      sessionStorage.getItem(PREVIEW_DISMISSED_KEY) !== '1'
  );

  const [themeMode, setThemeMode] = useState<ThemeMode>(() => {
    const saved = localStorage.getItem(THEME_STORAGE_KEY) as ThemeMode | null;
    return saved === 'light' || saved === 'dark' || saved === 'auto' ? saved : 'auto';
  });

  const [activeNav, setActiveNav] = useState<NavSection>('queue');
  const [wifiTargetDevice, setWifiTargetDevice] = useState<string | undefined>(undefined);
  const [remoteTargetDevice, setRemoteTargetDevice] = useState<string | undefined>(undefined);

  const [devices, setDevices] = useState<DeviceItem[]>([]);
  const [jobs, setJobs] = useState<JobItem[]>([]);
  const [selectedJobId, setSelectedJobId] = useState<string | null>(null);
  const [snapshot, setSnapshot] = useState<SystemSnapshot | null>(null);
  const [connError, setConnError] = useState<string>('');

  const api = useMemo(() => new HubApiClient(hubUrl, bearerToken), [hubUrl, bearerToken]);

  useEffect(() => {
    applyDomTheme(themeMode);
    localStorage.setItem(THEME_STORAGE_KEY, themeMode);

    if (themeMode !== 'auto' || typeof window === 'undefined' || !window.matchMedia) {
      return;
    }

    const mediaQuery = window.matchMedia('(prefers-color-scheme: dark)');
    const handleSchemeChange = () => {
      applyDomTheme('auto');
    };
    mediaQuery.addEventListener('change', handleSchemeChange);
    return () => {
      mediaQuery.removeEventListener('change', handleSchemeChange);
    };
  }, [themeMode]);

  const cycleTheme = () => {
    setThemeMode((prev) => (prev === 'light' ? 'dark' : prev === 'dark' ? 'auto' : 'light'));
  };

  const themeIcon =
    themeMode === 'dark' ? 'dark_mode' : themeMode === 'light' ? 'light_mode' : 'contrast';

  const refreshAll = useCallback(async () => {
    if (!bearerToken) return;
    try {
      const [devRes, jobRes, sysRes] = await Promise.all([
        api.listDevices(),
        api.listJobs(),
        api.getSystemMetrics(),
      ]);
      setDevices(devRes.devices);
      setJobs(jobRes.jobs);
      setSnapshot(sysRes);
      setConnError('');
      setSelectedJobId((prev) => {
        if (prev && jobRes.jobs.some((j) => j.job_id === prev)) return prev;
        return jobRes.jobs[0]?.job_id || null;
      });
    } catch (err) {
      const status = (err as { status?: number })?.status;
      if (status === 401) {
        clearStoredCredentials();
        setBearerToken('');
        setSetupOpen(true);
      } else {
        setConnError(err instanceof Error ? err.message : 'Hub connection degraded');
      }
    }
  }, [api, bearerToken]);

  useEffect(() => {
    if (!bearerToken) return;
    void refreshAll();
    const pollId = window.setInterval(() => {
      void refreshAll();
    }, 10000);
    const closeWs = api.openLiveWebSocket(() => {
      void refreshAll();
    });
    return () => {
      window.clearInterval(pollId);
      closeWs();
    };
  }, [api, bearerToken, refreshAll]);

  const handleOnboardingConnected = (newUrl: string, newToken: string, devName: string) => {
    saveStoredCredentials(newUrl, newToken, devName);
    sessionStorage.removeItem(PREVIEW_DISMISSED_KEY);
    setHubUrl(newUrl);
    setBearerToken(newToken);
    setSetupOpen(false);
  };

  const handleSetupLater = () => {
    sessionStorage.setItem(PREVIEW_DISMISSED_KEY, '1');
    setSetupOpen(false);
  };

  const handleDisconnectToPreview = () => {
    clearStoredCredentials();
    sessionStorage.setItem(PREVIEW_DISMISSED_KEY, '1');
    setBearerToken('');
    setDevices([]);
    setJobs([]);
    setSnapshot(null);
  };

  const selectedJob = useMemo(
    () => jobs.find((j) => j.job_id === selectedJobId) || jobs[0] || null,
    [jobs, selectedJobId]
  );

  const onlineDevicesCount = devices.filter(
    (d) => d.status === 'ONLINE' || d.status === 'BUSY'
  ).length;
  const activeJobsCount = jobs.filter(
    (j) => !['DONE', 'CANCELLED', 'FAILED_INTEGRITY_HALT'].includes(j.state)
  ).length;

  const uxPolicy = snapshot?.ux_policy || {
    ux_auto_enabled: true,
    ux_primary_provider: 'stitch' as const,
    plan_auto_approve: false,
    switchboard_accounts: [
      { id: 'Account 1', email: 'dev-primary@k31am', quota_pct: 84, active: true },
      { id: 'Account 2', email: 'dev-backup@k31am', quota_pct: 62, active: false },
      { id: 'Account 3', email: 'dev-overflow@k31am', quota_pct: 18, active: false },
    ],
  };

  const handleToggleUxAuto = async (next: boolean) => {
    await api.updateUxSettings({ ux_auto_enabled: next });
    await refreshAll();
  };

  const handleChangeUxProvider = async (prov: 'stitch' | 'ux_pilot') => {
    await api.updateUxSettings({ ux_primary_provider: prov });
    await refreshAll();
  };

  const handleToggleAutoApprove = async (next: boolean) => {
    await api.updateUxSettings({ plan_auto_approve: next });
    await refreshAll();
  };

  const handleSelectAccount = async (accId: string) => {
    await api.updateUxSettings({ active_account_id: accId });
    await refreshAll();
  };

  const handleToggleHoldShutdown = async (nextEnabled: boolean) => {
    await api.setPowerHold(nextEnabled);
    await refreshAll();
  };

  const hubCpu = snapshot?.hub.cpu;
  const hubMem = snapshot?.hub.memory;
  const vault = snapshot?.hub.storage.personal_vault;
  const power = snapshot?.power;
  const uxHealthy = snapshot?.hub.ux_session.overall_status !== 'SESSION_EXPIRED';

  return (
    <div className="min-h-screen flex flex-col lg:flex-row bg-surface text-on-surface">
      {setupOpen && (
        <OnboardingModal
          initialHubUrl={hubUrl}
          onConnected={handleOnboardingConnected}
          onSetupLater={handleSetupLater}
          onClose={handleSetupLater}
          canClose={true}
        />
      )}

      {/* Mobile Compact Sticky Top Header (< 1024px — Stitch Mobile Design) */}
      <header className="lg:hidden sticky top-0 z-20 bg-surface border-b border-border-subtle px-4 min-h-14 py-1 safe-top flex items-center justify-between">
        <div className="flex items-center gap-2.5">
          <span
            className={`inline-block w-2.5 h-2.5 rounded-full ${
              connError ? 'bg-warning' : 'bg-healthy'
            }`}
          />
          <span className="font-title text-title-md text-on-surface">
            AG Fleet · {onlineDevicesCount} Online
          </span>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={cycleTheme}
            aria-label={`Theme: ${themeMode}`}
            title={`Theme: ${themeMode.toUpperCase()} (Light / Dark / Auto)`}
            className="inline-flex items-center justify-center w-9 h-9 rounded bg-surface-elevated border border-border-subtle text-on-surface-subtle hover:text-on-surface"
          >
            <span className="material-symbols-outlined text-headline-md">{themeIcon}</span>
          </button>

          <button
            type="button"
            onClick={() => setActiveNav('devices')}
            className="inline-flex items-center gap-1 h-9 px-2.5 rounded bg-surface-hover border border-border-strong text-on-surface"
          >
            <span className="material-symbols-outlined text-title-md text-primary">add</span>
            <span className="font-label text-label-sm">Add</span>
          </button>

          <button
            type="button"
            onClick={() => setSetupOpen(true)}
            aria-label="Connection Setup"
            className="inline-flex items-center justify-center w-9 h-9 rounded bg-surface-elevated border border-border-subtle text-on-surface-subtle"
          >
            <span className="material-symbols-outlined text-title-md">tune</span>
          </button>
        </div>
      </header>

      {/* Desktop Fixed Left Sidebar (240px = w-60 — Stitch Server Dashboard Design) */}
      <aside className="hidden lg:flex lg:w-60 lg:min-h-screen shrink-0 bg-surface-subtle border-r border-border-subtle flex-col justify-between p-gutter-md gap-gutter-xl">
        <div className="flex flex-col gap-gutter-xl">
          <div className="flex flex-col gap-gutter-md">
            <div className="flex items-center justify-between gap-gutter-sm">
              <div className="flex items-center gap-gutter-sm">
                <div className="w-8 h-8 rounded bg-primary-container border border-border-strong flex items-center justify-center text-on-primary-container shrink-0">
                  <span className="material-symbols-outlined text-title-md">terminal</span>
                </div>
                <div className="flex flex-col">
                  <span className="font-headline text-headline-md text-on-surface">
                    Head Control
                  </span>
                  <span className="font-mono text-mono-sm text-on-surface-muted">
                    AG Fleet · v1.0
                  </span>
                </div>
              </div>

              <button
                type="button"
                onClick={cycleTheme}
                title={`Theme: ${themeMode.toUpperCase()} (Light / Dark / Auto)`}
                className="inline-flex items-center justify-center w-7 h-7 rounded bg-surface-elevated border border-border-subtle text-on-surface-subtle hover:bg-surface-hover hover:text-on-surface"
              >
                <span className="material-symbols-outlined text-label-lg">{themeIcon}</span>
              </button>
            </div>

            <div
              role="status"
              className={`inline-flex items-center gap-gutter-xs px-gutter-sm py-gutter-xs rounded border border-border-subtle ${
                connError
                  ? 'bg-warning-container text-on-warning-container'
                  : 'bg-healthy-container text-on-healthy-container'
              }`}
            >
              <span
                className={`w-1.5 h-1.5 rounded-full shrink-0 ${
                  connError ? 'bg-warning' : 'bg-healthy'
                }`}
              />
              <span className="font-label text-label-sm tracking-tight tabular-nums truncate">
                {snapshot?.hub.name || 'ASUS K31AM-J'} · {connError ? 'Reconnecting' : 'Hub Online'}
              </span>
            </div>
          </div>

          <nav aria-label="Primary" className="flex flex-col gap-gutter-xs">
            <button
              type="button"
              onClick={() => setActiveNav('queue')}
              className={`flex items-center justify-between gap-gutter-sm px-gutter-md py-gutter-sm rounded text-left transition-colors duration-state-change ${
                activeNav === 'queue' || activeNav === 'plan'
                  ? 'bg-surface-hover border border-border-subtle text-on-surface'
                  : 'text-on-surface-muted hover:bg-surface-hover hover:text-on-surface'
              }`}
            >
              <span className="flex items-center gap-gutter-sm">
                <span
                  className={`material-symbols-outlined text-title-md ${
                    activeNav === 'queue' ? 'text-primary' : ''
                  }`}
                >
                  dns
                </span>
                <span className="font-label text-label-lg">Agent Queue</span>
              </span>
              <span className="inline-flex items-center px-gutter-sm py-0.5 rounded-full bg-primary-container text-on-primary-container font-label text-label-sm tabular-nums">
                {activeJobsCount}
              </span>
            </button>

            <button
              type="button"
              onClick={() => setActiveNav('devices')}
              className={`flex items-center justify-between gap-gutter-sm px-gutter-md py-gutter-sm rounded text-left transition-colors duration-state-change ${
                activeNav === 'devices'
                  ? 'bg-surface-hover border border-border-subtle text-on-surface'
                  : 'text-on-surface-muted hover:bg-surface-hover hover:text-on-surface'
              }`}
            >
              <span className="flex items-center gap-gutter-sm">
                <span
                  className={`material-symbols-outlined text-title-md ${
                    activeNav === 'devices' ? 'text-primary' : ''
                  }`}
                >
                  devices
                </span>
                <span className="font-label text-label-lg">Devices</span>
              </span>
              <span className="inline-flex items-center px-gutter-sm py-0.5 rounded-full bg-healthy-container text-on-healthy-container font-label text-label-sm tabular-nums">
                {onlineDevicesCount} Online
              </span>
            </button>

            <button
              type="button"
              onClick={() => setActiveNav('remote')}
              className={`flex items-center gap-gutter-sm px-gutter-md py-gutter-sm rounded text-left transition-colors duration-state-change ${
                activeNav === 'remote'
                  ? 'bg-surface-hover border border-border-subtle text-on-surface'
                  : 'text-on-surface-muted hover:bg-surface-hover hover:text-on-surface'
              }`}
            >
              <span
                className={`material-symbols-outlined text-title-md ${
                  activeNav === 'remote' ? 'text-primary' : ''
                }`}
              >
                desktop_windows
              </span>
              <span className="font-label text-label-lg">Remote Desktop</span>
            </button>

            <button
              type="button"
              onClick={() => setActiveNav('system')}
              className={`flex items-center gap-gutter-sm px-gutter-md py-gutter-sm rounded text-left transition-colors duration-state-change ${
                activeNav === 'system'
                  ? 'bg-surface-hover border border-border-subtle text-on-surface'
                  : 'text-on-surface-muted hover:bg-surface-hover hover:text-on-surface'
              }`}
            >
              <span
                className={`material-symbols-outlined text-title-md ${
                  activeNav === 'system' ? 'text-primary' : ''
                }`}
              >
                memory
              </span>
              <span className="font-label text-label-lg">System &amp; Storage</span>
            </button>

            <button
              type="button"
              onClick={() => setActiveNav('network')}
              className={`flex items-center gap-gutter-sm px-gutter-md py-gutter-sm rounded text-left transition-colors duration-state-change ${
                activeNav === 'network'
                  ? 'bg-surface-hover border border-border-subtle text-on-surface'
                  : 'text-on-surface-muted hover:bg-surface-hover hover:text-on-surface'
              }`}
            >
              <span
                className={`material-symbols-outlined text-title-md ${
                  activeNav === 'network' ? 'text-primary' : ''
                }`}
              >
                wifi
              </span>
              <span className="font-label text-label-lg">Network &amp; Wi-Fi</span>
            </button>

            <button
              type="button"
              onClick={() => setActiveNav('power')}
              className={`flex items-center gap-gutter-sm px-gutter-md py-gutter-sm rounded text-left transition-colors duration-state-change ${
                activeNav === 'power'
                  ? 'bg-surface-hover border border-border-subtle text-on-surface'
                  : 'text-on-surface-muted hover:bg-surface-hover hover:text-on-surface'
              }`}
            >
              <span
                className={`material-symbols-outlined text-title-md ${
                  activeNav === 'power' ? 'text-primary' : ''
                }`}
              >
                power_settings_new
              </span>
              <span className="font-label text-label-lg">Power &amp; Shutdown</span>
            </button>
          </nav>
        </div>

        <div className="flex flex-col gap-gutter-xs pt-gutter-md border-t border-border-subtle">
          <span className="font-label text-label-sm text-on-surface-muted">Tailscale IPv4</span>
          <span className="font-mono text-mono-sm text-on-surface-subtle tabular-nums">
            {snapshot?.hub.tailscale_ip || '100.64.0.1'}
          </span>
          <button
            type="button"
            onClick={() => setSetupOpen(true)}
            className="mt-gutter-xs inline-flex items-center gap-gutter-xs px-gutter-sm py-1 rounded bg-surface-elevated border border-border-subtle font-label text-label-sm text-on-surface-subtle hover:text-on-surface"
          >
            <span className="material-symbols-outlined text-body-sm">settings_ethernet</span>
            <span>Hub Connection Setup</span>
          </button>
        </div>
      </aside>

      {/* Main Content Area + Desktop Bottom Telemetry Strip */}
      <div className="flex-1 min-w-0 flex flex-col justify-between">
        {!bearerToken && (
          <div
            role="region"
            aria-label="Preview Mode Notice"
            className="bg-warning-container/80 border-b border-warning/40 px-4 lg:px-gutter-xl py-2 flex flex-wrap items-center justify-between gap-gutter-sm"
          >
            <div className="flex items-center gap-gutter-xs text-on-warning-container font-body text-body-sm">
              <span className="material-symbols-outlined text-title-md">visibility</span>
              <span>
                <strong>Mode Preview:</strong> Anda sedang melihat dashboard tanpa autentikasi Hub.
              </span>
            </div>
            <button
              type="button"
              onClick={() => setActiveNav('devices')}
              className="inline-flex items-center gap-1 px-gutter-md py-1 rounded bg-primary text-on-primary font-label text-label-sm hover:opacity-90"
            >
              <span className="material-symbols-outlined text-body-sm">link</span>
              <span>Konfigurasi / Pairing Sekarang</span>
            </button>
          </div>
        )}
        <main className="flex-1 p-4 lg:p-gutter-xl pb-24 lg:pb-gutter-xl max-w-7xl w-full mx-auto">
          {(activeNav === 'queue' || activeNav === 'plan') && (
            <AgentQueueView
              api={api}
              devices={devices}
              jobs={jobs}
              selectedJob={selectedJob}
              onSelectJob={(j) => setSelectedJobId(j.job_id)}
              uxAutoEnabled={uxPolicy.ux_auto_enabled}
              uxProvider={uxPolicy.ux_primary_provider}
              autoApprove={uxPolicy.plan_auto_approve}
              accounts={uxPolicy.switchboard_accounts}
              onToggleUxAuto={(n) => void handleToggleUxAuto(n)}
              onChangeUxProvider={(p) => void handleChangeUxProvider(p)}
              onToggleAutoApprove={(n) => void handleToggleAutoApprove(n)}
              onSelectAccount={(id) => void handleSelectAccount(id)}
              onRefreshAll={refreshAll}
              focusPlanOnly={activeNav === 'plan'}
            />
          )}

          {activeNav === 'devices' && (
            <DevicesView
              api={api}
              hubUrl={hubUrl}
              bearerToken={bearerToken}
              devices={devices}
              onRefresh={refreshAll}
              onJumpToWifi={(devId) => {
                setWifiTargetDevice(devId);
                setActiveNav('network');
              }}
              onOpenRemoteDesktop={(devId) => {
                setRemoteTargetDevice(devId);
                setActiveNav('remote');
              }}
              onUpdateMainConnection={handleOnboardingConnected}
              onDisconnectMain={handleDisconnectToPreview}
            />
          )}

          {activeNav === 'remote' && (
            <RemoteDesktopView
              api={api}
              bearerToken={bearerToken}
              devices={devices}
              initialDeviceId={remoteTargetDevice}
            />
          )}

          {activeNav === 'system' && (
            <SystemStorageView snapshot={snapshot} onRefresh={refreshAll} />
          )}

          {activeNav === 'network' && (
            <NetworkWifiView
              api={api}
              devices={devices}
              hubTailscaleIp={snapshot?.hub.tailscale_ip || '100.64.0.1'}
              initialTargetDeviceId={wifiTargetDevice}
            />
          )}

          {activeNav === 'power' && (
            <PowerShutdownView
              api={api}
              devices={devices}
              powerStatus={power || null}
              onToggleHoldShutdown={handleToggleHoldShutdown}
              onRefresh={refreshAll}
            />
          )}
        </main>

        {/* Desktop Compact Bottom System & Safety Status Strip */}
        <footer className="hidden lg:block bg-surface-elevated border-t border-border-subtle px-gutter-xl py-gutter-md">
          <div className="max-w-7xl mx-auto flex flex-wrap items-center justify-between gap-gutter-md">
            <div className="flex flex-wrap items-center gap-gutter-lg">
              <div className="flex items-center gap-gutter-xs">
                <span className="font-label text-label-sm text-on-surface-muted">CPU</span>
                <span className="font-mono text-mono-sm text-on-surface tabular-nums">
                  Celeron J1800 · {hubCpu?.usage_pct ?? 0}% · {hubCpu?.temperature_c ?? 48}°C
                </span>
              </div>

              <div className="flex items-center gap-gutter-xs">
                <span className="font-label text-label-sm text-on-surface-muted">RAM/ZRAM</span>
                <span className="font-mono text-mono-sm text-on-surface tabular-nums">
                  {((hubMem?.ram_total_mb ?? 8192) / 1024).toFixed(0)} GB (
                  {((hubMem?.ram_used_mb ?? 3200) / 1024).toFixed(1)} GB active)
                </span>
              </div>

              <div className="flex items-center gap-gutter-sm">
                <span className="font-label text-label-sm text-on-surface-muted">Storage</span>
                <span
                  className={`inline-flex items-center px-gutter-sm py-0.5 rounded-full font-label text-label-sm tabular-nums ${
                    vault?.hdd_mounted
                      ? 'bg-healthy-container text-on-healthy-container'
                      : 'bg-warning-container text-on-warning-container'
                  }`}
                >
                  {vault?.badge_label || 'SSD Fallback 150 GB Quota'}
                </span>
              </div>

              <div className="flex items-center gap-gutter-xs">
                <span className="font-label text-label-sm text-on-surface-muted">UX Session</span>
                <span
                  className={`inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-full font-label text-label-sm ${
                    uxHealthy
                      ? 'bg-healthy-container text-on-healthy-container'
                      : 'bg-halt-container text-on-halt-container'
                  }`}
                >
                  <span
                    className={`w-1.5 h-1.5 rounded-full ${uxHealthy ? 'bg-healthy' : 'bg-halt'}`}
                  />
                  <span>{uxHealthy ? 'Active' : 'Expired'}</span>
                </span>
              </div>
            </div>

            <div className="flex items-center gap-gutter-sm">
              <span className="font-mono text-mono-sm text-on-surface-subtle tabular-nums">
                {power?.power_hold
                  ? `Shutdown Held · ${power.clean_count}/${power.total_gates} Gates Clean`
                  : `Idle Shutdown 19:00 · ${power?.clean_count ?? 5}/${
                      power?.total_gates ?? 5
                    } Gates Clean`}
              </span>
              <button
                type="button"
                aria-pressed={Boolean(power?.power_hold)}
                onClick={() => void handleToggleHoldShutdown(!power?.power_hold)}
                className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded bg-surface-hover border border-border-subtle text-on-surface font-label text-label-md hover:border-border-strong"
              >
                <span className="material-symbols-outlined text-label-lg text-on-warning-container">
                  {power?.power_hold ? 'play_circle' : 'pause_circle'}
                </span>
                <span>{power?.power_hold ? 'Resume Timer' : 'Hold Shutdown'}</span>
              </button>
            </div>
          </div>
        </footer>
      </div>

      {/* Mobile Bottom Navigation Bar (< 1024px — Stitch Android Controller Design) */}
      <nav
        aria-label="Mobile Primary Navigation"
        className="lg:hidden fixed bottom-0 inset-x-0 z-20 bg-surface-elevated border-t border-border-subtle safe-bottom"
      >
        <div role="tablist" className="grid grid-cols-6 px-1 py-2">
          {(
            [
              { key: 'queue', icon: 'terminal', label: 'Jobs' },
              { key: 'devices', icon: 'devices', label: 'Devices' },
              { key: 'remote', icon: 'desktop_windows', label: 'Remote' },
              { key: 'plan', icon: 'fact_check', label: 'Plan' },
              { key: 'system', icon: 'memory', label: 'System' },
              { key: 'power', icon: 'power_settings_new', label: 'Power' },
            ] as Array<{ key: NavSection; icon: string; label: string }>
          ).map((tab) => {
            const selected =
              activeNav === tab.key || (tab.key === 'power' && activeNav === 'network');
            return (
              <button
                key={tab.key}
                role="tab"
                aria-selected={selected}
                type="button"
                onClick={() => setActiveNav(tab.key)}
                className={`flex flex-col items-center justify-center gap-1 py-1 ${
                  selected ? 'text-primary' : 'text-on-surface-muted hover:text-on-surface'
                }`}
              >
                <span className="material-symbols-outlined text-headline-md">{tab.icon}</span>
                <span className="font-label text-label-sm">{tab.label}</span>
              </button>
            );
          })}
        </div>
      </nav>
    </div>
  );
};

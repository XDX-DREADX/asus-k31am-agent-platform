import React, { useState } from 'react';
import type { HubApiClient } from '../api';
import type { DeviceItem, PowerGatesStatus } from '../types';

interface PowerShutdownViewProps {
  api: HubApiClient;
  devices: DeviceItem[];
  powerStatus: PowerGatesStatus | null;
  onToggleHoldShutdown: (nextEnabled: boolean) => Promise<void>;
  onRefresh: () => Promise<void>;
}

export const PowerShutdownView: React.FC<PowerShutdownViewProps> = ({
  api,
  devices,
  powerStatus,
  onToggleHoldShutdown,
  onRefresh,
}) => {
  const agentNodes = devices.filter((d) => d.role === 'HUB_AGENT' || d.role === 'LAPTOP_AGENT');
  const [shutdownTargetId, setShutdownTargetId] = useState<string>(
    agentNodes[0]?.device_id || ''
  );
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [forceOverride, setForceOverride] = useState(false);
  const [busy, setBusy] = useState(false);
  const [feedbackMsg, setFeedbackMsg] = useState('');
  const [errorMsg, setErrorMsg] = useState('');

  const holdActive = Boolean(powerStatus?.power_hold);
  const gates = powerStatus?.gates || [];
  const cleanCount = powerStatus?.clean_count ?? 5;
  const totalGates = powerStatus?.total_gates ?? 5;

  const handleSafeShutdownNow = async () => {
    setBusy(true);
    setErrorMsg('');
    setFeedbackMsg('');
    try {
      const res = await api.triggerShutdown(shutdownTargetId || undefined, forceOverride);
      setConfirmOpen(false);
      setFeedbackMsg(
        `Perintah Safe Shutdown diterima oleh node '${res.device_id || shutdownTargetId}'.`
      );
      await onRefresh();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Permintaan shutdown ditolak.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex flex-col gap-gutter-lg">
      {/* Top Bar */}
      <header className="flex flex-wrap items-center justify-between gap-gutter-md pb-gutter-lg border-b border-border-subtle">
        <div className="flex flex-col gap-gutter-xs">
          <h1 className="font-headline text-headline-lg text-on-surface">Power &amp; Shutdown</h1>
          <span className="font-mono text-mono-sm text-on-surface-muted">
            Safe-Idle Gate (19:00 – 05:30 · 2 consecutive clean cycles = 4m) &amp; Laptop Battery Guard (&lt;20%)
          </span>
        </div>

        <button
          type="button"
          aria-pressed={holdActive}
          onClick={() => void onToggleHoldShutdown(!holdActive)}
          className={`inline-flex items-center justify-center gap-gutter-sm px-gutter-lg py-gutter-sm rounded font-label text-label-lg transition-colors duration-state-change ${
            holdActive
              ? 'bg-warning-container border border-warning text-on-warning-container'
              : 'bg-primary text-on-primary hover:opacity-90'
          }`}
        >
          <span className="material-symbols-outlined text-title-md">
            {holdActive ? 'play_circle' : 'pause_circle'}
          </span>
          <span>{holdActive ? 'Release Hold Shutdown' : 'Hold Shutdown'}</span>
        </button>
      </header>

      {errorMsg && (
        <div className="p-gutter-sm rounded bg-halt-container border border-halt text-on-halt-container font-body text-body-sm">
          {errorMsg}
        </div>
      )}
      {feedbackMsg && (
        <div className="p-gutter-sm rounded bg-healthy-container border border-healthy text-on-healthy-container font-body text-body-sm">
          {feedbackMsg}
        </div>
      )}

      {/* Mobile Compact 5-Dot Gates Summary */}
      <div className="lg:hidden grid grid-cols-5 gap-2 py-2.5 px-3 rounded bg-surface-elevated border border-border-subtle">
        {gates.map((g) => (
          <div key={g.id} className="flex flex-col items-center gap-1">
            <span
              className={`w-2.5 h-2.5 rounded-full ${g.clean ? 'bg-healthy' : 'bg-warning'}`}
            />
            <span className="font-label text-label-sm text-on-surface-muted">{g.short}</span>
          </div>
        ))}
      </div>

      {/* Row 1: Safe-Idle Schedule Window & 5/5 Safety Gates */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-gutter-lg items-stretch">
        <section className="xl:col-span-5 bg-surface-elevated border border-border-subtle rounded-md p-gutter-lg flex flex-col justify-between gap-gutter-lg">
          <div className="flex flex-col gap-gutter-md">
            <header className="flex items-center justify-between gap-gutter-sm border-b border-border-subtle pb-gutter-md">
              <div>
                <h2 className="font-headline text-headline-md text-on-surface-elevated">
                  Safe-Idle Schedule
                </h2>
                <p className="font-body text-body-sm text-on-surface-muted">
                  Evaluated every 2 minutes during night window
                </p>
              </div>
              <span
                className={`inline-flex items-center px-gutter-sm py-0.5 rounded-full font-label text-label-sm tabular-nums ${
                  cleanCount === totalGates
                    ? 'bg-healthy-container text-on-healthy-container'
                    : 'bg-warning-container text-on-warning-container'
                }`}
              >
                {cleanCount}/{totalGates} Gates Clean
              </span>
            </header>

            <div className="p-gutter-lg rounded bg-surface-terminal border border-border-subtle flex flex-col items-center justify-center gap-gutter-xs">
              <span className="font-label text-label-sm text-on-surface-muted">
                Active Auto-Shutdown Window
              </span>
              <span className="font-mono text-headline-lg text-on-surface tabular-nums">
                {powerStatus?.schedule_window || '19:00 – 05:30'}
              </span>
              <span
                className={`font-mono text-mono-sm ${
                  holdActive ? 'text-on-warning-container' : 'text-on-healthy-container'
                }`}
              >
                {holdActive
                  ? 'Hold Shutdown Tonight: ACTIVE (Auto-off bypassed)'
                  : 'Timer Armed · Requires 2 clean cycles (4m idle)'}
              </span>
            </div>

            {/* Hold Shutdown Tonight Toggle Card */}
            <div className="flex items-center justify-between gap-gutter-md p-gutter-md rounded bg-surface-subtle border border-border-subtle">
              <div className="flex flex-col">
                <span className="font-label text-label-lg text-on-surface">
                  Hold Shutdown Tonight
                </span>
                <span className="font-body text-body-sm text-on-surface-muted">
                  Bypass 19:00 idle power-off while keeping 5 gates monitored
                </span>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={holdActive}
                onClick={() => void onToggleHoldShutdown(!holdActive)}
                className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer items-center rounded-full p-0.5 transition-colors duration-state-change ${
                  holdActive ? 'bg-primary' : 'bg-surface-hover border border-border-strong'
                }`}
              >
                <span
                  className={`block h-4 w-4 rounded-full transition-transform duration-state-change ${
                    holdActive
                      ? 'bg-on-primary translate-x-5'
                      : 'bg-on-surface-muted translate-x-0'
                  }`}
                />
              </button>
            </div>
          </div>

          <div className="flex items-center justify-between pt-gutter-sm border-t border-border-subtle font-mono text-mono-sm text-on-surface-muted">
            <span>Manual power-on: LightDM X11 Ready</span>
            <span>Laptop &lt;20% Bat: Auto-Pack</span>
          </div>
        </section>

        {/* 5/5 Pre-Shutdown Safety Gates Checklist */}
        <section className="xl:col-span-7 bg-surface-elevated border border-border-subtle rounded-md p-gutter-lg flex flex-col gap-gutter-md">
          <header className="flex items-center justify-between gap-gutter-sm border-b border-border-subtle pb-gutter-md">
            <h2 className="font-headline text-headline-md text-on-surface-elevated">
              Pre-Shutdown Safety Gates ({cleanCount}/{totalGates})
            </h2>
            <span className="font-mono text-mono-sm text-on-healthy-container">
              {cleanCount === totalGates ? 'All gates passing' : 'Hold / Activity detected'}
            </span>
          </header>

          <ul className="flex flex-col gap-gutter-sm">
            {gates.map((gate) => (
              <li
                key={gate.id}
                className="flex flex-wrap items-center justify-between gap-gutter-md p-gutter-sm rounded bg-surface-subtle border border-border-subtle"
              >
                <div className="flex items-center gap-gutter-sm">
                  <span
                    className={`material-symbols-outlined text-title-md ${
                      gate.clean ? 'text-on-healthy-container' : 'text-on-warning-container'
                    }`}
                  >
                    {gate.clean ? 'check_circle' : 'pause_circle'}
                  </span>
                  <span className="font-label text-label-lg text-on-surface">{gate.label}</span>
                </div>
                <span className="font-mono text-mono-sm text-on-surface-muted tabular-nums">
                  {gate.detail}
                </span>
              </li>
            ))}
          </ul>
        </section>
      </div>

      {/* Row 2: Immediate Safe Shutdown Now (Destructive Zone) */}
      <section className="bg-surface-elevated border border-border-subtle rounded-md p-gutter-lg flex flex-col gap-gutter-md">
        <header className="flex flex-wrap items-center justify-between gap-gutter-sm border-b border-border-subtle pb-gutter-md">
          <div>
            <h2 className="font-headline text-headline-md text-on-surface-elevated">
              Immediate Power Control
            </h2>
            <p className="font-body text-body-sm text-on-surface-muted">
              Triggers graceful `systemctl poweroff` on the selected node. Automatically blocked (HTTP 409) if Hold Shutdown is active or a job is running unless Force Override is checked.
            </p>
          </div>
          <span className="inline-flex items-center px-gutter-sm py-0.5 rounded-full bg-halt-container text-on-halt-container font-label text-label-sm">
            ACPI Poweroff
          </span>
        </header>

        <div className="flex flex-wrap items-center justify-between gap-gutter-md">
          <div className="flex flex-wrap items-center gap-gutter-md">
            <select
              aria-label="Target Device for Shutdown"
              value={shutdownTargetId}
              onChange={(e) => setShutdownTargetId(e.target.value)}
              className="bg-surface-terminal border border-border-subtle rounded px-gutter-md py-gutter-sm font-mono text-mono-sm text-on-surface"
            >
              {agentNodes.map((n) => (
                <option key={n.device_id} value={n.device_id}>
                  {n.name} ({n.role})
                </option>
              ))}
            </select>

            <label className="inline-flex items-center gap-gutter-xs font-label text-label-md text-on-surface-muted cursor-pointer">
              <input
                type="checkbox"
                checked={forceOverride}
                onChange={(e) => setForceOverride(e.target.checked)}
                className="rounded border-border-strong"
              />
              <span>Force override active Hold / Jobs</span>
            </label>
          </div>

          {!confirmOpen ? (
            <button
              type="button"
              onClick={() => setConfirmOpen(true)}
              className="w-full sm:w-auto inline-flex items-center justify-center gap-gutter-xs px-gutter-lg py-gutter-md rounded bg-halt text-on-halt font-label text-label-lg hover:opacity-90"
            >
              <span className="material-symbols-outlined text-title-md">power_settings_new</span>
              <span>Safe Shutdown Now</span>
            </button>
          ) : (
            <div className="flex items-center gap-gutter-sm">
              <button
                type="button"
                onClick={() => setConfirmOpen(false)}
                className="px-gutter-md py-gutter-sm rounded bg-surface-hover border border-border-subtle font-label text-label-md"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleSafeShutdownNow()}
                className="px-gutter-lg py-gutter-sm rounded bg-halt text-on-halt font-label text-label-lg"
              >
                {busy ? 'Sending poweroff...' : 'Confirm Poweroff'}
              </button>
            </div>
          )}
        </div>
      </section>
    </div>
  );
};

import React, { useEffect, useState } from 'react';
import { HubApiClient } from '../api';
import type { DeviceItem, DeviceRole, PairingTokenResponse } from '../types';
import { AgentSetupWizard } from './AgentSetupWizard';
import { QrCodeSvg } from './QrCodeSvg';

interface DevicesViewProps {
  api: HubApiClient;
  hubUrl: string;
  bearerToken: string;
  devices: DeviceItem[];
  onRefresh: () => Promise<void>;
  onJumpToWifi: (deviceId: string) => void;
  onOpenRemoteDesktop: (deviceId: string) => void;
  onUpdateMainConnection: (hubUrl: string, bearerToken: string, deviceName: string) => void;
  onDisconnectMain: () => void;
}

export const DevicesView: React.FC<DevicesViewProps> = ({
  api,
  hubUrl,
  bearerToken,
  devices,
  onRefresh,
  onJumpToWifi,
  onOpenRemoteDesktop,
  onUpdateMainConnection,
  onDisconnectMain,
}) => {
  const [addPanelOpen, setAddPanelOpen] = useState(true);
  const [pairRole, setPairRole] = useState<DeviceRole>('LAPTOP_AGENT');
  const [deviceLabel, setDeviceLabel] = useState('Laptop-Debian-Worker');
  const [issuedPair, setIssuedPair] = useState<PairingTokenResponse | null>(null);
  const [secondsLeft, setSecondsLeft] = useState<number>(0);
  const [busy, setBusy] = useState(false);
  const [copiedKey, setCopiedKey] = useState('');
  const [errorMsg, setErrorMsg] = useState('');

  // Panel permanen koneksi Main Device
  const [mainHubInput, setMainHubInput] = useState(hubUrl);
  const [mainDeviceLabel, setMainDeviceLabel] = useState('Main-Controller');
  const [mainAuthTab, setMainAuthTab] = useState<'pair_token' | 'direct_bearer'>(
    bearerToken ? 'direct_bearer' : 'pair_token'
  );
  const [mainPairInput, setMainPairInput] = useState('');
  const [mainBearerInput, setMainBearerInput] = useState(bearerToken);
  const [mainBusy, setMainBusy] = useState(false);
  const [mainErr, setMainErr] = useState('');
  const [mainSuccess, setMainSuccess] = useState('');

  useEffect(() => {
    setMainHubInput(hubUrl);
    setMainBearerInput(bearerToken);
  }, [hubUrl, bearerToken]);

  useEffect(() => {
    if (!issuedPair) return;
    const updateTimer = () => {
      const diffSec = Math.max(
        0,
        Math.floor((new Date(issuedPair.expires_at).getTime() - Date.now()) / 1000)
      );
      setSecondsLeft(diffSec);
    };
    updateTimer();
    const timer = window.setInterval(updateTimer, 1000);
    return () => window.clearInterval(timer);
  }, [issuedPair]);

  const handleGenerateToken = async (roleOverride?: DeviceRole) => {
    const targetRole = roleOverride || pairRole;
    setBusy(true);
    setErrorMsg('');
    try {
      const label =
        targetRole === 'MAIN_DEVICE' ? 'Android-Or-Win11-Controller' : deviceLabel.trim() || 'Laptop-Agent';
      const tokenData = await api.issuePairingToken(targetRole, label);
      setIssuedPair(tokenData);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Gagal membuat pairing token.');
    } finally {
      setBusy(false);
    }
  };

  const handleRevoke = async (dev: DeviceItem) => {
    if (dev.role === 'HUB_AGENT') return;
    try {
      await api.revokeDevice(dev.device_id);
      await onRefresh();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Gagal mencabut akses perangkat.');
    }
  };

  const copyText = async (key: string, val: string) => {
    try {
      await navigator.clipboard.writeText(val);
      setCopiedKey(key);
      setTimeout(() => setCopiedKey(''), 1600);
    } catch {
      // ignore
    }
  };

  const handleConnectMainPanel = async (ev: React.FormEvent) => {
    ev.preventDefault();
    setMainErr('');
    setMainSuccess('');
    setMainBusy(true);
    const cleanUrl = mainHubInput.trim().replace(/\/+$/, '');
    try {
      if (mainAuthTab === 'direct_bearer') {
        const tok = mainBearerInput.trim();
        if (!tok) throw new Error('Masukkan Bearer Token terlebih dahulu.');
        const client = new HubApiClient(cleanUrl, tok);
        await client.listDevices();
        onUpdateMainConnection(cleanUrl, tok, mainDeviceLabel.trim() || 'Main-Controller');
        setMainSuccess('Koneksi Main Device aktif dan tersimpan.');
        return;
      }

      const rawPair = mainPairInput.trim();
      if (!rawPair) {
        throw new Error('Masukkan Pairing Token atau payload QR terlebih dahulu');
      }
      let finalTok = rawPair;
      let targetUrl = cleanUrl;
      if (finalTok.startsWith('{')) {
        const parsed = JSON.parse(finalTok) as { hub_url?: string; pairing_token?: string };
        if (parsed.hub_url) targetUrl = parsed.hub_url.replace(/\/+$/, '');
        if (parsed.pairing_token) finalTok = parsed.pairing_token;
      }
      if (!finalTok) {
        throw new Error('Masukkan Pairing Token atau payload QR terlebih dahulu');
      }

      const unauth = new HubApiClient(targetUrl, '');
      const paired = await unauth.claimPairingToken({
        pairing_token: finalTok,
        name: mainDeviceLabel.trim() || 'Main-Controller',
        is_laptop: false,
      });
      onUpdateMainConnection(targetUrl, paired.access_token, paired.name);
      setMainPairInput('');
      setMainSuccess(`Pairing berhasil sebagai ${paired.name}.`);
    } catch (err) {
      setMainErr(err instanceof Error ? err.message : 'Gagal menghubungkan ke Hub.');
    } finally {
      setMainBusy(false);
    }
  };

  const onlineCount = devices.filter((d) => d.status === 'ONLINE' || d.status === 'BUSY').length;
  const mins = String(Math.floor(secondsLeft / 60)).padStart(2, '0');
  const secs = String(secondsLeft % 60).padStart(2, '0');

  return (
    <div className="flex flex-col gap-gutter-lg">
      {/* Top Bar */}
      <header className="flex flex-wrap items-center justify-between gap-gutter-md pb-gutter-lg border-b border-border-subtle">
        <div className="flex flex-col gap-gutter-xs">
          <h1 className="font-headline text-headline-lg text-on-surface">Fleet Devices</h1>
          <span className="font-mono text-mono-sm text-on-surface-muted tabular-nums">
            {devices.length} paired nodes · {onlineCount} online · Tailscale Mesh
          </span>
        </div>

        <button
          type="button"
          onClick={() => {
            setAddPanelOpen(true);
            if (!issuedPair) void handleGenerateToken();
          }}
          className="inline-flex items-center justify-center gap-gutter-sm px-gutter-lg py-gutter-sm rounded bg-primary text-on-primary font-label text-label-lg hover:opacity-90"
        >
          <span className="material-symbols-outlined text-title-md">add</span>
          <span>Add Device</span>
        </button>
      </header>

      {errorMsg && (
        <div className="p-gutter-sm rounded bg-halt-container border border-halt text-on-halt-container font-body text-body-sm">
          {errorMsg}
        </div>
      )}

      {/* Grid of Connected Device Cards */}
      <section
        aria-label="Connected Devices"
        className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-gutter-md"
      >
        {devices.map((dev) => {
          const cpuPct = Math.round(dev.telemetry?.cpu?.usage_pct ?? 0);
          const ramPct = Math.round(dev.telemetry?.memory?.ram_pct ?? 0);
          const isOnline = dev.status === 'ONLINE' || dev.status === 'BUSY';
          const isBusy = dev.status === 'BUSY' || dev.worker_state === 'BUSY';
          const roleBadge =
            dev.role === 'HUB_AGENT'
              ? 'HUB + AGENT'
              : dev.role === 'LAPTOP_AGENT'
              ? 'LAPTOP AGENT'
              : 'MAIN DEVICE';

          return (
            <article
              key={dev.device_id}
              className="bg-surface-elevated border border-border-subtle rounded-md p-gutter-md flex flex-col justify-between gap-gutter-md"
            >
              <div className="flex flex-col gap-gutter-sm">
                <div className="flex items-center justify-between gap-gutter-xs">
                  <div className="flex items-center gap-1">
                    <span
                      className={`px-gutter-sm py-0.5 rounded-sm font-mono text-mono-sm ${
                        dev.role === 'HUB_AGENT'
                          ? 'bg-primary-container text-on-primary-container'
                          : 'bg-surface-hover border border-border-subtle text-on-surface-subtle'
                      }`}
                    >
                      {roleBadge}
                    </span>
                    <span className="px-1.5 py-0.5 rounded-sm bg-surface-subtle border border-border-subtle font-mono text-mono-sm text-on-surface-muted uppercase">
                      {dev.os_type || 'linux'}
                    </span>
                  </div>
                  <span
                    className={`inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-full font-mono text-mono-sm ${
                      !isOnline
                        ? 'bg-halt-container text-on-halt-container'
                        : isBusy
                        ? 'bg-warning-container text-on-warning-container'
                        : 'bg-healthy-container text-on-healthy-container'
                    }`}
                  >
                    {dev.worker_state || dev.status}
                  </span>
                </div>

                <div className="flex items-start justify-between gap-gutter-xs">
                  <div className="min-w-0">
                    <h2 className="font-title text-title-md text-on-surface truncate">
                      {dev.name}
                    </h2>
                    <p className="font-mono text-mono-sm text-on-surface-muted tabular-nums">
                      {dev.tailscale_ip || 'Tailscale pending'}
                    </p>
                  </div>
                  {dev.is_laptop && dev.battery_pct !== null && (
                    <span
                      className={`font-mono text-mono-sm tabular-nums ${
                        dev.battery_pct < 25
                          ? 'text-on-halt-container'
                          : 'text-on-healthy-container'
                      }`}
                    >
                      {dev.battery_pct}% BAT
                    </span>
                  )}
                </div>
              </div>

              {dev.role !== 'MAIN_DEVICE' ? (
                <div className="flex flex-col gap-gutter-xs pt-gutter-sm border-t border-border-subtle">
                  <div className="flex items-center justify-between font-mono text-mono-sm tabular-nums">
                    <span className="text-on-surface-muted">CPU</span>
                    <span className="text-on-surface">{cpuPct}%</span>
                  </div>
                  <div className="w-full h-1.5 rounded-full bg-surface-terminal overflow-hidden">
                    <div
                      className={`h-full rounded-full ${cpuPct > 80 ? 'bg-warning' : 'bg-primary'}`}
                      style={{ width: `${Math.min(100, Math.max(4, cpuPct))}%` }}
                    />
                  </div>
                  <div className="flex items-center justify-between font-mono text-mono-sm tabular-nums">
                    <span className="text-on-surface-muted">RAM</span>
                    <span className="text-on-surface">{ramPct}%</span>
                  </div>
                  <div className="w-full h-1.5 rounded-full bg-surface-terminal overflow-hidden">
                    <div
                      className="h-full bg-healthy rounded-full"
                      style={{ width: `${Math.min(100, Math.max(4, ramPct))}%` }}
                    />
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-gutter-xs pt-gutter-xs">
                    <div className="flex flex-wrap items-center gap-1">
                      <button
                        type="button"
                        onClick={() => onOpenRemoteDesktop(dev.device_id)}
                        className="inline-flex items-center gap-1 px-gutter-sm py-1 rounded bg-primary-container border border-primary/40 font-label text-label-sm text-on-primary-container hover:opacity-90"
                      >
                        <span className="material-symbols-outlined text-body-sm">
                          desktop_windows
                        </span>
                        <span>Remote Desktop</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => onJumpToWifi(dev.device_id)}
                        className="inline-flex items-center gap-1 px-gutter-sm py-1 rounded bg-surface-hover border border-border-subtle font-label text-label-sm text-on-surface hover:border-primary"
                      >
                        <span className="material-symbols-outlined text-body-sm text-primary">
                          wifi
                        </span>
                        <span>Wi-Fi</span>
                      </button>
                    </div>

                    {dev.role !== 'HUB_AGENT' && (
                      <button
                        type="button"
                        onClick={() => void handleRevoke(dev)}
                        className="px-gutter-sm py-1 rounded bg-halt-container text-on-halt-container font-label text-label-sm"
                      >
                        Revoke
                      </button>
                    )}
                  </div>
                </div>
              ) : (
                <div className="flex items-center justify-between pt-gutter-sm border-t border-border-subtle">
                  <span className="font-mono text-mono-sm text-on-surface-muted">
                    Controller Client
                  </span>
                  <button
                    type="button"
                    onClick={() => void handleRevoke(dev)}
                    className="px-gutter-sm py-0.5 rounded bg-halt-container text-on-halt-container font-label text-label-sm"
                  >
                    Revoke
                  </button>
                </div>
              )}
            </article>
          );
        })}
      </section>

      {/* Add Device Setup Panel (15-Minute Pairing Token + Command + QR Code) */}
      {addPanelOpen && (
        <section
          aria-labelledby="add-device-title"
          className="bg-surface-elevated border border-border-strong rounded-lg p-gutter-xl flex flex-col gap-gutter-lg"
        >
          <header className="flex flex-wrap items-center justify-between gap-gutter-md border-b border-border-subtle pb-gutter-md">
            <div className="flex flex-col gap-gutter-xs">
              <h2 id="add-device-title" className="font-headline text-headline-md text-on-surface">
                Add Device to AG Fleet
              </h2>
              <p className="font-body text-body-sm text-on-surface-muted">
                Generate a 15-minute single-use Tailscale pairing token for a repurposed laptop agent or Android/Windows controller.
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-gutter-sm">
              <div
                role="group"
                aria-label="Device Role"
                className="inline-flex rounded bg-surface border border-border-subtle p-0.5"
              >
                <button
                  type="button"
                  aria-pressed={pairRole === 'LAPTOP_AGENT'}
                  onClick={() => {
                    setPairRole('LAPTOP_AGENT');
                    void handleGenerateToken('LAPTOP_AGENT');
                  }}
                  className={`px-gutter-md py-gutter-xs rounded-sm font-label text-label-md ${
                    pairRole === 'LAPTOP_AGENT'
                      ? 'bg-primary-container text-on-primary-container'
                      : 'text-on-surface-muted hover:text-on-surface'
                  }`}
                >
                  Agent Device
                </button>
                <button
                  type="button"
                  aria-pressed={pairRole === 'MAIN_DEVICE'}
                  onClick={() => {
                    setPairRole('MAIN_DEVICE');
                    void handleGenerateToken('MAIN_DEVICE');
                  }}
                  className={`px-gutter-md py-gutter-xs rounded-sm font-label text-label-md ${
                    pairRole === 'MAIN_DEVICE'
                      ? 'bg-primary-container text-on-primary-container'
                      : 'text-on-surface-muted hover:text-on-surface'
                  }`}
                >
                  Main Device
                </button>
              </div>

              <button
                type="button"
                disabled={busy}
                onClick={() => void handleGenerateToken()}
                className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded bg-primary text-on-primary font-label text-label-md hover:opacity-90 disabled:opacity-50"
              >
                <span className="material-symbols-outlined text-label-lg">key</span>
                <span>{busy ? 'Generating...' : 'New 15m Token'}</span>
              </button>
            </div>
          </header>

          <div className="grid grid-cols-1 lg:grid-cols-12 gap-gutter-xl items-center">
            <div className="lg:col-span-8 flex flex-col gap-gutter-md">
              <label className="flex flex-col gap-gutter-xs">
                <span className="font-label text-label-md text-on-surface">New Device Label</span>
                <input
                  type="text"
                  value={deviceLabel}
                  onChange={(e) => setDeviceLabel(e.target.value)}
                  className="px-gutter-md py-gutter-xs rounded bg-surface-terminal border border-border-subtle font-mono text-mono-sm text-on-surface"
                />
              </label>

              {/* 15-minute Pairing Token */}
              <div className="flex flex-col gap-gutter-xs">
                <div className="flex items-center justify-between gap-gutter-sm">
                  <span className="font-label text-label-md text-on-surface">
                    15-Minute Pairing Token
                  </span>
                  <span className="font-mono text-mono-sm text-on-warning-container tabular-nums">
                    {issuedPair ? `Expires in ${mins}:${secs}` : 'Click "New 15m Token" to issue'}
                  </span>
                </div>
                <div className="flex items-center justify-between gap-gutter-sm bg-surface-terminal border border-border-subtle rounded p-gutter-md">
                  <code className="font-mono text-headline-md text-on-healthy-container tabular-nums">
                    {issuedPair?.pairing_token || 'HC-AG-XXXX-XXXXXX'}
                  </code>
                  <button
                    type="button"
                    disabled={!issuedPair}
                    onClick={() =>
                      issuedPair && void copyText('token', issuedPair.pairing_token)
                    }
                    className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded bg-surface-elevated border border-border-subtle text-on-surface font-label text-label-md hover:bg-surface-hover disabled:opacity-40"
                  >
                    <span className="material-symbols-outlined text-label-lg">content_copy</span>
                    <span>{copiedKey === 'token' ? 'Copied!' : 'Copy Token'}</span>
                  </button>
                </div>
              </div>

              {/* Automated One-Line Setup Command */}
              <div className="flex flex-col gap-gutter-xs">
                <span className="font-label text-label-md text-on-surface">
                  Automated Setup / Bootstrap Command
                </span>
                <div className="flex items-center justify-between gap-gutter-sm bg-surface-terminal border border-border-subtle rounded p-gutter-md">
                  <code className="font-mono text-mono-sm text-on-surface-terminal overflow-x-auto">
                    {issuedPair?.setup_commands.linux_provisioning ||
                      'sudo ./server-provisioning/setup_server.sh --profile laptop-agent --pair-token <TOKEN>'}
                  </code>
                  <button
                    type="button"
                    disabled={!issuedPair}
                    onClick={() =>
                      issuedPair &&
                      void copyText('cmd', issuedPair.setup_commands.linux_provisioning)
                    }
                    className="shrink-0 inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded bg-surface-elevated border border-border-subtle text-on-surface font-label text-label-md hover:bg-surface-hover disabled:opacity-40"
                  >
                    <span className="material-symbols-outlined text-label-lg">content_copy</span>
                    <span>{copiedKey === 'cmd' ? 'Copied!' : 'Copy'}</span>
                  </button>
                </div>
              </div>
            </div>

            {/* Scannable QR Code for Android APK / Main Device */}
            <div className="lg:col-span-4 flex flex-col items-center justify-center gap-gutter-sm p-gutter-md rounded bg-surface-subtle border border-border-subtle">
              <div className="p-gutter-sm rounded bg-white border border-border-subtle">
                <QrCodeSvg
                  value={
                    issuedPair?.qr_payload_string ||
                    JSON.stringify({ platform: 'asus-k31am-agent-platform', status: 'generate_token' })
                  }
                  size={128}
                />
              </div>
              <span className="font-label text-label-md text-on-surface">
                Android APK &amp; Main Device QR
              </span>
              <span className="font-mono text-mono-sm text-on-surface-muted text-center">
                Scan in Head Control Onboarding
              </span>
            </div>
          </div>
        </section>
      )}

      {/* Panel Permanen A: Setup / Ubah Koneksi Main Device */}
      <section
        aria-labelledby="main-device-conn-title"
        className="bg-surface-elevated border border-border-subtle rounded-lg p-gutter-xl flex flex-col gap-gutter-md"
      >
        <div className="flex flex-wrap items-center justify-between gap-gutter-sm border-b border-border-subtle pb-gutter-sm">
          <div>
            <h2 id="main-device-conn-title" className="font-headline text-headline-md text-on-surface">
              Setup / Ubah Koneksi Main Device
            </h2>
            <p className="font-body text-body-sm text-on-surface-muted">
              Kelola Hub URL, Pairing Token 15 menit, atau Bearer Token perangkat pengendali ini kapan saja.
            </p>
          </div>
          {bearerToken && (
            <button
              type="button"
              onClick={onDisconnectMain}
              className="px-gutter-sm py-1 rounded bg-surface-hover border border-border-subtle font-label text-label-sm text-on-surface-muted hover:text-on-halt-container"
            >
              Keluar ke Mode Preview
            </button>
          )}
        </div>

        <form onSubmit={(e) => void handleConnectMainPanel(e)} className="flex flex-col gap-gutter-md">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-gutter-md">
            <label className="flex flex-col gap-gutter-xs">
              <span className="font-label text-label-md text-on-surface">Hub URL</span>
              <input
                type="url"
                required
                value={mainHubInput}
                onChange={(e) => setMainHubInput(e.target.value)}
                className="px-gutter-md py-gutter-xs rounded bg-surface-terminal border border-border-subtle font-mono text-mono-sm text-on-surface"
              />
            </label>
            <label className="flex flex-col gap-gutter-xs">
              <span className="font-label text-label-md text-on-surface">Device Label</span>
              <input
                type="text"
                required
                value={mainDeviceLabel}
                onChange={(e) => setMainDeviceLabel(e.target.value)}
                className="px-gutter-md py-gutter-xs rounded bg-surface-terminal border border-border-subtle font-body text-body-sm text-on-surface"
              />
            </label>
          </div>

          <div className="inline-flex self-start rounded bg-surface border border-border-subtle p-0.5">
            <button
              type="button"
              onClick={() => {
                setMainAuthTab('pair_token');
                setMainErr('');
              }}
              className={`px-gutter-md py-gutter-xs rounded-sm font-label text-label-md ${
                mainAuthTab === 'pair_token'
                  ? 'bg-primary-container text-on-primary-container'
                  : 'text-on-surface-muted hover:text-on-surface'
              }`}
            >
              15-Min Pairing Token / Scan QR
            </button>
            <button
              type="button"
              onClick={() => {
                setMainAuthTab('direct_bearer');
                setMainErr('');
              }}
              className={`px-gutter-md py-gutter-xs rounded-sm font-label text-label-md ${
                mainAuthTab === 'direct_bearer'
                  ? 'bg-primary-container text-on-primary-container'
                  : 'text-on-surface-muted hover:text-on-surface'
              }`}
            >
              Existing Bearer Token
            </button>
          </div>

          {mainAuthTab === 'pair_token' ? (
            <input
              type="text"
              value={mainPairInput}
              onChange={(e) => setMainPairInput(e.target.value)}
              placeholder="HC-AG-XXXX-XXXXXX atau payload JSON QR"
              className="px-gutter-md py-gutter-sm rounded bg-surface-terminal border border-border-subtle font-mono text-mono-sm text-on-surface"
            />
          ) : (
            <input
              type="password"
              value={mainBearerInput}
              onChange={(e) => setMainBearerInput(e.target.value)}
              placeholder="ag_dev_... atau AG_HUB_BOOTSTRAP_TOKEN"
              className="px-gutter-md py-gutter-sm rounded bg-surface-terminal border border-border-subtle font-mono text-mono-sm text-on-surface"
            />
          )}

          {mainErr && (
            <div className="p-gutter-sm rounded bg-halt-container border border-halt text-on-halt-container font-body text-body-sm">
              {mainErr}
            </div>
          )}
          {mainSuccess && (
            <div className="p-gutter-sm rounded bg-healthy-container text-on-healthy-container font-body text-body-sm">
              {mainSuccess}
            </div>
          )}

          <div>
            <button
              type="submit"
              disabled={mainBusy}
              className="inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-sm rounded bg-primary text-on-primary font-label text-label-md hover:opacity-90 disabled:opacity-50"
            >
              <span className="material-symbols-outlined text-title-md">link</span>
              <span>{mainBusy ? 'Menghubungkan...' : 'Simpan & Hubungkan Main Device'}</span>
            </button>
          </div>
        </form>
      </section>

      {/* Panel Permanen B: Interactive Agent Device Setup Wizard */}
      <section
        aria-labelledby="agent-wizard-title"
        className="bg-surface-elevated border border-border-subtle rounded-lg p-gutter-xl flex flex-col gap-gutter-md"
      >
        <div className="border-b border-border-subtle pb-gutter-sm">
          <h2 id="agent-wizard-title" className="font-headline text-headline-md text-on-surface">
            Interactive Agent Device Setup Wizard
          </h2>
          <p className="font-body text-body-sm text-on-surface-muted">
            Susun perintah provisioning otomatis untuk Linux (Debian/Ubuntu) maupun Windows 10/11 / Windows Server.
          </p>
        </div>

        <AgentSetupWizard
          defaultHubUrl={hubUrl}
          api={api}
          hasAuth={Boolean(bearerToken)}
          onTokenGenerated={(p) => setIssuedPair(p)}
        />
      </section>
    </div>
  );
};

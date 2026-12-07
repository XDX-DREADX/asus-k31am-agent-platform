import React, { useState } from 'react';
import { HubApiClient, isTauriEnvironment } from '../api';

interface OnboardingModalProps {
  initialHubUrl: string;
  onConnected: (hubUrl: string, bearerToken: string, deviceName: string) => void;
  onClose?: () => void;
  canClose: boolean;
}

export const OnboardingModal: React.FC<OnboardingModalProps> = ({
  initialHubUrl,
  onConnected,
  onClose,
  canClose,
}) => {
  const [selectedMode, setSelectedMode] = useState<'main' | 'agent'>('main');
  const [authMethod, setAuthMethod] = useState<'pair_token' | 'direct_bearer'>('pair_token');
  const [hubUrl, setHubUrl] = useState(initialHubUrl);
  const [deviceName, setDeviceName] = useState(
    isTauriEnvironment() ? 'Main-Controller-Device' : 'Web-Operator-Console'
  );
  const [tokenOrQrInput, setTokenOrQrInput] = useState('');
  const [directBearer, setDirectBearer] = useState('');
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');
  const [copiedCmd, setCopiedCmd] = useState('');

  const handleQrImageScan = async (ev: React.ChangeEvent<HTMLInputElement>) => {
    const file = ev.target.files?.[0];
    if (!file) return;
    setErrorMsg('');
    try {
      const DetectorClass = (window as unknown as { BarcodeDetector?: new (opts: { formats: string[] }) => { detect: (img: ImageBitmap) => Promise<Array<{ rawValue: string }>> } }).BarcodeDetector;
      if (!DetectorClass) {
        setErrorMsg('Browser/WebView ini belum mendukung BarcodeDetector; tempel Pairing Token secara manual.');
        return;
      }
      const bitmap = await createImageBitmap(file);
      const detector = new DetectorClass({ formats: ['qr_code'] });
      const codes = await detector.detect(bitmap);
      if (codes.length > 0 && codes[0].rawValue) {
        applyScannedQrString(codes[0].rawValue);
      } else {
        setErrorMsg('QR Code tidak terbaca dari gambar. Pastikan QR terlihat jelas atau tempel token langsung.');
      }
    } catch {
      setErrorMsg('Gagal memindai QR gambar; silakan tempel kode Pairing Token 15 menit.');
    }
  };

  const applyScannedQrString = (raw: string) => {
    const trimmed = raw.trim();
    if (trimmed.startsWith('{')) {
      try {
        const parsed = JSON.parse(trimmed) as { hub_url?: string; pairing_token?: string };
        if (parsed.hub_url) setHubUrl(parsed.hub_url);
        if (parsed.pairing_token) setTokenOrQrInput(parsed.pairing_token);
        return;
      } catch {
        // fallback as raw token
      }
    }
    setTokenOrQrInput(trimmed);
  };

  const handleConnectMainDevice = async (ev: React.FormEvent) => {
    ev.preventDefault();
    setErrorMsg('');
    setBusy(true);
    const cleanUrl = hubUrl.trim().replace(/\/+$/, '');

    try {
      if (authMethod === 'direct_bearer') {
        const tok = directBearer.trim();
        if (!tok) throw new Error('Masukkan Bearer Token terlebih dahulu.');
        const client = new HubApiClient(cleanUrl, tok);
        await client.listDevices();
        onConnected(cleanUrl, tok, deviceName.trim() || 'Admin-Console');
        return;
      }

      let finalPairToken = tokenOrQrInput.trim();
      let targetUrl = cleanUrl;
      if (finalPairToken.startsWith('{')) {
        const parsed = JSON.parse(finalPairToken) as { hub_url?: string; pairing_token?: string };
        if (parsed.hub_url) targetUrl = parsed.hub_url.replace(/\/+$/, '');
        if (parsed.pairing_token) finalPairToken = parsed.pairing_token;
      }
      if (!finalPairToken) {
        throw new Error('Masukkan Pairing Token 15 menit (contoh: HC-AG-XXXX-...) atau payload QR.');
      }

      const unauthClient = new HubApiClient(targetUrl, '');
      const paired = await unauthClient.claimPairingToken({
        pairing_token: finalPairToken,
        name: deviceName.trim() || 'Main-Controller',
        is_laptop: false,
      });
      onConnected(targetUrl, paired.access_token, paired.name);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Gagal menghubungi Hub.');
    } finally {
      setBusy(false);
    }
  };

  const copyCommand = async (key: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedCmd(key);
      setTimeout(() => setCopiedCmd(''), 1800);
    } catch {
      // ignore clipboard restriction
    }
  };

  const cleanHubForGuide = hubUrl.trim().replace(/\/+$/, '') || 'http://100.64.0.1:8765';
  const laptopSetupCmd = `sudo ./server-provisioning/setup_server.sh --profile laptop-agent --hub-url ${cleanHubForGuide} --pair-token <PAIRING_TOKEN>`;
  const hubSetupCmd = `sudo ./server-provisioning/setup_server.sh --profile hub-k31am`;

  return (
    <div className="fixed inset-0 z-50 bg-surface/95 flex items-center justify-center p-gutter-lg overflow-y-auto">
      <section
        role="dialog"
        aria-labelledby="onboarding-title"
        className="w-full max-w-2xl bg-surface-elevated border border-border-strong rounded-lg p-gutter-xl flex flex-col gap-gutter-lg"
      >
        <header className="flex flex-wrap items-start justify-between gap-gutter-md border-b border-border-subtle pb-gutter-md">
          <div className="flex items-center gap-gutter-sm">
            <div className="w-9 h-9 rounded bg-primary-container border border-border-strong flex items-center justify-center text-on-primary-container">
              <span className="material-symbols-outlined text-headline-md" aria-hidden="true">
                terminal
              </span>
            </div>
            <div>
              <h1 id="onboarding-title" className="font-headline text-headline-lg text-on-surface">
                Head Control · Mode Setup
              </h1>
              <p className="font-body text-body-sm text-on-surface-muted">
                ASUS K31AM-J Home Hub &amp; Multi-Device Antigravity Fleet
              </p>
            </div>
          </div>

          {canClose && onClose && (
            <button
              type="button"
              onClick={onClose}
              className="inline-flex items-center justify-center w-8 h-8 rounded bg-surface-hover border border-border-subtle text-on-surface-muted hover:text-on-surface"
              aria-label="Close setup"
            >
              <span className="material-symbols-outlined text-title-md">close</span>
            </button>
          )}
        </header>

        {/* Role Selector: Main Device vs Agent Device */}
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-gutter-sm">
          <button
            type="button"
            onClick={() => setSelectedMode('main')}
            className={`p-gutter-md rounded-md border text-left flex flex-col gap-gutter-xs transition-colors duration-state-change ${
              selectedMode === 'main'
                ? 'bg-primary-container border-primary text-on-surface'
                : 'bg-surface-subtle border-border-subtle text-on-surface-muted hover:bg-surface-hover'
            }`}
          >
            <div className="flex items-center justify-between">
              <span className="font-title text-title-md text-on-surface">Main Device (Controller)</span>
              <span className="material-symbols-outlined text-title-md text-primary">phonelink_setup</span>
            </div>
            <span className="font-body text-body-sm text-on-surface-muted">
              Windows 11 Desktop, Android APK, atau Browser Pengendali (bukan eksekutor Agent).
            </span>
          </button>

          <button
            type="button"
            onClick={() => setSelectedMode('agent')}
            className={`p-gutter-md rounded-md border text-left flex flex-col gap-gutter-xs transition-colors duration-state-change ${
              selectedMode === 'agent'
                ? 'bg-primary-container border-primary text-on-surface'
                : 'bg-surface-subtle border-border-subtle text-on-surface-muted hover:bg-surface-hover'
            }`}
          >
            <div className="flex items-center justify-between">
              <span className="font-title text-title-md text-on-surface">Agent Device (Install Guide)</span>
              <span className="material-symbols-outlined text-title-md text-primary">dns</span>
            </div>
            <span className="font-body text-body-sm text-on-surface-muted">
              Panduan provisioning Debian 12 XFCE untuk Laptop bekas atau ASUS K31AM-J Hub.
            </span>
          </button>
        </div>

        {selectedMode === 'main' ? (
          <form onSubmit={handleConnectMainDevice} className="flex flex-col gap-gutter-md">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-gutter-md">
              <label className="flex flex-col gap-gutter-xs">
                <span className="font-label text-label-md text-on-surface">Hub URL (Tailscale / LAN)</span>
                <input
                  type="url"
                  required
                  value={hubUrl}
                  onChange={(e) => setHubUrl(e.target.value)}
                  placeholder="http://100.84.19.12:8765"
                  className="px-gutter-md py-gutter-sm rounded bg-surface-terminal border border-border-subtle font-mono text-mono-sm text-on-surface focus:outline-none focus:ring-2 focus:ring-primary"
                />
              </label>

              <label className="flex flex-col gap-gutter-xs">
                <span className="font-label text-label-md text-on-surface">Controller Device Label</span>
                <input
                  type="text"
                  required
                  value={deviceName}
                  onChange={(e) => setDeviceName(e.target.value)}
                  placeholder="Win11-Desktop / Pixel-9-APK"
                  className="px-gutter-md py-gutter-sm rounded bg-surface-terminal border border-border-subtle font-body text-body-md text-on-surface focus:outline-none focus:ring-2 focus:ring-primary"
                />
              </label>
            </div>

            <div className="inline-flex self-start rounded bg-surface border border-border-subtle p-0.5">
              <button
                type="button"
                onClick={() => setAuthMethod('pair_token')}
                className={`px-gutter-md py-gutter-xs rounded-sm font-label text-label-md ${
                  authMethod === 'pair_token'
                    ? 'bg-primary-container text-on-primary-container'
                    : 'text-on-surface-muted hover:text-on-surface'
                }`}
              >
                15-Min Pairing Token / Scan QR
              </button>
              <button
                type="button"
                onClick={() => setAuthMethod('direct_bearer')}
                className={`px-gutter-md py-gutter-xs rounded-sm font-label text-label-md ${
                  authMethod === 'direct_bearer'
                    ? 'bg-primary-container text-on-primary-container'
                    : 'text-on-surface-muted hover:text-on-surface'
                }`}
              >
                Existing Bearer Token
              </button>
            </div>

            {authMethod === 'pair_token' ? (
              <div className="flex flex-col gap-gutter-sm">
                <label className="flex flex-col gap-gutter-xs">
                  <span className="font-label text-label-md text-on-surface">
                    Pairing Token atau Payload QR
                  </span>
                  <input
                    type="text"
                    value={tokenOrQrInput}
                    onChange={(e) => applyScannedQrString(e.target.value)}
                    placeholder="HC-AG-9F4K-28M1 atau tempel JSON QR"
                    className="px-gutter-md py-gutter-sm rounded bg-surface-terminal border border-border-subtle font-mono text-mono-md text-on-surface focus:outline-none focus:ring-2 focus:ring-primary"
                  />
                </label>

                <div className="flex flex-wrap items-center justify-between gap-gutter-sm p-gutter-sm rounded bg-surface-subtle border border-border-subtle">
                  <span className="font-body text-body-sm text-on-surface-muted">
                    Di HP Android: ambil foto QR dari menu <strong>Devices &rarr; Add Device</strong>
                  </span>
                  <label className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded bg-surface-elevated border border-border-subtle font-label text-label-md text-on-surface cursor-pointer hover:bg-surface-hover">
                    <span className="material-symbols-outlined text-title-md text-primary">qr_code_scanner</span>
                    <span>Scan QR Camera</span>
                    <input
                      type="file"
                      accept="image/*"
                      capture="environment"
                      onChange={handleQrImageScan}
                      className="hidden"
                    />
                  </label>
                </div>
              </div>
            ) : (
              <label className="flex flex-col gap-gutter-xs">
                <span className="font-label text-label-md text-on-surface">
                  Device / Bootstrap Bearer Token
                </span>
                <input
                  type="password"
                  value={directBearer}
                  onChange={(e) => setDirectBearer(e.target.value)}
                  placeholder="ag_hub_... atau AG_HUB_BOOTSTRAP_TOKEN"
                  className="px-gutter-md py-gutter-sm rounded bg-surface-terminal border border-border-subtle font-mono text-mono-sm text-on-surface focus:outline-none focus:ring-2 focus:ring-primary"
                />
              </label>
            )}

            {errorMsg && (
              <div className="p-gutter-sm rounded bg-halt-container border border-halt text-on-halt-container font-body text-body-sm">
                {errorMsg}
              </div>
            )}

            <button
              type="submit"
              disabled={busy}
              className="w-full inline-flex items-center justify-center gap-gutter-sm px-gutter-lg py-gutter-md rounded bg-primary text-on-primary font-label text-label-lg hover:opacity-90 disabled:opacity-50"
            >
              <span className="material-symbols-outlined text-title-md">link</span>
              <span>{busy ? 'Connecting to Hub...' : 'Pair & Open Head Control'}</span>
            </button>
          </form>
        ) : (
          <div className="flex flex-col gap-gutter-md">
            <div className="p-gutter-md rounded bg-surface-subtle border border-border-subtle flex flex-col gap-gutter-xs">
              <span className="font-title text-title-md text-on-surface">
                1. Laptop Bekas Worker Node (Debian 12 XFCE — Tanpa Personal Vault)
              </span>
              <p className="font-body text-body-sm text-on-surface-muted">
                Mengatur LightDM auto-login X11 (`DISPLAY=:0`), `HandleLidSwitch=ignore`, batas baterai TLP 60%–80%, dan pairing ke Hub:
              </p>
              <div className="flex items-center justify-between gap-gutter-sm bg-surface-terminal border border-border-subtle rounded p-gutter-sm">
                <code className="font-mono text-mono-sm text-on-surface-terminal overflow-x-auto">
                  {laptopSetupCmd}
                </code>
                <button
                  type="button"
                  onClick={() => copyCommand('laptop', laptopSetupCmd)}
                  className="shrink-0 px-gutter-sm py-gutter-xs rounded bg-surface-elevated border border-border-subtle font-label text-label-sm"
                >
                  {copiedCmd === 'laptop' ? 'Copied' : 'Copy'}
                </button>
              </div>
            </div>

            <div className="p-gutter-md rounded bg-surface-subtle border border-border-subtle flex flex-col gap-gutter-xs">
              <span className="font-title text-title-md text-on-surface">
                2. Server Utama ASUS K31AM-J (Hub + Personal Vault + Agent)
              </span>
              <p className="font-body text-body-sm text-on-surface-muted">
                Menyiapkan FastAPI Hub (`:8765`), kuota SSD Fallback 150 GB `/srv/ag/personal`, Samba SMB3 LAN, dan FileBrowser Tailscale:
              </p>
              <div className="flex items-center justify-between gap-gutter-sm bg-surface-terminal border border-border-subtle rounded p-gutter-sm">
                <code className="font-mono text-mono-sm text-on-surface-terminal overflow-x-auto">
                  {hubSetupCmd}
                </code>
                <button
                  type="button"
                  onClick={() => copyCommand('hub', hubSetupCmd)}
                  className="shrink-0 px-gutter-sm py-gutter-xs rounded bg-surface-elevated border border-border-subtle font-label text-label-sm"
                >
                  {copiedCmd === 'hub' ? 'Copied' : 'Copy'}
                </button>
              </div>
            </div>
          </div>
        )}
      </section>
    </div>
  );
};

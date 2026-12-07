import React, { useMemo, useState } from 'react';
import type { HubApiClient } from '../api';
import type { PairingTokenResponse } from '../types';
import { QrCodeSvg } from './QrCodeSvg';

interface AgentSetupWizardProps {
  defaultHubUrl: string;
  api?: HubApiClient | null;
  hasAuth?: boolean;
  onTokenGenerated?: (pairResp: PairingTokenResponse) => void;
}

type TargetOs = 'linux' | 'windows';
type DeviceFormFactor = 'pc' | 'laptop';
type RoleModule = 'agent' | 'hub' | 'vault';

export const AgentSetupWizard: React.FC<AgentSetupWizardProps> = ({
  defaultHubUrl,
  api = null,
  hasAuth = false,
  onTokenGenerated,
}) => {
  const [targetOs, setTargetOs] = useState<TargetOs>('linux');
  const [deviceType, setDeviceType] = useState<DeviceFormFactor>('laptop');
  const [roles, setRoles] = useState<RoleModule[]>(['agent']);
  const [hubUrl, setHubUrl] = useState<string>(defaultHubUrl || 'http://100.64.0.1:8765');
  const [pairToken, setPairToken] = useState<string>('');
  const [deviceLabel, setDeviceLabel] = useState<string>('Agent-Node-01');
  const [issuedPair, setIssuedPair] = useState<PairingTokenResponse | null>(null);
  const [busyToken, setBusyToken] = useState(false);
  const [tokenError, setTokenError] = useState('');
  const [copied, setCopied] = useState(false);

  const hasHub = roles.includes('hub');
  const hasAgent = roles.includes('agent');
  const hasVault = roles.includes('vault');

  const toggleRole = (role: RoleModule) => {
    setRoles((prev) => {
      if (prev.includes(role)) {
        if (prev.length === 1) return prev; // Minimal 1 modul aktif
        return prev.filter((r) => r !== role);
      }
      return [...prev, role];
    });
  };

  const handleGenerateToken = async () => {
    if (!api || !hasAuth) {
      setTokenError('Hubungkan Main Device dengan Bearer Token terlebih dahulu untuk membuat token 15 menit.');
      return;
    }
    setBusyToken(true);
    setTokenError('');
    try {
      const targetRole = hasHub ? 'HUB_AGENT' : 'LAPTOP_AGENT';
      const resp = await api.issuePairingToken(
        targetRole,
        deviceLabel.trim() || (deviceType === 'laptop' ? 'Laptop-Agent' : 'Desktop-Agent')
      );
      setIssuedPair(resp);
      setPairToken(resp.pairing_token);
      setHubUrl(resp.hub_url);
      if (onTokenGenerated) onTokenGenerated(resp);
    } catch (err) {
      setTokenError(err instanceof Error ? err.message : 'Gagal membuat Pairing Token 15 menit.');
    } finally {
      setBusyToken(false);
    }
  };

  const rolesCsv = useMemo(() => {
    const ordered: RoleModule[] = ['agent', 'hub', 'vault'];
    return ordered.filter((r) => roles.includes(r)).join(',');
  }, [roles]);

  const cleanHubUrl = hubUrl.trim().replace(/\/+$/, '') || 'http://100.64.0.1:8765';
  const cleanToken = pairToken.trim() || '<PAIRING_TOKEN>';

  const generatedCommand = useMemo(() => {
    if (targetOs === 'linux') {
      const connFlags = hasHub ? '' : ` --hub-url ${cleanHubUrl} --pair-token ${cleanToken}`;
      return `sudo ./server-provisioning/setup_server.sh --os linux --device ${deviceType} --roles ${rolesCsv}${connFlags}`;
    }
    const connFlags = hasHub ? '' : ` -HubUrl ${cleanHubUrl} -PairToken ${cleanToken}`;
    return `powershell -ExecutionPolicy Bypass -File .\\server-provisioning\\windows\\setup_windows_agent.ps1 -DeviceType ${deviceType} -Roles ${rolesCsv}${connFlags}`;
  }, [targetOs, deviceType, rolesCsv, hasHub, cleanHubUrl, cleanToken]);

  const summaryPoints = useMemo(() => {
    const pts: string[] = [];
    if (targetOs === 'linux') {
      pts.push('Debian 12 / Ubuntu XFCE4 X11 (DISPLAY=:0), LightDM auto-login, zram-tools, Timeshift, UFW LAN+Tailscale, & noVNC (:6080).');
      if (deviceType === 'laptop') {
        pts.push('HandleLidSwitch=ignore + batas cas baterai TLP 60%–80% + penjaga baterai darurat <20%.');
      }
      if (hasAgent) {
        pts.push('Daemon ag-node-daemon (heartbeat 30s), UX Healthcheck Chromium, & Safe-Idle Shutdown Gate 19:00–05:30.');
      }
      if (hasHub) {
        pts.push('FastAPI Control Plane Hub (:8765), SQLite WAL /srv/ag/ssd-state/hub.db, & Web UI static dist/.');
      }
      if (hasVault) {
        pts.push('Personal Vault terisolasi /srv/ag/personal (150 GB SSD loopback / HDD AG_VAULT_HDD), Samba SMB3 LAN, & FileBrowser Tailscale (:8484).');
      }
    } else {
      pts.push('Hierarki C:\\ag-platform\\workspaces\\{inbox,active,outbox,pkg-cache} & C:\\ag-platform\\ssd-state\\ + TightVNC/websockify noVNC (:6080).');
      if (deviceType === 'laptop') {
        pts.push('powercfg lid-close ignore pada daya AC + penjaga baterai darurat Win32_Battery <20%.');
      }
      if (hasAgent) {
        pts.push('Windows Task Scheduler (AtLogOn sesi interaktif) untuk AG-Node-Daemon, AG-UX-Healthcheck, & AG-Safe-Shutdown-Gate.');
      }
      if (hasHub) {
        pts.push('Task Scheduler AG-Head-Control-Hub (:8765) & aturan Windows Defender Firewall terbatas ke LAN + Tailscale (100.64.0.0/10).');
      }
      if (hasVault) {
        pts.push('Isolasi NTFS ACL (icacls) akun Agent vs ag-vault, SMB Share terenkripsi (New-SmbShare), & Firewall port 445 LAN/Tailscale.');
      }
    }
    return pts;
  }, [targetOs, deviceType, hasAgent, hasHub, hasVault]);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(generatedCommand);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // ignore clipboard errors
    }
  };

  return (
    <div className="flex flex-col gap-gutter-md">
      {/* Step 1 & 2: OS & Device Form Factor */}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-gutter-md">
        <div className="flex flex-col gap-gutter-xs">
          <span className="font-label text-label-md text-on-surface">1. OS Target</span>
          <div className="grid grid-cols-2 gap-gutter-xs">
            <button
              type="button"
              onClick={() => setTargetOs('linux')}
              className={`px-gutter-sm py-gutter-sm rounded border font-label text-label-sm text-left flex items-center gap-gutter-xs ${
                targetOs === 'linux'
                  ? 'bg-primary-container border-primary text-on-primary-container'
                  : 'bg-surface-subtle border-border-subtle text-on-surface-muted hover:text-on-surface'
              }`}
            >
              <span className="material-symbols-outlined text-title-md">terminal</span>
              <span>Debian / Ubuntu Linux</span>
            </button>
            <button
              type="button"
              onClick={() => setTargetOs('windows')}
              className={`px-gutter-sm py-gutter-sm rounded border font-label text-label-sm text-left flex items-center gap-gutter-xs ${
                targetOs === 'windows'
                  ? 'bg-primary-container border-primary text-on-primary-container'
                  : 'bg-surface-subtle border-border-subtle text-on-surface-muted hover:text-on-surface'
              }`}
            >
              <span className="material-symbols-outlined text-title-md">desktop_windows</span>
              <span>Windows 10/11 / Server</span>
            </button>
          </div>
        </div>

        <div className="flex flex-col gap-gutter-xs">
          <span className="font-label text-label-md text-on-surface">2. Tipe Perangkat</span>
          <div className="grid grid-cols-2 gap-gutter-xs">
            <button
              type="button"
              onClick={() => setDeviceType('pc')}
              className={`px-gutter-sm py-gutter-sm rounded border font-label text-label-sm text-left flex items-center gap-gutter-xs ${
                deviceType === 'pc'
                  ? 'bg-primary-container border-primary text-on-primary-container'
                  : 'bg-surface-subtle border-border-subtle text-on-surface-muted hover:text-on-surface'
              }`}
            >
              <span className="material-symbols-outlined text-title-md">computer</span>
              <span>PC Desktop</span>
            </button>
            <button
              type="button"
              onClick={() => setDeviceType('laptop')}
              className={`px-gutter-sm py-gutter-sm rounded border font-label text-label-sm text-left flex items-center gap-gutter-xs ${
                deviceType === 'laptop'
                  ? 'bg-primary-container border-primary text-on-primary-container'
                  : 'bg-surface-subtle border-border-subtle text-on-surface-muted hover:text-on-surface'
              }`}
            >
              <span className="material-symbols-outlined text-title-md">laptop_mac</span>
              <span>Laptop</span>
            </button>
          </div>
        </div>
      </div>

      {/* Step 3: Modul / Peran */}
      <div className="flex flex-col gap-gutter-xs">
        <span className="font-label text-label-md text-on-surface">3. Modul / Peran Node</span>
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-gutter-xs">
          {(
            [
              { id: 'agent', label: 'Agent Worker', hint: 'Eksekutor job & UX Chromium' },
              { id: 'hub', label: 'Hub Utama', hint: 'FastAPI Head Control (:8765)' },
              { id: 'vault', label: 'Personal Vault', hint: 'SMB + FileBrowser terisolasi' },
            ] as Array<{ id: RoleModule; label: string; hint: string }>
          ).map((mod) => {
            const checked = roles.includes(mod.id);
            return (
              <label
                key={mod.id}
                className={`p-gutter-sm rounded border cursor-pointer flex items-start gap-gutter-sm ${
                  checked
                    ? 'bg-primary-container/60 border-primary text-on-surface'
                    : 'bg-surface-subtle border-border-subtle text-on-surface-muted'
                }`}
              >
                <input
                  type="checkbox"
                  checked={checked}
                  onChange={() => toggleRole(mod.id)}
                  className="mt-0.5 accent-primary"
                />
                <span className="flex flex-col">
                  <span className="font-label text-label-md text-on-surface">{mod.label}</span>
                  <span className="font-body text-body-sm text-on-surface-muted">{mod.hint}</span>
                </span>
              </label>
            );
          })}
        </div>
      </div>

      {/* Step 4: Parameter Koneksi (jika Hub Utama tidak dicentang) */}
      {!hasHub && (
        <div className="p-gutter-md rounded bg-surface-subtle border border-border-subtle flex flex-col gap-gutter-sm">
          <div className="flex flex-wrap items-center justify-between gap-gutter-sm">
            <span className="font-label text-label-md text-on-surface">
              4. Parameter Koneksi ke Hub
            </span>
            <button
              type="button"
              disabled={busyToken}
              onClick={() => void handleGenerateToken()}
              className="inline-flex items-center gap-1 px-gutter-sm py-1 rounded bg-primary text-on-primary font-label text-label-sm hover:opacity-90 disabled:opacity-50"
            >
              <span className="material-symbols-outlined text-body-sm">key</span>
              <span>{busyToken ? 'Generating...' : 'Generate 15m Token'}</span>
            </button>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-gutter-sm">
            <label className="flex flex-col gap-1">
              <span className="font-label text-label-sm text-on-surface-muted">Hub URL</span>
              <input
                type="url"
                value={hubUrl}
                onChange={(e) => setHubUrl(e.target.value)}
                placeholder="http://100.64.0.1:8765"
                className="px-gutter-sm py-1.5 rounded bg-surface-terminal border border-border-subtle font-mono text-mono-sm text-on-surface"
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="font-label text-label-sm text-on-surface-muted">Label Node</span>
              <input
                type="text"
                value={deviceLabel}
                onChange={(e) => setDeviceLabel(e.target.value)}
                placeholder="Laptop-Worker-01"
                className="px-gutter-sm py-1.5 rounded bg-surface-terminal border border-border-subtle font-mono text-mono-sm text-on-surface"
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="font-label text-label-sm text-on-surface-muted">
                Pairing Token (15m)
              </span>
              <input
                type="text"
                value={pairToken}
                onChange={(e) => setPairToken(e.target.value)}
                placeholder="HC-AG-XXXX-XXXXXX"
                className="px-gutter-sm py-1.5 rounded bg-surface-terminal border border-border-subtle font-mono text-mono-sm text-on-surface"
              />
            </label>
          </div>

          {tokenError && (
            <p className="font-body text-body-sm text-on-halt-container">{tokenError}</p>
          )}

          {issuedPair && (
            <div className="flex items-center gap-gutter-md pt-gutter-xs">
              <div className="p-1.5 rounded bg-white border border-border-subtle shrink-0">
                <QrCodeSvg value={issuedPair.qr_payload_string} size={72} />
              </div>
              <div className="font-mono text-mono-sm text-on-surface-muted">
                Token aktif hingga {new Date(issuedPair.expires_at).toLocaleTimeString()}
              </div>
            </div>
          )}
        </div>
      )}

      {/* Output Perintah + Ringkasan */}
      <div className="flex flex-col gap-gutter-xs">
        <span className="font-label text-label-md text-on-surface">
          Perintah Setup Otomatis ({targetOs === 'linux' ? 'Debian/Ubuntu' : 'Windows PowerShell'})
        </span>
        <div className="flex items-center justify-between gap-gutter-sm bg-surface-terminal border border-border-strong rounded p-gutter-sm">
          <code className="font-mono text-mono-sm text-on-surface-terminal overflow-x-auto whitespace-nowrap">
            {generatedCommand}
          </code>
          <button
            type="button"
            onClick={() => void handleCopy()}
            className="shrink-0 inline-flex items-center gap-1 px-gutter-md py-1 rounded bg-surface-elevated border border-border-subtle font-label text-label-sm text-on-surface hover:bg-surface-hover"
          >
            <span className="material-symbols-outlined text-body-sm">content_copy</span>
            <span>{copied ? 'Copied!' : 'Copy'}</span>
          </button>
        </div>
      </div>

      <ul className="list-disc pl-5 flex flex-col gap-1 font-body text-body-sm text-on-surface-muted">
        {summaryPoints.map((pt, idx) => (
          <li key={idx}>{pt}</li>
        ))}
      </ul>
    </div>
  );
};

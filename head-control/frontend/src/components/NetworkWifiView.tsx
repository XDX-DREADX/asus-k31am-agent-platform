import React, { useEffect, useState } from 'react';
import type { HubApiClient } from '../api';
import type { DeviceItem, WifiNetworkItem } from '../types';

interface NetworkWifiViewProps {
  api: HubApiClient;
  devices: DeviceItem[];
  hubTailscaleIp: string;
  initialTargetDeviceId?: string;
}

export const NetworkWifiView: React.FC<NetworkWifiViewProps> = ({
  api,
  devices,
  hubTailscaleIp,
  initialTargetDeviceId,
}) => {
  const controllableNodes = devices.filter(
    (d) => d.role === 'HUB_AGENT' || d.role === 'LAPTOP_AGENT'
  );
  const [selectedDeviceId, setSelectedDeviceId] = useState<string>(
    initialTargetDeviceId || controllableNodes[0]?.device_id || ''
  );
  const [networks, setNetworks] = useState<WifiNetworkItem[]>([]);
  const [targetSsid, setTargetSsid] = useState('');
  const [wifiPassword, setWifiPassword] = useState('');
  const [prioritySlot, setPrioritySlot] = useState<number>(1);
  const [loading, setLoading] = useState(false);
  const [statusMsg, setStatusMsg] = useState('');
  const [errorMsg, setErrorMsg] = useState('');

  useEffect(() => {
    if (initialTargetDeviceId) {
      setSelectedDeviceId(initialTargetDeviceId);
    }
  }, [initialTargetDeviceId]);

  const loadWifi = async (devId?: string) => {
    setLoading(true);
    setErrorMsg('');
    try {
      const res = await api.getWifiNetworks(devId || selectedDeviceId || undefined);
      setNetworks(res.networks);
      if (res.networks.length > 0 && !targetSsid) {
        setTargetSsid(res.networks[0].ssid);
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Gagal memindai jaringan Wi-Fi.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadWifi(selectedDeviceId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedDeviceId]);

  const handleSwitchSsid = async (ev: React.FormEvent) => {
    ev.preventDefault();
    setLoading(true);
    setErrorMsg('');
    setStatusMsg('');
    try {
      const res = await api.switchWifiNetwork({
        ssid: targetSsid.trim(),
        password: wifiPassword || undefined,
        priority_slot: prioritySlot,
        target_device_id: selectedDeviceId || undefined,
      });
      setStatusMsg(
        `Berhasil menghubungkan ke SSID '${res.ssid}' (prioritas failover ${res.priority || 50}).`
      );
      setWifiPassword('');
      await loadWifi(selectedDeviceId);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Gagal mengganti SSID Wi-Fi.');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="flex flex-col gap-gutter-lg">
      {/* Top Bar */}
      <header className="flex flex-wrap items-center justify-between gap-gutter-md pb-gutter-lg border-b border-border-subtle">
        <div className="flex flex-col gap-gutter-xs">
          <h1 className="font-headline text-headline-lg text-on-surface">Network &amp; Wi-Fi</h1>
          <span className="font-mono text-mono-sm text-on-surface-muted">
            Tailscale Mesh VPN · LAN Priority 100 &amp; Wi-Fi Failover (50 / 40 / 30)
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-gutter-sm">
          <select
            aria-label="Select Node for Wi-Fi Control"
            value={selectedDeviceId}
            onChange={(e) => setSelectedDeviceId(e.target.value)}
            className="bg-surface-elevated border border-border-subtle rounded px-gutter-md py-gutter-sm font-mono text-mono-sm text-on-surface"
          >
            {controllableNodes.map((n) => (
              <option key={n.device_id} value={n.device_id}>
                {n.name} ({n.role})
              </option>
            ))}
          </select>

          <button
            type="button"
            disabled={loading}
            onClick={() => void loadWifi(selectedDeviceId)}
            className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-sm rounded bg-surface-elevated border border-border-subtle font-label text-label-lg text-on-surface hover:bg-surface-hover"
          >
            <span className="material-symbols-outlined text-title-md">refresh</span>
            <span>Scan Wi-Fi</span>
          </button>
        </div>
      </header>

      {errorMsg && (
        <div className="p-gutter-sm rounded bg-halt-container border border-halt text-on-halt-container font-body text-body-sm">
          {errorMsg}
        </div>
      )}
      {statusMsg && (
        <div className="p-gutter-sm rounded bg-healthy-container border border-healthy text-on-healthy-container font-body text-body-sm">
          {statusMsg}
        </div>
      )}

      {/* Row 1: Tailscale Mesh & Switch Wi-Fi SSID Control */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-gutter-lg items-stretch">
        <section className="xl:col-span-6 bg-surface-elevated border border-border-subtle rounded-md p-gutter-lg flex flex-col gap-gutter-md">
          <header className="flex items-center justify-between gap-gutter-sm border-b border-border-subtle pb-gutter-md">
            <div>
              <h2 className="font-headline text-headline-md text-on-surface-elevated">
                Tailscale Mesh &amp; Failover Policy
              </h2>
              <p className="font-mono text-mono-sm text-on-surface-muted">
                UFW locked to LAN RFC1918 &amp; tailscale0
              </p>
            </div>
            <span className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-full bg-healthy-container text-on-healthy-container font-label text-label-sm">
              <span className="w-1.5 h-1.5 rounded-full bg-healthy" />
              <span>Mesh Active</span>
            </span>
          </header>

          <div className="grid grid-cols-2 gap-gutter-md">
            <div className="p-gutter-md rounded bg-surface-subtle border border-border-subtle flex flex-col gap-gutter-xs">
              <span className="font-label text-label-sm text-on-surface-muted">Hub Tailscale IPv4</span>
              <span className="font-mono text-mono-md text-on-surface tabular-nums">
                {hubTailscaleIp}
              </span>
            </div>
            <div className="p-gutter-md rounded bg-surface-subtle border border-border-subtle flex flex-col gap-gutter-xs">
              <span className="font-label text-label-sm text-on-surface-muted">Ethernet Priority</span>
              <span className="font-mono text-mono-md text-on-healthy-container tabular-nums">
                100 (Primary LAN)
              </span>
            </div>
          </div>

          {/* Available Wi-Fi Networks List */}
          <div className="flex flex-col gap-gutter-xs">
            <span className="font-label text-label-sm text-on-surface-muted">
              Detected Wi-Fi Networks (`nmcli` shell=False)
            </span>
            <div className="flex flex-col gap-gutter-xs max-h-56 overflow-y-auto">
              {networks.map((net) => (
                <button
                  key={`${net.ssid}-${net.security}`}
                  type="button"
                  onClick={() => setTargetSsid(net.ssid)}
                  className={`p-gutter-sm rounded border flex items-center justify-between text-left transition-colors duration-state-change ${
                    net.in_use
                      ? 'bg-primary-container border-primary'
                      : 'bg-surface-subtle border-border-subtle hover:bg-surface-hover'
                  }`}
                >
                  <div className="flex items-center gap-gutter-sm min-w-0">
                    <span className="material-symbols-outlined text-title-md text-primary">
                      wifi
                    </span>
                    <span className="font-mono text-mono-md text-on-surface truncate">
                      {net.ssid}
                    </span>
                  </div>
                  <div className="flex items-center gap-gutter-sm shrink-0 font-mono text-mono-sm">
                    <span className="text-on-surface-muted">{net.security || 'WPA2'}</span>
                    <span className="tabular-nums text-on-surface">{net.signal}%</span>
                    {net.in_use && (
                      <span className="px-gutter-xs py-0.5 rounded-sm bg-healthy-container text-on-healthy-container text-label-sm">
                        Connected
                      </span>
                    )}
                  </div>
                </button>
              ))}
            </div>
          </div>
        </section>

        {/* Switch Wi-Fi SSID Form */}
        <section className="xl:col-span-6 bg-surface-elevated border border-border-subtle rounded-md p-gutter-lg flex flex-col justify-between gap-gutter-md">
          <form onSubmit={handleSwitchSsid} className="flex flex-col gap-gutter-md">
            <header className="border-b border-border-subtle pb-gutter-md">
              <h2 className="font-headline text-headline-md text-on-surface-elevated">
                Switch Wi-Fi SSID
              </h2>
              <p className="font-body text-body-sm text-on-surface-muted">
                Executes strict input-validated `nmcli device wifi connect` without shell evaluation.
              </p>
            </header>

            <label className="flex flex-col gap-gutter-xs">
              <span className="font-label text-label-md text-on-surface">Target SSID</span>
              <input
                type="text"
                required
                maxLength={32}
                value={targetSsid}
                onChange={(e) => setTargetSsid(e.target.value)}
                placeholder="HomeNet_5G"
                className="px-gutter-md py-gutter-sm rounded bg-surface-terminal border border-border-subtle font-mono text-mono-md text-on-surface focus:outline-none focus:ring-2 focus:ring-primary"
              />
            </label>

            <label className="flex flex-col gap-gutter-xs">
              <span className="font-label text-label-md text-on-surface">
                WPA2 / WPA3 Passphrase (kosongkan jika profil sudah tersimpan)
              </span>
              <input
                type="password"
                value={wifiPassword}
                onChange={(e) => setWifiPassword(e.target.value)}
                placeholder="••••••••••••"
                className="px-gutter-md py-gutter-sm rounded bg-surface-terminal border border-border-subtle font-mono text-mono-md text-on-surface focus:outline-none focus:ring-2 focus:ring-primary"
              />
            </label>

            <label className="flex flex-col gap-gutter-xs">
              <span className="font-label text-label-md text-on-surface">
                Failover Autoconnect Priority Slot
              </span>
              <select
                value={prioritySlot}
                onChange={(e) => setPrioritySlot(Number(e.target.value))}
                className="px-gutter-md py-gutter-sm rounded bg-surface-terminal border border-border-subtle font-mono text-mono-sm text-on-surface"
              >
                <option value={1}>Slot 1 — Priority 50 (Primary Home Wi-Fi)</option>
                <option value={2}>Slot 2 — Priority 40 (Secondary 2.4G Wi-Fi)</option>
                <option value={3}>Slot 3 — Priority 30 (Mobile Hotspot Fallback)</option>
              </select>
            </label>

            <button
              type="submit"
              disabled={loading || !targetSsid.trim()}
              className="w-full inline-flex items-center justify-center gap-gutter-sm px-gutter-lg py-gutter-md rounded bg-primary text-on-primary font-label text-label-lg hover:opacity-90 disabled:opacity-50"
            >
              <span className="material-symbols-outlined text-title-md">swap_horiz</span>
              <span>{loading ? 'Applying nmcli...' : 'Switch Wi-Fi SSID'}</span>
            </button>
          </form>

          {/* Tailnet Peers Table */}
          <div className="pt-gutter-md border-t border-border-subtle">
            <span className="font-label text-label-sm text-on-surface-muted">
              Registered Tailnet Peers ({devices.length})
            </span>
            <div className="mt-gutter-xs flex flex-col gap-gutter-xs font-mono text-mono-sm">
              {devices.map((d) => (
                <div key={d.device_id} className="flex items-center justify-between">
                  <span className="text-on-surface truncate">{d.name}</span>
                  <span className="text-on-surface-muted tabular-nums">
                    {d.tailscale_ip || '—'} · {d.status}
                  </span>
                </div>
              ))}
            </div>
          </div>
        </section>
      </div>
    </div>
  );
};

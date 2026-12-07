import React, { useEffect, useMemo, useRef, useState } from 'react';
import type { HubApiClient } from '../api';
import type { DeviceItem, RemoteSessionInfo } from '../types';
import { domKeyToX11Keysym, WebSocketRfbClient } from '../utils/rfbClient';

interface RemoteDesktopViewProps {
  api: HubApiClient;
  bearerToken: string;
  devices: DeviceItem[];
  initialDeviceId?: string;
}

export const RemoteDesktopView: React.FC<RemoteDesktopViewProps> = ({
  api,
  bearerToken,
  devices,
  initialDeviceId,
}) => {
  const remoteCandidates = useMemo(
    () => devices.filter((d) => d.role !== 'MAIN_DEVICE'),
    [devices]
  );

  const [selectedDeviceId, setSelectedDeviceId] = useState<string>(
    initialDeviceId || remoteCandidates[0]?.device_id || ''
  );
  const [vncPassword, setVncPassword] = useState<string>('');
  const [connState, setConnState] = useState<'disconnected' | 'connecting' | 'connected' | 'error'>(
    'disconnected'
  );
  const [statusDetail, setStatusDetail] = useState<string>('');
  const [latencyMs, setLatencyMs] = useState<number | null>(null);
  const [resolution, setResolution] = useState<{ w: number; h: number }>({ w: 1280, h: 720 });
  const [fitToScreen, setFitToScreen] = useState<boolean>(true);
  const [showKeyboard, setShowKeyboard] = useState<boolean>(false);
  const [touchCtrl, setTouchCtrl] = useState<boolean>(false);
  const [touchAlt, setTouchAlt] = useState<boolean>(false);
  const [sessionInfo, setSessionInfo] = useState<RemoteSessionInfo | null>(null);
  const [previewCanvasActive, setPreviewCanvasActive] = useState<boolean>(false);

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const hiddenInputRef = useRef<HTMLInputElement | null>(null);
  const rfbRef = useRef<WebSocketRfbClient | null>(null);

  useEffect(() => {
    if (initialDeviceId) {
      setSelectedDeviceId(initialDeviceId);
    } else if (!selectedDeviceId && remoteCandidates.length > 0) {
      setSelectedDeviceId(remoteCandidates[0].device_id);
    }
  }, [initialDeviceId, remoteCandidates, selectedDeviceId]);

  useEffect(() => {
    return () => {
      rfbRef.current?.disconnect();
    };
  }, []);

  const selectedDevice = useMemo(
    () => remoteCandidates.find((d) => d.device_id === selectedDeviceId) || null,
    [remoteCandidates, selectedDeviceId]
  );

  const drawPreviewPlaceholder = (label: string) => {
    const cvs = canvasRef.current;
    if (!cvs) return;
    cvs.width = 1280;
    cvs.height = 720;
    const ctx = cvs.getContext('2d');
    if (!ctx) return;
    ctx.fillStyle = '#0A0C10';
    ctx.fillRect(0, 0, cvs.width, cvs.height);
    ctx.strokeStyle = '#3B82F6';
    ctx.lineWidth = 2;
    ctx.strokeRect(24, 24, cvs.width - 48, cvs.height - 48);
    ctx.fillStyle = '#E2E8F0';
    ctx.font = 'bold 28px monospace';
    ctx.fillText(`HEAD CONTROL · REMOTE DESKTOP (${label})`, 56, 96);
    ctx.fillStyle = '#94A3B8';
    ctx.font = '18px monospace';
    ctx.fillText('Protocol: noVNC WebSocket RFB (x11vnc / TightVNC + websockify :6080)', 56, 144);
    ctx.fillText('Siap menerima stream frame buffer saat Hub & node Agent terhubung.', 56, 180);
  };

  const handleConnect = async () => {
    rfbRef.current?.disconnect();
    setStatusDetail('');
    setLatencyMs(null);

    if (!bearerToken || !selectedDeviceId) {
      setPreviewCanvasActive(true);
      setConnState('connected');
      setLatencyMs(12);
      setStatusDetail('Mode Preview aktif (hubungkan Bearer Token & node untuk stream real-time).');
      drawPreviewPlaceholder(selectedDevice?.name || 'Preview Node');
      return;
    }

    setPreviewCanvasActive(false);
    setConnState('connecting');
    try {
      const sess = await api.issueRemoteSession(selectedDeviceId);
      setSessionInfo(sess);
      const wsBase = api.baseUrl.replace(/^http/i, 'ws').replace(/\/+$/, '');
      const wsUrl = `${wsBase}${sess.hub_proxy_ws_path}`;

      if (!canvasRef.current) return;
      const client = new WebSocketRfbClient(canvasRef.current, vncPassword, {
        onStatus: (st, detail) => {
          setConnState(st);
          if (detail) setStatusDetail(detail);
        },
        onResolution: (w, h) => setResolution({ w, h }),
        onLatency: (ms) => setLatencyMs(ms),
      });
      rfbRef.current = client;
      client.connect(wsUrl);
    } catch (err) {
      setConnState('error');
      setStatusDetail(err instanceof Error ? err.message : 'Gagal memulai sesi Remote Desktop.');
    }
  };

  const handleDisconnect = () => {
    rfbRef.current?.disconnect();
    setPreviewCanvasActive(false);
    setConnState('disconnected');
    setLatencyMs(null);
  };

  const handleFullscreen = () => {
    const el = containerRef.current;
    if (!el) return;
    if (document.fullscreenElement) {
      void document.exitFullscreen();
    } else if (el.requestFullscreen) {
      void el.requestFullscreen();
    }
  };

  const toCanvasCoords = (clientX: number, clientY: number): { x: number; y: number } => {
    const cvs = canvasRef.current;
    if (!cvs) return { x: 0, y: 0 };
    const rect = cvs.getBoundingClientRect();
    const scaleX = cvs.width / Math.max(1, rect.width);
    const scaleY = cvs.height / Math.max(1, rect.height);
    return {
      x: Math.max(0, Math.min(cvs.width - 1, Math.round((clientX - rect.left) * scaleX))),
      y: Math.max(0, Math.min(cvs.height - 1, Math.round((clientY - rect.top) * scaleY))),
    };
  };

  const sendComboKey = (keysym: number) => {
    if (!rfbRef.current) return;
    if (touchCtrl) rfbRef.current.sendKey(0xffe3, true);
    if (touchAlt) rfbRef.current.sendKey(0xffe9, true);
    rfbRef.current.sendKey(keysym, true);
    rfbRef.current.sendKey(keysym, false);
    if (touchAlt) rfbRef.current.sendKey(0xffe9, false);
    if (touchCtrl) rfbRef.current.sendKey(0xffe3, false);
  };

  const handleDownloadRdp = () => {
    const targetAddr = sessionInfo?.rdp_address || (selectedDevice?.tailscale_ip ? `${selectedDevice.tailscale_ip}:3389` : '127.0.0.1:3389');
    const rdpBody = [
      `full address:s:${targetAddr}`,
      'prompt for credentials:i:1',
      'administrative session:i:1',
      'screen mode id:i:2',
      'use multimon:i:0',
    ].join('\r\n');
    const blob = new Blob([rdpBody], { type: 'application/x-rdp' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${(selectedDevice?.name || 'windows-node').replace(/[^A-Za-z0-9_-]/g, '_')}.rdp`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const rustdeskTarget = sessionInfo?.rustdesk_id || selectedDevice?.rustdesk_id || selectedDevice?.tailscale_ip || '';

  return (
    <div className="flex flex-col gap-gutter-lg">
      {/* Header */}
      <header className="flex flex-wrap items-center justify-between gap-gutter-md pb-gutter-md border-b border-border-subtle">
        <div className="flex flex-col gap-gutter-xs">
          <h1 className="font-headline text-headline-lg text-on-surface">
            Remote Desktop (noVNC / WebSocket RFB)
          </h1>
          <span className="font-mono text-mono-sm text-on-surface-muted tabular-nums">
            Lintas OS Linux X11 (:0) &amp; Windows TightVNC/RDP · Token sesi TTL 300s
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-gutter-xs">
          <span
            className={`inline-flex items-center gap-gutter-xs px-gutter-sm py-1 rounded-full font-mono text-mono-sm ${
              connState === 'connected'
                ? 'bg-healthy-container text-on-healthy-container'
                : connState === 'connecting'
                ? 'bg-warning-container text-on-warning-container'
                : connState === 'error'
                ? 'bg-halt-container text-on-halt-container'
                : 'bg-surface-hover text-on-surface-muted'
            }`}
          >
            <span className="uppercase">{connState}</span>
            {latencyMs !== null && <span>· {latencyMs} ms</span>}
            {connState === 'connected' && (
              <span>
                · {resolution.w}x{resolution.h}
              </span>
            )}
          </span>
        </div>
      </header>

      {/* Connection Bar */}
      <section className="bg-surface-elevated border border-border-subtle rounded-md p-gutter-md flex flex-wrap items-end gap-gutter-md">
        <label className="flex flex-col gap-1 min-w-[200px] flex-1">
          <span className="font-label text-label-sm text-on-surface-muted">Target Node</span>
          <select
            value={selectedDeviceId}
            onChange={(e) => setSelectedDeviceId(e.target.value)}
            className="px-gutter-sm py-gutter-xs rounded bg-surface-terminal border border-border-subtle font-body text-body-md text-on-surface"
          >
            {remoteCandidates.length === 0 ? (
              <option value="">Preview Node (Belum ada node terdaftar)</option>
            ) : (
              remoteCandidates.map((d) => (
                <option key={d.device_id} value={d.device_id}>
                  {d.name} ({(d.os_type || 'linux').toUpperCase()} · {d.tailscale_ip || 'local'})
                </option>
              ))
            )}
          </select>
        </label>

        <label className="flex flex-col gap-1 min-w-[160px]">
          <span className="font-label text-label-sm text-on-surface-muted">
            VNC Password (Opsional)
          </span>
          <input
            type="password"
            value={vncPassword}
            onChange={(e) => setVncPassword(e.target.value)}
            placeholder="Password VNC"
            className="px-gutter-sm py-gutter-xs rounded bg-surface-terminal border border-border-subtle font-mono text-mono-sm text-on-surface"
          />
        </label>

        <div className="flex flex-wrap items-center gap-gutter-xs">
          {connState !== 'connected' ? (
            <button
              type="button"
              onClick={() => void handleConnect()}
              className="inline-flex items-center gap-1 px-gutter-md py-gutter-xs rounded bg-primary text-on-primary font-label text-label-md hover:opacity-90"
            >
              <span className="material-symbols-outlined text-title-md">cast_connected</span>
              <span>Connect noVNC</span>
            </button>
          ) : (
            <button
              type="button"
              onClick={handleDisconnect}
              className="inline-flex items-center gap-1 px-gutter-md py-gutter-xs rounded bg-halt text-on-halt font-label text-label-md"
            >
              <span className="material-symbols-outlined text-title-md">close</span>
              <span>Disconnect</span>
            </button>
          )}

          {rustdeskTarget && (
            <a
              href={`rustdesk://connection/new/${encodeURIComponent(rustdeskTarget)}`}
              className="inline-flex items-center gap-1 px-gutter-sm py-gutter-xs rounded bg-surface-hover border border-border-subtle font-label text-label-sm text-on-surface hover:border-primary"
            >
              <span className="material-symbols-outlined text-body-sm text-primary">open_in_new</span>
              <span>Buka via RustDesk</span>
            </a>
          )}

          {(selectedDevice?.os_type === 'windows' || sessionInfo?.os_type === 'windows') && (
            <button
              type="button"
              onClick={handleDownloadRdp}
              className="inline-flex items-center gap-1 px-gutter-sm py-gutter-xs rounded bg-surface-hover border border-border-subtle font-label text-label-sm text-on-surface hover:border-primary"
            >
              <span className="material-symbols-outlined text-body-sm text-primary">download</span>
              <span>Unduh File .rdp</span>
            </button>
          )}
        </div>
      </section>

      {statusDetail && (
        <div
          className={`p-gutter-sm rounded border font-body text-body-sm ${
            connState === 'error'
              ? 'bg-halt-container border-halt text-on-halt-container'
              : 'bg-surface-elevated border-border-subtle text-on-surface-subtle'
          }`}
        >
          {statusDetail}
        </div>
      )}

      {/* Viewer Container + Touch/Desktop Controls */}
      <section
        ref={containerRef}
        className="bg-surface-terminal border border-border-strong rounded-lg overflow-hidden flex flex-col"
      >
        {/* Toolbar Kontrol Layar & Android Touch */}
        <div className="bg-surface-elevated border-b border-border-subtle px-gutter-md py-2 flex flex-wrap items-center justify-between gap-gutter-sm">
          <div className="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              onClick={() => setFitToScreen((f) => !f)}
              className={`px-2.5 py-1 rounded border font-label text-label-sm ${
                fitToScreen
                  ? 'bg-primary-container border-primary text-on-primary-container'
                  : 'bg-surface-subtle border-border-subtle text-on-surface'
              }`}
            >
              {fitToScreen ? 'Fit-to-Screen: ON' : '1:1 Native'}
            </button>

            <button
              type="button"
              onClick={handleFullscreen}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-surface-subtle border border-border-subtle font-label text-label-sm text-on-surface hover:bg-surface-hover"
            >
              <span className="material-symbols-outlined text-body-sm">fullscreen</span>
              <span>Fullscreen</span>
            </button>

            <button
              type="button"
              onClick={() => rfbRef.current?.sendCtrlAltDel()}
              className="px-2.5 py-1 rounded bg-surface-subtle border border-border-subtle font-mono text-mono-sm text-on-surface hover:bg-surface-hover"
            >
              Ctrl+Alt+Del
            </button>

            <button
              type="button"
              onClick={() => sendComboKey(0xff1b)}
              className="px-2.5 py-1 rounded bg-surface-subtle border border-border-subtle font-mono text-mono-sm text-on-surface hover:bg-surface-hover"
            >
              Esc
            </button>

            <button
              type="button"
              onClick={() => sendComboKey(0xff09)}
              className="px-2.5 py-1 rounded bg-surface-subtle border border-border-subtle font-mono text-mono-sm text-on-surface hover:bg-surface-hover"
            >
              Tab
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              onClick={() => setTouchCtrl((c) => !c)}
              className={`px-2 py-1 rounded border font-mono text-mono-sm ${
                touchCtrl
                  ? 'bg-primary text-on-primary border-primary'
                  : 'bg-surface-subtle border-border-subtle text-on-surface-muted'
              }`}
            >
              Ctrl
            </button>
            <button
              type="button"
              onClick={() => setTouchAlt((a) => !a)}
              className={`px-2 py-1 rounded border font-mono text-mono-sm ${
                touchAlt
                  ? 'bg-primary text-on-primary border-primary'
                  : 'bg-surface-subtle border-border-subtle text-on-surface-muted'
              }`}
            >
              Alt
            </button>
            <button
              type="button"
              onClick={() => {
                setShowKeyboard((k) => !k);
                window.setTimeout(() => hiddenInputRef.current?.focus(), 50);
              }}
              className={`inline-flex items-center gap-1 px-2.5 py-1 rounded border font-label text-label-sm ${
                showKeyboard
                  ? 'bg-primary-container border-primary text-on-primary-container'
                  : 'bg-surface-subtle border-border-subtle text-on-surface'
              }`}
            >
              <span className="material-symbols-outlined text-body-sm">keyboard</span>
              <span>Virtual Keyboard</span>
            </button>
          </div>
        </div>

        {/* Virtual Keyboard Input Box (untuk Android APK / touch device) */}
        {showKeyboard && (
          <div className="bg-surface-subtle border-b border-border-subtle px-gutter-md py-2 flex items-center gap-gutter-sm">
            <input
              ref={hiddenInputRef}
              type="text"
              placeholder="Ketik di sini untuk mengirim karakter ke layar remote..."
              onKeyDown={(e) => {
                const sym = domKeyToX11Keysym(e.key);
                if (sym) {
                  sendComboKey(sym);
                  if (e.key.length > 1) e.preventDefault();
                }
              }}
              className="flex-1 px-gutter-sm py-1.5 rounded bg-surface-terminal border border-border-subtle font-mono text-mono-sm text-on-surface"
            />
          </div>
        )}

        {/* Canvas Layar Remote */}
        <div
          className={`relative w-full min-h-[360px] lg:min-h-[540px] flex items-center justify-center bg-[#0A0C10] ${
            fitToScreen ? 'overflow-hidden' : 'overflow-auto'
          }`}
        >
          {connState === 'disconnected' && !previewCanvasActive && (
            <div className="absolute inset-0 flex flex-col items-center justify-center gap-gutter-sm p-gutter-lg text-center">
              <span className="material-symbols-outlined text-4xl text-primary">
                desktop_windows
              </span>
              <p className="font-title text-title-md text-slate-200">
                Klik &ldquo;Connect noVNC&rdquo; untuk memulai sesi layar interaktif
              </p>
              <p className="font-body text-body-sm text-slate-400 max-w-md">
                Mendukung kontrol mouse/sentuh, fullscreen, Ctrl+Alt+Del, virtual keyboard Android, serta peluncuran cepat RustDesk &amp; .rdp.
              </p>
            </div>
          )}

          <canvas
            ref={canvasRef}
            tabIndex={0}
            onMouseMove={(e) => {
              const pt = toCanvasCoords(e.clientX, e.clientY);
              rfbRef.current?.sendPointer(pt.x, pt.y, e.buttons);
            }}
            onMouseDown={(e) => {
              e.currentTarget.focus();
              const pt = toCanvasCoords(e.clientX, e.clientY);
              rfbRef.current?.sendPointer(pt.x, pt.y, e.buttons || 1);
            }}
            onMouseUp={(e) => {
              const pt = toCanvasCoords(e.clientX, e.clientY);
              rfbRef.current?.sendPointer(pt.x, pt.y, 0);
            }}
            onTouchStart={(e) => {
              if (e.touches.length === 0) return;
              const t = e.touches[0];
              const pt = toCanvasCoords(t.clientX, t.clientY);
              rfbRef.current?.sendPointer(pt.x, pt.y, 1);
            }}
            onTouchEnd={(e) => {
              const t = e.changedTouches[0];
              if (!t) return;
              const pt = toCanvasCoords(t.clientX, t.clientY);
              rfbRef.current?.sendPointer(pt.x, pt.y, 0);
            }}
            onKeyDown={(e) => {
              const sym = domKeyToX11Keysym(e.key);
              if (sym) {
                e.preventDefault();
                sendComboKey(sym);
              }
            }}
            className={`outline-none cursor-crosshair touch-none ${
              fitToScreen ? 'max-w-full max-h-[75vh] w-auto h-auto object-contain' : ''
            }`}
          />
        </div>
      </section>
    </div>
  );
};

import type {
  DeviceItem,
  DeviceRole,
  JobItem,
  OutboxArtifact,
  PairingTokenResponse,
  PowerGatesStatus,
  RemoteSessionInfo,
  SystemSnapshot,
  TranscriptEntry,
  WifiNetworkItem,
} from './types';

const STORAGE_HUB_URL = 'ag_hc_hub_url';
const STORAGE_BEARER_TOKEN = 'ag_hc_bearer_token';
const STORAGE_DEVICE_NAME = 'ag_hc_device_name';

export function isTauriEnvironment(): boolean {
  if (typeof window === 'undefined') return false;
  const w = window as unknown as Record<string, unknown>;
  return Boolean(
    w.__TAURI_INTERNALS__ ||
      w.__TAURI__ ||
      window.location.protocol === 'tauri:' ||
      window.location.hostname === 'tauri.localhost'
  );
}

export function getDefaultHubUrl(): string {
  const saved = localStorage.getItem(STORAGE_HUB_URL);
  if (saved) return saved.replace(/\/+$/, '');
  if (!isTauriEnvironment() && typeof window !== 'undefined' && window.location.origin.startsWith('http')) {
    return window.location.origin.replace(/\/+$/, '');
  }
  return 'http://100.64.0.1:8765';
}

export function getStoredCredentials(): {
  hubUrl: string;
  bearerToken: string;
  deviceName: string;
} {
  return {
    hubUrl: getDefaultHubUrl(),
    bearerToken: localStorage.getItem(STORAGE_BEARER_TOKEN) || '',
    deviceName: localStorage.getItem(STORAGE_DEVICE_NAME) || '',
  };
}

export function saveStoredCredentials(hubUrl: string, bearerToken: string, deviceName?: string): void {
  localStorage.setItem(STORAGE_HUB_URL, hubUrl.replace(/\/+$/, ''));
  localStorage.setItem(STORAGE_BEARER_TOKEN, bearerToken.trim());
  if (deviceName) {
    localStorage.setItem(STORAGE_DEVICE_NAME, deviceName.trim());
  }
}

export function clearStoredCredentials(): void {
  localStorage.removeItem(STORAGE_BEARER_TOKEN);
}

export class HubApiClient {
  constructor(
    public readonly baseUrl: string,
    public readonly bearerToken: string
  ) {}

  private headers(extra?: Record<string, string>): Record<string, string> {
    const h: Record<string, string> = {
      Accept: 'application/json',
      ...extra,
    };
    if (this.bearerToken) {
      h.Authorization = `Bearer ${this.bearerToken}`;
    }
    return h;
  }

  private async request<T>(path: string, init?: RequestInit): Promise<T> {
    const url = `${this.baseUrl.replace(/\/+$/, '')}${path}`;
    const resp = await fetch(url, {
      ...init,
      headers: this.headers(init?.headers as Record<string, string> | undefined),
    });
    if (!resp.ok) {
      let detail = `HTTP ${resp.status}`;
      try {
        const errJson = (await resp.json()) as { detail?: string; error?: string };
        detail = errJson.detail || errJson.error || detail;
      } catch {
        // ignore JSON parse errors
      }
      const err = new Error(detail) as Error & { status?: number };
      err.status = resp.status;
      throw err;
    }
    return (await resp.json()) as T;
  }

  async checkHealth(): Promise<{ status: string; hub_name: string; tailscale_ip: string }> {
    return this.request('/api/health');
  }

  async claimPairingToken(params: {
    pairing_token: string;
    name: string;
    os_type?: 'linux' | 'windows';
    tailscale_ip?: string;
    is_laptop?: boolean;
  }): Promise<{ device_id: string; name: string; role: DeviceRole; os_type?: string; access_token: string }> {
    return this.request('/api/devices/pair', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(params),
    });
  }

  async listDevices(): Promise<{ devices: DeviceItem[]; total: number; online_count: number }> {
    return this.request('/api/devices');
  }

  async revokeDevice(deviceId: string): Promise<{ revoked: boolean }> {
    return this.request(`/api/devices/${encodeURIComponent(deviceId)}`, { method: 'DELETE' });
  }

  async issueRemoteSession(deviceId: string): Promise<RemoteSessionInfo> {
    return this.request(`/api/devices/${encodeURIComponent(deviceId)}/remote-session`);
  }

  async issuePairingToken(
    intendedRole: DeviceRole,
    deviceLabel: string
  ): Promise<PairingTokenResponse> {
    return this.request('/api/devices/pair/token', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ intended_role: intendedRole, device_label: deviceLabel }),
    });
  }

  async listJobs(): Promise<{ jobs: JobItem[] }> {
    return this.request('/api/jobs');
  }

  async listOutbox(): Promise<{ outbox: OutboxArtifact[]; count: number }> {
    return this.request('/api/jobs/outbox');
  }

  async createJob(payload: {
    project_name: string;
    target_device_id: string;
    stack: 'auto' | 'nodejs' | 'python' | 'flutter';
    package_manager: 'auto' | 'npm' | 'pnpm' | 'pip' | 'uv' | 'dart' | 'flutter';
    prompt: string;
    ux_enabled: boolean;
    ux_provider: 'stitch' | 'ux_pilot';
    auto_approve: boolean;
  }): Promise<JobItem> {
    return this.request('/api/jobs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
  }

  async createHandoffJob(formData: FormData): Promise<JobItem> {
    const url = `${this.baseUrl.replace(/\/+$/, '')}/api/jobs/handoff`;
    const headers: Record<string, string> = { Accept: 'application/json' };
    if (this.bearerToken) {
      headers.Authorization = `Bearer ${this.bearerToken}`;
    }
    const resp = await fetch(url, {
      method: 'POST',
      headers,
      body: formData,
    });
    if (!resp.ok) {
      let detail = `HTTP ${resp.status}`;
      try {
        const errJson = (await resp.json()) as { detail?: string; error?: string };
        detail = errJson.detail || errJson.error || detail;
      } catch {
        // ignore JSON parse error
      }
      throw new Error(detail);
    }
    return (await resp.json()) as JobItem;
  }

  async cancelJob(jobId: string, reason = 'Cancelled by operator'): Promise<JobItem> {
    return this.request(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reason }),
    });
  }

  async deleteJob(jobId: string): Promise<{ deleted: boolean; job_id: string }> {
    return this.request(`/api/jobs/${encodeURIComponent(jobId)}`, {
      method: 'DELETE',
    });
  }

  async getJobPlan(jobId: string): Promise<{ job_id: string; state: string; markdown: string }> {
    return this.request(`/api/jobs/${encodeURIComponent(jobId)}/plan`);
  }

  async approveOrRevisePlan(
    jobId: string,
    approved: boolean,
    action: 'approve' | 'revise_ux' | 'abort',
    feedback = ''
  ): Promise<JobItem> {
    return this.request(`/api/jobs/${encodeURIComponent(jobId)}/approve`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ approved, action, feedback }),
    });
  }

  async getJobTranscript(jobId: string): Promise<{ entries: TranscriptEntry[]; jsonl: string }> {
    return this.request(`/api/jobs/${encodeURIComponent(jobId)}/transcript`);
  }

  async acknowledgeOutboxPull(jobId: string, verifiedSha256: string): Promise<JobItem> {
    return this.request(`/api/jobs/${encodeURIComponent(jobId)}/ack-pull`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ verified_sha256: verifiedSha256 }),
    });
  }

  getArtifactDownloadUrl(jobId: string): string {
    const base = this.baseUrl.replace(/\/+$/, '');
    const tok = encodeURIComponent(this.bearerToken);
    return `${base}/api/jobs/${encodeURIComponent(jobId)}/artifact?kind=outbox&token=${tok}`;
  }

  async getSystemMetrics(): Promise<SystemSnapshot> {
    return this.request('/api/system/metrics');
  }

  async updateUxSettings(payload: {
    ux_auto_enabled?: boolean;
    ux_primary_provider?: 'stitch' | 'ux_pilot';
    plan_auto_approve?: boolean;
    active_account_id?: string;
  }): Promise<SystemSnapshot['ux_policy']> {
    return this.request('/api/ux/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
  }

  async getWifiNetworks(targetDeviceId?: string): Promise<{
    device_id: string;
    lan_priority: number;
    wifi_priorities: number[];
    tailscale_ip?: string;
    networks: WifiNetworkItem[];
  }> {
    const q = targetDeviceId ? `?target_device_id=${encodeURIComponent(targetDeviceId)}` : '';
    return this.request(`/api/network/wifi${q}`);
  }

  async switchWifiNetwork(payload: {
    ssid: string;
    password?: string;
    priority_slot?: number;
    target_device_id?: string;
  }): Promise<{ connected: boolean; ssid: string; priority?: number }> {
    return this.request('/api/network/wifi', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
  }

  async setPowerHold(
    enabled: boolean,
    reason = 'Hold Shutdown from Head Control UI',
    ttlMinutes = 720
  ): Promise<{ enabled: boolean; expires_at: string | null; safety_gates: PowerGatesStatus }> {
    return this.request('/api/power/hold', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled, reason, ttl_minutes: ttlMinutes }),
    });
  }

  async triggerShutdown(
    targetDeviceId?: string,
    force = false
  ): Promise<{ shutting_down: boolean; device_id?: string }> {
    return this.request('/api/power/shutdown', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ target_device_id: targetDeviceId || null, force }),
    });
  }

  openLiveWebSocket(onEvent: (event: string, data: Record<string, unknown>) => void): () => void {
    const wsBase = this.baseUrl.replace(/^http/i, 'ws').replace(/\/+$/, '');
    const url = `${wsBase}/ws/jobs?token=${encodeURIComponent(this.bearerToken)}`;
    let closed = false;
    let socket: WebSocket | null = null;

    try {
      socket = new WebSocket(url);
      socket.onmessage = (ev) => {
        try {
          const parsed = JSON.parse(String(ev.data)) as {
            event: string;
            data: Record<string, unknown>;
          };
          if (parsed && parsed.event) {
            onEvent(parsed.event, parsed.data || {});
          }
        } catch {
          // ignore malformed frames
        }
      };
    } catch {
      // fallback handled by periodic polling
    }

    return () => {
      closed = true;
      if (socket && (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING)) {
        socket.close();
      }
      void closed;
    };
  }
}

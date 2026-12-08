export type DeviceRole = 'HUB_AGENT' | 'LAPTOP_AGENT' | 'MAIN_DEVICE';
export type DeviceDbStatus = 'ONLINE' | 'BUSY' | 'OFFLINE' | 'MAINTENANCE' | 'SHUTTING_DOWN';
export type ThemeMode = 'auto' | 'light' | 'dark';

export type NavSection = 'queue' | 'devices' | 'remote' | 'plan' | 'system' | 'network' | 'power';

export interface DeviceItem {
  device_id: string;
  name: string;
  role: DeviceRole;
  os_type?: 'linux' | 'windows';
  tailscale_ip: string | null;
  remote_desktop_url?: string | null;
  remote_protocol?: 'novnc' | 'rdp' | 'rustdesk';
  remote_port?: number;
  rustdesk_id?: string | null;
  is_laptop: boolean;
  battery_pct: number | null;
  status: DeviceDbStatus;
  worker_state: string;
  last_heartbeat: string | null;
  active_job_id?: string | null;
  telemetry?: {
    cpu?: {
      model?: string;
      cores?: number;
      usage_pct?: number;
      load_1m?: number;
      load_avg?: number[];
      temperature_c?: number | null;
    };
    memory?: {
      ram_total_mb?: number;
      ram_used_mb?: number;
      ram_pct?: number;
      zram_total_mb?: number;
      zram_used_mb?: number;
      zram_pct?: number;
    };
    temperature_c?: number | null;
  };
  ux_session?: {
    overall_status?: string;
    stitch?: string;
    ux_pilot?: string;
    checked_at?: string | null;
  };
}

export interface PairingTokenResponse {
  pairing_token: string;
  intended_role: DeviceRole;
  device_label: string;
  ttl_seconds: number;
  expires_at: string;
  hub_url: string;
  qr_payload: {
    platform: string;
    hub_url: string;
    pairing_token: string;
    intended_role: DeviceRole;
    device_label: string;
    expires_at: string;
  };
  qr_payload_string: string;
  setup_commands: {
    linux_provisioning: string;
    windows_provisioning?: string;
    daemon_direct: string;
  };
}

export interface JobItem {
  job_id: string;
  project_name: string;
  job_type?: 'new_project' | 'handoff';
  source_conversation_id?: string | null;
  submitted_by_device_id: string | null;
  target_device_id: string | null;
  stack: 'auto' | 'nodejs' | 'python' | 'flutter';
  package_manager: 'auto' | 'npm' | 'pnpm' | 'pip' | 'uv' | 'dart' | 'flutter';
  state:
    | 'QUEUED'
    | 'UNPACKING'
    | 'UX_DESIGNING'
    | 'WAITING_PLAN_APPROVAL'
    | 'CODING'
    | 'TESTING'
    | 'PACKING'
    | 'READY_FOR_PULL'
    | 'DONE'
    | 'CANCELLED'
    | 'FAILED_INTEGRITY_HALT'
    | 'SESSION_EXPIRED';
  requires_ux_design: boolean;
  inbox_sha256: string | null;
  outbox_archive_path: string | null;
  outbox_sha256: string | null;
  plan_summary: string | null;
  plan_approved_at: string | null;
  error_code: string | null;
  error_message: string | null;
  created_at: string;
  updated_at: string;
  manifest?: Record<string, unknown>;
}

export interface TranscriptEntry {
  log_id: number;
  job_id: string;
  timestamp: string;
  state: string;
  level: string;
  event_type: string;
  message: string;
}

export interface OutboxArtifact {
  job_id: string;
  project_name: string;
  target_device_id: string | null;
  state: string;
  filename: string;
  sha256: string | null;
  size_bytes: number;
  updated_at: string;
}

export interface SwitchboardAccount {
  id: string;
  email: string;
  quota_pct: number;
  active: boolean;
}

export interface SafetyGateItem {
  id: string;
  short: string;
  label: string;
  clean: boolean;
  detail: string;
}

export interface PowerGatesStatus {
  schedule_window: string;
  in_active_window: boolean;
  power_hold: boolean;
  clean_count: number;
  total_gates: number;
  all_clean: boolean;
  gates: SafetyGateItem[];
  evaluated_at: string;
}

export interface SystemSnapshot {
  hub: {
    device_id: string;
    name: string;
    tailscale_ip: string;
    cpu: {
      model: string;
      cores: number;
      usage_pct: number;
      load_avg: number[];
      temperature_c: number | null;
    };
    memory: {
      ram_total_mb: number;
      ram_used_mb: number;
      ram_pct: number;
      zram_total_mb: number;
      zram_used_mb: number;
      zram_pct: number;
    };
    storage: {
      ssd_workspaces: {
        total_gb: number;
        used_gb: number;
        free_gb: number;
        used_pct: number;
      };
      personal_vault: {
        path: string;
        mode: 'hdd_mounted' | 'ssd_fallback_loopback';
        badge_label: string;
        hdd_mounted: boolean;
        mount_source: string;
        total_gb: number;
        used_gb: number;
        free_gb: number;
        used_pct: number;
      };
    };
    ux_session: {
      overall_status: string;
      stitch: string;
      ux_pilot: string;
      checked_at: string | null;
    };
  };
  nodes: DeviceItem[];
  ux_policy: {
    ux_auto_enabled: boolean;
    ux_primary_provider: 'stitch' | 'ux_pilot';
    plan_auto_approve: boolean;
    switchboard_accounts: SwitchboardAccount[];
  };
  ux_sessions: Array<{
    session_id: string;
    device_id: string;
    provider: string;
    status: string;
    last_verified_at: string | null;
    details_json: string;
  }>;
  power: PowerGatesStatus;
  timestamp: string;
}

export interface RemoteSessionInfo {
  device_id: string;
  device_name: string;
  os_type: 'linux' | 'windows';
  tailscale_ip: string | null;
  remote_protocol: 'novnc' | 'rdp' | 'rustdesk';
  remote_port: number;
  remote_desktop_url: string | null;
  hub_proxy_ws_path: string;
  session_token: string;
  ttl_seconds: number;
  expires_at: string;
  rdp_address: string | null;
  rustdesk_id: string | null;
}

export interface WifiNetworkItem {
  in_use: boolean;
  ssid: string;
  signal: number;
  security: string;
  priority?: number;
}

export type ThemeMode = 'auto' | 'light' | 'dark';

export type MainTab =
  | 'my-drive'
  | 'shared'
  | 'photos'
  | 'recent'
  | 'trash'
  | 'nodes';

export interface FamilyUser {
  user_id: string;
  username: string;
  display_name: string;
  initials: string;
  role: 'owner' | 'editor' | 'viewer';
  device_hint: string;
}

export interface DriveItem {
  item_id: string;
  parent_id: string | null;
  name: string;
  item_type: 'folder' | 'photo' | 'video' | 'doc' | 'archive' | 'other';
  mime_type: string;
  rel_path: string;
  size_bytes: number;
  sha256: string;
  owner_user_id: string;
  owner_name: string;
  node_id: string;
  is_shared: number;
  is_starred: number;
  is_trashed: number;
  trashed_at: string | null;
  album_name: string;
  media_badge: string;
  created_at: string;
  updated_at: string;
  child_count?: number;
}

export interface BreadcrumbItem {
  item_id: string;
  name: string;
}

export interface StorageNode {
  node_id: string;
  node_name: string;
  os_type: 'linux' | 'windows' | 'android';
  platform_label: string;
  role_badge: string;
  storage_tier: 'primary_hot' | 'secondary_warm' | 'cold_archive' | 'client_only';
  node_kind: 'storage_node' | 'family_client';
  can_accept_migration: number;
  is_laptop: number;
  status: 'ONLINE' | 'OFFLINE' | 'SYNCING';
  drive_base_url: string;
  storage_root: string;
  ip_address: string;
  total_bytes: number;
  used_bytes: number;
  free_bytes: number;
  battery_pct: number | null;
  subtitle: string;
  footer_status: string;
  last_seen: string;
}

export interface SharedPermission {
  user_id: string;
  permission: 'owner' | 'editor' | 'viewer';
  display_name: string;
  initials: string;
  device_hint: string;
}

export interface BackupRule {
  rule_key: string;
  title: string;
  description: string;
  enabled: number;
  native_only: number;
  updated_at: string;
}

export interface MigrationJob {
  migration_id: string;
  source_node_id: string;
  target_node_id: string;
  mode: 'copy' | 'move';
  state: 'QUEUED' | 'TRANSFERRING' | 'VERIFYING_SHA256' | 'COMPLETED' | 'FAILED' | 'CANCELLED';
  total_files: number;
  files_completed: number;
  total_bytes: number;
  bytes_transferred: number;
  sha256_verified: boolean;
  started_at: string;
  updated_at: string;
  completed_at: string | null;
  error: string;
}

export interface UploadProgressState {
  filename: string;
  percent: number;
  speedMbps: number;
  sha256?: string;
}

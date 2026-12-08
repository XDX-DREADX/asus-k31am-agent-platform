import type {
  BackupRule,
  BreadcrumbItem,
  DriveItem,
  FamilyUser,
  MigrationJob,
  SharedPermission,
  StorageNode,
} from './types';

const TOKEN_KEY = 'prakosodrive-auth-token';
const HUB_URL_KEY = 'prakosodrive-hub-url';

export function getSavedToken(): string {
  return localStorage.getItem(TOKEN_KEY) || '';
}

export function saveToken(token: string): void {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

export function getSavedHubUrl(): string {
  return (localStorage.getItem(HUB_URL_KEY) || '').replace(/\/+$/, '');
}

export function saveHubUrl(url: string): void {
  const clean = url.trim().replace(/\/+$/, '');
  if (clean) localStorage.setItem(HUB_URL_KEY, clean);
  else localStorage.removeItem(HUB_URL_KEY);
}

function apiUrl(path: string): string {
  const base = getSavedHubUrl();
  return `${base}${path}`;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers || {});
  const tok = getSavedToken();
  if (tok) {
    headers.set('Authorization', `Bearer ${tok}`);
  }
  if (init.body && !(init.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }
  const resp = await fetch(apiUrl(path), { ...init, headers });
  if (!resp.ok) {
    let msg = `HTTP ${resp.status}`;
    try {
      const err = await resp.json();
      if (err?.detail) msg = String(err.detail);
    } catch {
      // ignore
    }
    throw new Error(msg);
  }
  return resp.json() as Promise<T>;
}

export const driveApi = {
  async login(username: string, password: string): Promise<{ access_token: string; user: FamilyUser }> {
    const res = await request<{ access_token: string; user: FamilyUser }>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ username, password }),
    });
    saveToken(res.access_token);
    return res;
  },

  async switchUser(userId: string): Promise<{ access_token: string; user: FamilyUser }> {
    const res = await request<{ access_token: string; user: FamilyUser }>('/api/auth/switch', {
      method: 'POST',
      body: JSON.stringify({ user_id: userId }),
    });
    saveToken(res.access_token);
    return res;
  },

  async logout(): Promise<void> {
    try {
      await request('/api/auth/logout', { method: 'POST' });
    } finally {
      saveToken('');
    }
  },

  async me(): Promise<{ user: FamilyUser }> {
    return request('/api/auth/me');
  },

  async listMembers(): Promise<FamilyUser[]> {
    const res = await request<{ members: FamilyUser[] }>('/api/family/members');
    return res.members;
  },

  async inviteMember(payload: {
    username: string;
    display_name: string;
    role: 'owner' | 'editor' | 'viewer';
    device_hint: string;
  }): Promise<FamilyUser> {
    const res = await request<{ member: FamilyUser }>('/api/family/members', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
    return res.member;
  },

  async listItems(params: {
    tab: string;
    parentId?: string | null;
    itemType?: string;
    search?: string;
    sortBy?: string;
    nodeId?: string | null;
  }): Promise<{ items: DriveItem[]; breadcrumbs: BreadcrumbItem[] }> {
    const q = new URLSearchParams();
    q.set('tab', params.tab);
    if (params.parentId) q.set('parent_id', params.parentId);
    if (params.itemType && params.itemType !== 'all') q.set('item_type', params.itemType);
    if (params.search) q.set('search', params.search);
    if (params.sortBy) q.set('sort_by', params.sortBy);
    if (params.nodeId) q.set('node_id', params.nodeId);
    return request(`/api/drive/items?${q.toString()}`);
  },

  async createFolder(payload: {
    name: string;
    parent_id?: string | null;
    is_shared?: boolean;
    target_node_id?: string;
  }): Promise<DriveItem> {
    const res = await request<{ item: DriveItem }>('/api/drive/folders', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
    return res.item;
  },

  uploadFileWithProgress(
    file: File,
    opts: {
      parentId?: string | null;
      relativePath?: string;
      targetNodeId: string;
      expectedSha256?: string;
      isShared?: boolean;
      onProgress?: (percent: number, speedMbps: number) => void;
    },
  ): Promise<{ item: DriveItem; sha256: string; size_bytes: number; verified: boolean }> {
    return new Promise((resolve, reject) => {
      const form = new FormData();
      form.append('file', file, file.name);
      if (opts.relativePath) form.append('relative_path', opts.relativePath);
      if (opts.parentId) form.append('parent_id', opts.parentId);
      form.append('target_node_id', opts.targetNodeId);
      if (opts.expectedSha256) form.append('expected_sha256', opts.expectedSha256);
      form.append('is_shared', String(Boolean(opts.isShared)));

      const xhr = new XMLHttpRequest();
      const startedAt = performance.now();
      xhr.open('POST', apiUrl('/api/drive/files/upload'));
      const tok = getSavedToken();
      if (tok) xhr.setRequestHeader('Authorization', `Bearer ${tok}`);

      xhr.upload.onprogress = (ev) => {
        if (!ev.lengthComputable || !opts.onProgress) return;
        const pct = Math.min(99, Math.round((ev.loaded / ev.total) * 100));
        const sec = Math.max(0.1, (performance.now() - startedAt) / 1000);
        const mbps = Number(((ev.loaded / (1024 * 1024)) / sec).toFixed(1));
        opts.onProgress(pct, mbps);
      };

      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) {
          try {
            opts.onProgress?.(100, 0);
            resolve(JSON.parse(xhr.responseText));
          } catch {
            reject(new Error('Respons server tidak valid.'));
          }
        } else {
          let detail = `HTTP ${xhr.status}`;
          try {
            detail = JSON.parse(xhr.responseText)?.detail || detail;
          } catch {
            // ignore
          }
          reject(new Error(detail));
        }
      };

      xhr.onerror = () => reject(new Error('Koneksi upload ke PrakosoDrive terputus.'));
      xhr.send(form);
    });
  },

  async verifyUploadManifest(payload: {
    parent_id?: string | null;
    is_shared?: boolean;
    entries: Array<{ relative_path: string; sha256: string; size_bytes: number }>;
  }): Promise<{
    all_verified: boolean;
    total_entries: number;
    verified_count: number;
    safe_to_delete_local_source: boolean;
  }> {
    return request('/api/drive/uploads/verify-manifest', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  getContentUrl(itemId: string, download = false): string {
    const tok = encodeURIComponent(getSavedToken());
    const dl = download ? '&download=true' : '';
    return apiUrl(`/api/drive/items/${encodeURIComponent(itemId)}/content?token=${tok}${dl}`);
  },

  async renameItem(itemId: string, name: string): Promise<DriveItem> {
    const res = await request<{ item: DriveItem }>(`/api/drive/items/${encodeURIComponent(itemId)}`, {
      method: 'PATCH',
      body: JSON.stringify({ name }),
    });
    return res.item;
  },

  async trashItem(itemId: string): Promise<DriveItem> {
    const res = await request<{ item: DriveItem }>(`/api/drive/items/${encodeURIComponent(itemId)}/trash`, {
      method: 'POST',
    });
    return res.item;
  },

  async restoreItem(itemId: string): Promise<DriveItem> {
    const res = await request<{ item: DriveItem }>(`/api/drive/items/${encodeURIComponent(itemId)}/restore`, {
      method: 'POST',
    });
    return res.item;
  },

  async deletePermanent(itemId: string): Promise<void> {
    await request(`/api/drive/items/${encodeURIComponent(itemId)}`, { method: 'DELETE' });
  },

  async getFolderPermissions(folderId: string): Promise<SharedPermission[]> {
    const res = await request<{ permissions: SharedPermission[] }>(
      `/api/drive/shared/${encodeURIComponent(folderId)}/permissions`,
    );
    return res.permissions;
  },

  async updateFolderPermissions(
    folderId: string,
    permissions: Array<{ user_id: string; permission: 'owner' | 'editor' | 'viewer' }>,
  ): Promise<SharedPermission[]> {
    const res = await request<{ permissions: SharedPermission[] }>(
      `/api/drive/shared/${encodeURIComponent(folderId)}/permissions`,
      {
        method: 'PUT',
        body: JSON.stringify({ permissions }),
      },
    );
    return res.permissions;
  },

  async listNodes(): Promise<StorageNode[]> {
    const res = await request<{ nodes: StorageNode[] }>('/api/drive/nodes');
    return res.nodes;
  },

  async generatePairingCode(assignedRole: 'cold' | 'client' | 'primary'): Promise<{
    pairing_code: string;
    expires_at: string;
  }> {
    return request('/api/drive/nodes/pairing-code', {
      method: 'POST',
      body: JSON.stringify({ assigned_role: assignedRole }),
    });
  },

  async listRules(): Promise<BackupRule[]> {
    const res = await request<{ rules: BackupRule[] }>('/api/drive/rules');
    return res.rules;
  },

  async toggleRule(ruleKey: string, enabled: boolean): Promise<BackupRule> {
    const res = await request<{ rule: BackupRule }>(`/api/drive/rules/${encodeURIComponent(ruleKey)}`, {
      method: 'PATCH',
      body: JSON.stringify({ enabled }),
    });
    return res.rule;
  },

  async startMigration(payload: {
    source_node_id: string;
    target_node_id: string;
    item_ids: string[];
    mode: 'copy' | 'move';
  }): Promise<MigrationJob> {
    const res = await request<{ migration: MigrationJob }>('/api/drive/migrations', {
      method: 'POST',
      body: JSON.stringify({
        ...payload,
        verify_sha256: true,
        delete_source_after_verify: payload.mode === 'move',
      }),
    });
    return res.migration;
  },
};

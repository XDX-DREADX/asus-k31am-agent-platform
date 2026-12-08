import React, { useEffect, useState } from 'react';
import { driveApi } from '../api';
import { formatBytes } from '../tauriBridge';
import type { DriveItem, FamilyUser, SharedPermission } from '../types';

interface SharedFamilyViewProps {
  folders: DriveItem[];
  members: FamilyUser[];
  isOwner: boolean;
  onOpenFolder: (folder: DriveItem) => void;
  onInviteMember: (payload: {
    username: string;
    display_name: string;
    role: 'owner' | 'editor' | 'viewer';
    device_hint: string;
  }) => Promise<void>;
}

export const SharedFamilyView: React.FC<SharedFamilyViewProps> = ({
  folders,
  members,
  isOwner,
  onOpenFolder,
  onInviteMember,
}) => {
  const [selectedFolderId, setSelectedFolderId] = useState(folders[0]?.item_id || '');
  const [permissions, setPermissions] = useState<SharedPermission[]>([]);
  const [inviteOpen, setInviteOpen] = useState(false);
  const [inviteName, setInviteName] = useState('');
  const [inviteUser, setInviteUser] = useState('');
  const [inviteRole, setInviteRole] = useState<'owner' | 'editor' | 'viewer'>('editor');

  const activeFolderId = selectedFolderId || folders[0]?.item_id || '';
  const activeFolder = folders.find((f) => f.item_id === activeFolderId);

  useEffect(() => {
    if (!activeFolderId) return;
    void driveApi
      .getFolderPermissions(activeFolderId)
      .then(setPermissions)
      .catch(() => setPermissions([]));
  }, [activeFolderId]);

  const handlePermissionChange = async (userId: string, nextRole: 'owner' | 'editor' | 'viewer') => {
    if (!activeFolderId || !isOwner) return;
    const nextList = permissions.map((p) =>
      p.user_id === userId ? { user_id: p.user_id, permission: nextRole } : { user_id: p.user_id, permission: p.permission },
    );
    const updated = await driveApi.updateFolderPermissions(activeFolderId, nextList);
    setPermissions(updated);
  };

  const handleRemovePerm = async (userId: string) => {
    if (!activeFolderId || !isOwner) return;
    const nextList = permissions
      .filter((p) => p.user_id !== userId)
      .map((p) => ({ user_id: p.user_id, permission: p.permission }));
    const updated = await driveApi.updateFolderPermissions(activeFolderId, nextList);
    setPermissions(updated);
  };

  const handleInviteSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!inviteName.trim() || !inviteUser.trim()) return;
    await onInviteMember({
      username: inviteUser.trim(),
      display_name: inviteName.trim(),
      role: inviteRole,
      device_hint: 'Family Device · Home Wi-Fi',
    });
    setInviteName('');
    setInviteUser('');
    setInviteOpen(false);
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h1 className="font-headline text-2xl font-bold text-light-on-surface dark:text-dark-on-surface">
            Shared Family Folders &amp; Permissions
          </h1>
          <p className="text-xs text-light-on-surface-variant dark:text-dark-on-surface-variant mt-0.5">
            {members.length} anggota keluarga terhubung · Enkripsi LAN &amp; Tailscale Mesh
          </p>
        </div>
        {isOwner && (
          <button
            type="button"
            onClick={() => setInviteOpen(true)}
            className="inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl bg-light-primary dark:bg-dark-primary text-light-on-primary dark:text-dark-on-primary text-sm font-semibold shadow-sm shrink-0"
          >
            <span className="material-symbols-outlined text-[20px]">person_add</span>
            <span>Invite Family Member</span>
          </button>
        )}
      </div>

      {/* Family Members Strip */}
      <section className="glass-panel rounded-2xl p-4 space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="font-headline text-sm font-bold">Family Members</h2>
          <span className="font-mono text-xs text-light-on-surface-variant dark:text-dark-on-surface-variant">
            {members.length} Active
          </span>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
          {members.map((m) => (
            <div
              key={m.user_id}
              className="flex items-center gap-3 p-3 rounded-xl bg-light-surface-container-low/75 dark:bg-dark-surface-container-high/55 border border-light-outline-variant/50 dark:border-dark-outline-variant/40"
            >
              <div className="w-9 h-9 rounded-full bg-light-primary dark:bg-dark-primary text-light-on-primary dark:text-dark-on-primary flex items-center justify-center text-xs font-bold shrink-0">
                {m.initials}
              </div>
              <div className="min-w-0">
                <p className="text-sm font-semibold truncate">{m.display_name}</p>
                <p className="text-[11px] text-light-on-surface-variant dark:text-dark-on-surface-variant capitalize truncate">
                  {m.role} · {m.device_hint}
                </p>
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* Shared Folders Grid */}
      <section className="space-y-3">
        <h2 className="font-headline text-base font-bold">Shared Folders</h2>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          {folders.map((folder) => {
            const active = folder.item_id === activeFolderId;
            return (
              <div
                key={folder.item_id}
                onClick={() => setSelectedFolderId(folder.item_id)}
                onDoubleClick={() => onOpenFolder(folder)}
                className={`glass-panel rounded-xl p-4 cursor-pointer transition-all flex flex-col justify-between gap-3 ${
                  active
                    ? 'ring-2 ring-light-primary dark:ring-dark-primary'
                    : 'hover:border-light-primary/50'
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="flex items-center gap-2.5 min-w-0">
                    <span className="material-symbols-outlined icon-filled text-[28px] text-type-folder">
                      folder_shared
                    </span>
                    <div className="min-w-0">
                      <h3 className="font-semibold text-sm truncate">{folder.name}</h3>
                      <p className="font-mono text-xs text-light-on-surface-variant dark:text-dark-on-surface-variant">
                        {folder.child_count ?? 0} items · {formatBytes(folder.size_bytes)}
                      </p>
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      onOpenFolder(folder);
                    }}
                    className="px-2 py-1 rounded-lg bg-light-primary-container/60 dark:bg-dark-primary-container/40 text-light-on-primary-container dark:text-dark-on-primary-container text-[11px] font-semibold shrink-0"
                  >
                    Buka
                  </button>
                </div>
                <div className="flex items-center justify-between text-xs text-light-on-surface-variant dark:text-dark-on-surface-variant pt-1">
                  <span>Owner: {folder.owner_name}</span>
                  <span className="font-mono">ASUS K31AM-J</span>
                </div>
              </div>
            );
          })}
        </div>
      </section>

      {/* Access Permissions Matrix */}
      {activeFolder && (
        <section className="glass-panel rounded-2xl p-4 sm:p-5 space-y-4">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 pb-3 border-b border-light-outline-variant/50 dark:border-dark-outline-variant/40">
            <div>
              <h2 className="font-headline text-base font-bold">
                Access Permissions · {activeFolder.name}
              </h2>
              <p className="text-xs text-light-on-surface-variant dark:text-dark-on-surface-variant">
                Atur siapa yang dapat mengunggah, mengunduh, atau memigrasi folder keluarga.
              </p>
            </div>
            <span className="font-mono text-xs text-light-success dark:text-dark-success">
              LAN &amp; Tailscale · Local Vault
            </span>
          </div>

          <div className="space-y-2.5">
            {permissions.map((perm) => (
              <div
                key={perm.user_id}
                className="flex flex-wrap items-center justify-between gap-3 p-3 rounded-xl bg-light-surface-container-low/70 dark:bg-dark-surface-container-high/50"
              >
                <div className="flex items-center gap-3">
                  <div className="w-9 h-9 rounded-full bg-light-primary dark:bg-dark-primary text-light-on-primary dark:text-dark-on-primary flex items-center justify-center text-xs font-bold">
                    {perm.initials}
                  </div>
                  <div>
                    <p className="text-sm font-semibold">{perm.display_name}</p>
                    <p className="text-xs text-light-on-surface-variant dark:text-dark-on-surface-variant">
                      {perm.device_hint}
                    </p>
                  </div>
                </div>

                {perm.permission === 'owner' ? (
                  <span className="px-3 py-1 rounded-full bg-light-primary-container/75 dark:bg-dark-primary-container/50 text-light-on-primary-container dark:text-dark-on-primary-container text-xs font-semibold">
                    Owner · Full Access
                  </span>
                ) : (
                  <div className="flex items-center gap-2">
                    <select
                      disabled={!isOwner}
                      value={perm.permission}
                      onChange={(e) =>
                        void handlePermissionChange(
                          perm.user_id,
                          e.target.value as 'owner' | 'editor' | 'viewer',
                        )
                      }
                      className="h-9 px-2.5 rounded-lg bg-light-background/85 dark:bg-dark-surface-container-high border border-light-outline-variant/70 dark:border-dark-outline-variant/60 text-xs font-medium"
                    >
                      <option value="editor">Editor · Upload &amp; Migrate</option>
                      <option value="viewer">Viewer · Read Only</option>
                    </select>
                    {isOwner && (
                      <button
                        type="button"
                        onClick={() => void handleRemovePerm(perm.user_id)}
                        className="px-2.5 py-1.5 rounded-lg text-xs font-semibold text-light-error dark:text-dark-error hover:bg-light-error-container/40"
                      >
                        Remove
                      </button>
                    )}
                  </div>
                )}
              </div>
            ))}
          </div>
        </section>
      )}

      {inviteOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-dark-background/50 backdrop-blur-sm">
          <form
            onSubmit={handleInviteSubmit}
            className="w-full max-w-sm glass-elevated rounded-2xl p-5 space-y-4"
          >
            <h3 className="font-headline text-base font-bold">Invite Family Member</h3>
            <input
              type="text"
              required
              value={inviteName}
              onChange={(e) => setInviteName(e.target.value)}
              placeholder="Nama Lengkap (mis. Dina Prakoso)"
              className="w-full h-10 px-3 rounded-lg bg-light-surface-container-low border border-light-outline-variant text-sm"
            />
            <input
              type="text"
              required
              value={inviteUser}
              onChange={(e) => setInviteUser(e.target.value)}
              placeholder="Username (mis. dina.prakoso)"
              className="w-full h-10 px-3 rounded-lg bg-light-surface-container-low border border-light-outline-variant text-sm"
            />
            <select
              value={inviteRole}
              onChange={(e) => setInviteRole(e.target.value as 'owner' | 'editor' | 'viewer')}
              className="w-full h-10 px-3 rounded-lg bg-light-surface-container-low border border-light-outline-variant text-sm"
            >
              <option value="editor">Editor · Upload &amp; Migrate</option>
              <option value="viewer">Viewer · Read Only</option>
              <option value="owner">Owner · Full Control</option>
            </select>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setInviteOpen(false)}
                className="px-3.5 py-2 rounded-lg border text-xs font-semibold"
              >
                Batal
              </button>
              <button
                type="submit"
                className="px-4 py-2 rounded-lg bg-light-primary text-light-on-primary text-xs font-semibold"
              >
                Tambah Anggota
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
};

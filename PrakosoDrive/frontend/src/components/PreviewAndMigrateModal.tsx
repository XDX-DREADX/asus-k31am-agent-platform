import React, { useState } from 'react';
import { driveApi } from '../api';
import { formatBytes } from '../tauriBridge';
import type { DriveItem, MigrationJob, StorageNode } from '../types';

interface PreviewAndMigrateModalProps {
  item: DriveItem | null;
  nodes: StorageNode[];
  canEdit: boolean;
  canDeletePermanent: boolean;
  initialShowMigrate?: boolean;
  onClose: () => void;
  onRename: (itemId: string, newName: string) => Promise<void>;
  onTrash: (itemId: string) => Promise<void>;
  onRestore: (itemId: string) => Promise<void>;
  onDeletePermanent: (itemId: string) => Promise<void>;
  onMigrate: (payload: {
    source_node_id: string;
    target_node_id: string;
    item_ids: string[];
    mode: 'copy' | 'move';
  }) => Promise<MigrationJob>;
}

export const PreviewAndMigrateModal: React.FC<PreviewAndMigrateModalProps> = ({
  item,
  nodes,
  canEdit,
  canDeletePermanent,
  initialShowMigrate = false,
  onClose,
  onRename,
  onTrash,
  onRestore,
  onDeletePermanent,
  onMigrate,
}) => {
  const [zoom, setZoom] = useState(100);
  const [showMigrate, setShowMigrate] = useState(initialShowMigrate);
  const [renaming, setRenaming] = useState(false);
  const [renameText, setRenameText] = useState(item?.name || '');
  const [migMode, setMigMode] = useState<'copy' | 'move'>('copy');
  const [migJob, setMigJob] = useState<MigrationJob | null>(null);
  const [busy, setBusy] = useState(false);
  const [errMsg, setErrMsg] = useState('');

  if (!item) return null;

  const eligibleTargets = nodes.filter(
    (n) => Boolean(n.can_accept_migration) && n.node_id !== item.node_id,
  );
  const [targetNodeId, setTargetNodeId] = useState(eligibleTargets[0]?.node_id || '');
  const resolvedTarget = targetNodeId || eligibleTargets[0]?.node_id || '';
  const sourceNode = nodes.find((n) => n.node_id === item.node_id);

  const handleStartMigrate = async () => {
    if (!resolvedTarget) return;
    setBusy(true);
    setErrMsg('');
    try {
      const res = await onMigrate({
        source_node_id: item.node_id,
        target_node_id: resolvedTarget,
        item_ids: [item.item_id],
        mode: migMode,
      });
      setMigJob(res);
    } catch (err) {
      setErrMsg(err instanceof Error ? err.message : 'Gagal menjalankan migrasi node.');
    } finally {
      setBusy(false);
    }
  };

  const handleRenameSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!renameText.trim()) return;
    setBusy(true);
    try {
      await onRename(item.item_id, renameText.trim());
      setRenaming(false);
    } finally {
      setBusy(false);
    }
  };

  const contentUrl = driveApi.getContentUrl(item.item_id, false);
  const downloadUrl = driveApi.getContentUrl(item.item_id, true);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-4 bg-dark-background/55 backdrop-blur-sm"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="w-full max-w-4xl glass-elevated backdrop-blur-2xl rounded-2xl overflow-hidden flex flex-col md:flex-row max-h-[90vh]">
        {/* Left: Preview Canvas */}
        <div className="flex-1 bg-light-surface-container-low/80 dark:bg-dark-background/60 flex flex-col justify-between p-4 sm:p-5 min-h-[280px]">
          <div className="flex items-center justify-between">
            <span className="px-2.5 py-1 rounded-full font-mono text-[11px] font-semibold bg-light-primary-container text-light-on-primary-container uppercase">
              {item.media_badge || item.item_type}
            </span>
            {item.item_type === 'photo' && (
              <div className="flex items-center gap-1 rounded-lg glass-panel px-1.5 py-1">
                <button
                  type="button"
                  onClick={() => setZoom((z) => Math.max(50, z - 25))}
                  className="w-7 h-7 flex items-center justify-center rounded hover:bg-light-surface-container-high/60"
                >
                  <span className="material-symbols-outlined text-[18px]">remove</span>
                </button>
                <span className="font-mono text-xs px-1.5">{zoom}%</span>
                <button
                  type="button"
                  onClick={() => setZoom((z) => Math.min(200, z + 25))}
                  className="w-7 h-7 flex items-center justify-center rounded hover:bg-light-surface-container-high/60"
                >
                  <span className="material-symbols-outlined text-[18px]">add</span>
                </button>
              </div>
            )}
          </div>

          <div className="flex-1 flex items-center justify-center overflow-hidden my-3">
            {item.item_type === 'photo' ? (
              <img
                src={contentUrl}
                alt={item.name}
                style={{ transform: `scale(${zoom / 100})` }}
                className="max-h-72 rounded-xl shadow-md object-contain transition-transform duration-150"
              />
            ) : item.mime_type === 'application/pdf' ? (
              <iframe
                title={item.name}
                src={contentUrl}
                className="w-full h-72 rounded-xl border border-light-outline-variant/60 dark:border-dark-outline-variant/60 bg-white"
              />
            ) : (
              <div className="flex flex-col items-center justify-center p-8 rounded-xl glass-panel text-center">
                <span className="material-symbols-outlined text-[56px] text-light-primary dark:text-dark-primary mb-2">
                  {item.item_type === 'video' ? 'movie' : 'description'}
                </span>
                <p className="text-sm font-semibold">{item.name}</p>
                <p className="font-mono text-xs text-light-on-surface-variant dark:text-dark-on-surface-variant mt-1">
                  {formatBytes(item.size_bytes)} · {item.mime_type}
                </p>
              </div>
            )}
          </div>

          {/* Integrity & Node Strip */}
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
            <div className="p-2.5 rounded-lg glass-panel">
              <span className="block text-[11px] text-light-on-surface-variant dark:text-dark-on-surface-variant">
                SHA-256 Checksum
              </span>
              <span className="block font-mono text-xs text-light-success dark:text-dark-success truncate">
                {item.sha256 ? `${item.sha256.slice(0, 12)}... Verified` : 'Directory'}
              </span>
            </div>
            <div className="p-2.5 rounded-lg glass-panel">
              <span className="block text-[11px] text-light-on-surface-variant dark:text-dark-on-surface-variant">
                Current Location
              </span>
              <span className="block font-mono text-xs truncate">
                {sourceNode?.node_name || item.node_id}
              </span>
            </div>
            <div className="p-2.5 rounded-lg glass-panel">
              <span className="block text-[11px] text-light-on-surface-variant dark:text-dark-on-surface-variant">
                Uploaded By
              </span>
              <span className="block text-xs font-medium truncate">{item.owner_name}</span>
            </div>
          </div>
        </div>

        {/* Right: Actions or Migrate to Device */}
        <div className="w-full md:w-88 lg:w-96 p-5 flex flex-col justify-between border-t md:border-t-0 md:border-l border-light-outline-variant/50 dark:border-dark-outline-variant/50 overflow-y-auto space-y-4">
          <div className="space-y-4">
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <h3 className="font-headline text-base font-bold break-all">{item.name}</h3>
                <p className="font-mono text-xs text-light-on-surface-variant dark:text-dark-on-surface-variant mt-0.5">
                  {formatBytes(item.size_bytes)} · {item.updated_at.slice(0, 10)}
                </p>
              </div>
              <button
                type="button"
                onClick={onClose}
                aria-label="Tutup pratinjau"
                className="w-8 h-8 rounded-full flex items-center justify-center shrink-0 hover:bg-light-surface-container-high/60 dark:hover:bg-dark-surface-container-high/60"
              >
                <span className="material-symbols-outlined text-[20px]">close</span>
              </button>
            </div>

            {showMigrate ? (
              <div className="space-y-3">
                <div className="flex items-center justify-between">
                  <span className="text-sm font-bold flex items-center gap-1.5">
                    <span className="material-symbols-outlined text-[20px] text-light-primary dark:text-dark-primary">
                      drive_file_move
                    </span>
                    Migrate to Device
                  </span>
                  <span className="px-2 py-0.5 rounded-full font-mono text-[11px] bg-light-primary-container text-light-on-primary-container">
                    SHA-256
                  </span>
                </div>

                <div className="p-2.5 rounded-lg bg-light-surface-container-low/80 dark:bg-dark-surface-container-high/60 flex items-center justify-between text-xs">
                  <span className="text-light-on-surface-variant dark:text-dark-on-surface-variant">Source Node</span>
                  <span className="font-mono font-semibold">{sourceNode?.node_name || item.node_id}</span>
                </div>

                <div>
                  <label className="block text-xs font-medium text-light-on-surface-variant dark:text-dark-on-surface-variant mb-1">
                    Destination Storage Node (Android Client dikecualikan)
                  </label>
                  <select
                    value={resolvedTarget}
                    onChange={(e) => setTargetNodeId(e.target.value)}
                    className="w-full h-10 px-2.5 rounded-lg bg-light-surface-container-low/85 dark:bg-dark-surface-container-high/80 border border-light-outline-variant/70 dark:border-dark-outline-variant/60 text-xs"
                  >
                    {eligibleTargets.map((n) => (
                      <option key={n.node_id} value={n.node_id}>
                        {n.node_name} · {n.role_badge} ({n.status} · {formatBytes(n.free_bytes)} free)
                      </option>
                    ))}
                  </select>
                </div>

                <div className="space-y-2">
                  <label
                    className={`p-2.5 rounded-lg border flex items-start gap-2.5 cursor-pointer ${
                      migMode === 'copy'
                        ? 'border-light-primary bg-light-primary-container/35 dark:bg-dark-primary-container/25'
                        : 'border-light-outline-variant/60'
                    }`}
                  >
                    <input
                      type="radio"
                      name="mig-mode"
                      checked={migMode === 'copy'}
                      onChange={() => setMigMode('copy')}
                    />
                    <span className="text-xs">
                      <strong className="block">Mirror Copy (Keep on both devices)</strong>
                      <span className="text-light-on-surface-variant dark:text-dark-on-surface-variant">
                        Recommended for cold-storage backups.
                      </span>
                    </span>
                  </label>

                  <label
                    className={`p-2.5 rounded-lg border flex items-start gap-2.5 cursor-pointer ${
                      migMode === 'move'
                        ? 'border-light-primary bg-light-primary-container/35 dark:bg-dark-primary-container/25'
                        : 'border-light-outline-variant/60'
                    }`}
                  >
                    <input
                      type="radio"
                      name="mig-mode"
                      checked={migMode === 'move'}
                      onChange={() => setMigMode('move')}
                    />
                    <span className="text-xs">
                      <strong className="block">Move &amp; Free Primary Space</strong>
                      <span className="text-light-on-surface-variant dark:text-dark-on-surface-variant">
                        Updates primary location only after SHA-256 passes.
                      </span>
                    </span>
                  </label>
                </div>

                {migJob && (
                  <div className="p-3 rounded-lg bg-light-surface-container-low/80 dark:bg-dark-surface-container-high/60 space-y-1.5">
                    <div className="flex items-center justify-between font-mono text-xs">
                      <span className="text-light-success dark:text-dark-success font-semibold">
                        {migJob.state} · SHA-256 {migJob.sha256_verified ? 'Verified' : 'Pending'}
                      </span>
                      <span>100%</span>
                    </div>
                    <div className="w-full h-1.5 rounded-full bg-light-surface-container-high overflow-hidden">
                      <div className="h-full bg-light-primary dark:bg-dark-primary w-full" />
                    </div>
                  </div>
                )}

                {errMsg && <p className="text-xs text-light-error dark:text-dark-error">{errMsg}</p>}

                <div className="flex items-center justify-end gap-2 pt-2">
                  <button
                    type="button"
                    onClick={() => setShowMigrate(false)}
                    className="px-3 py-2 rounded-lg border border-light-outline-variant/70 text-xs font-semibold"
                  >
                    Kembali
                  </button>
                  <button
                    type="button"
                    disabled={busy || !resolvedTarget || !canEdit}
                    onClick={() => void handleStartMigrate()}
                    className="px-4 py-2 rounded-lg bg-light-primary dark:bg-dark-primary text-light-on-primary dark:text-dark-on-primary text-xs font-semibold disabled:opacity-50"
                  >
                    {busy ? 'Migrating...' : 'Start Device Migration'}
                  </button>
                </div>
              </div>
            ) : (
              <div className="space-y-3">
                {renaming ? (
                  <form onSubmit={handleRenameSubmit} className="space-y-2">
                    <input
                      type="text"
                      value={renameText}
                      onChange={(e) => setRenameText(e.target.value)}
                      className="w-full h-9 px-3 rounded-lg bg-light-surface-container-low border border-light-outline-variant text-sm"
                    />
                    <div className="flex justify-end gap-2">
                      <button
                        type="button"
                        onClick={() => setRenaming(false)}
                        className="px-3 py-1.5 rounded-lg border text-xs"
                      >
                        Batal
                      </button>
                      <button
                        type="submit"
                        disabled={busy}
                        className="px-3 py-1.5 rounded-lg bg-light-primary text-light-on-primary text-xs font-semibold"
                      >
                        Simpan
                      </button>
                    </div>
                  </form>
                ) : (
                  <div className="grid grid-cols-2 gap-2">
                    {item.item_type !== 'folder' && (
                      <a
                        href={downloadUrl}
                        download={item.name}
                        className="flex items-center justify-center gap-1.5 py-2 px-3 rounded-lg bg-light-primary dark:bg-dark-primary text-light-on-primary dark:text-dark-on-primary text-xs font-semibold"
                      >
                        <span className="material-symbols-outlined text-[18px]">download</span>
                        <span>Download</span>
                      </a>
                    )}
                    {canEdit && (
                      <button
                        type="button"
                        onClick={() => {
                          setRenameText(item.name);
                          setRenaming(true);
                        }}
                        className="flex items-center justify-center gap-1.5 py-2 px-3 rounded-lg border border-light-outline-variant/70 text-xs font-semibold"
                      >
                        <span className="material-symbols-outlined text-[18px]">edit</span>
                        <span>Rename</span>
                      </button>
                    )}
                    {item.is_trashed ? (
                      <>
                        {canEdit && (
                          <button
                            type="button"
                            onClick={() => void onRestore(item.item_id).then(onClose)}
                            className="flex items-center justify-center gap-1.5 py-2 px-3 rounded-lg bg-light-success text-white text-xs font-semibold"
                          >
                            <span className="material-symbols-outlined text-[18px]">restore_from_trash</span>
                            <span>Restore</span>
                          </button>
                        )}
                        {canDeletePermanent && (
                          <button
                            type="button"
                            onClick={() => void onDeletePermanent(item.item_id).then(onClose)}
                            className="flex items-center justify-center gap-1.5 py-2 px-3 rounded-lg border border-light-error/40 text-light-error dark:text-dark-error text-xs font-semibold"
                          >
                            <span className="material-symbols-outlined text-[18px]">delete_forever</span>
                            <span>Delete Forever</span>
                          </button>
                        )}
                      </>
                    ) : (
                      canEdit && (
                        <button
                          type="button"
                          onClick={() => void onTrash(item.item_id).then(onClose)}
                          className="flex items-center justify-center gap-1.5 py-2 px-3 rounded-lg border border-light-error/40 text-light-error dark:text-dark-error text-xs font-semibold"
                        >
                          <span className="material-symbols-outlined text-[18px]">delete</span>
                          <span>Trash</span>
                        </button>
                      )
                    )}
                    {canEdit && item.item_type !== 'folder' && !item.is_trashed && (
                      <button
                        type="button"
                        onClick={() => setShowMigrate(true)}
                        className="col-span-2 flex items-center justify-center gap-1.5 py-2 px-3 rounded-lg border border-light-primary/30 bg-light-primary-container/40 dark:bg-dark-primary-container/30 text-light-primary dark:text-dark-primary text-xs font-semibold"
                      >
                        <span className="material-symbols-outlined text-[18px]">drive_file_move</span>
                        <span>Migrate to Device...</span>
                      </button>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

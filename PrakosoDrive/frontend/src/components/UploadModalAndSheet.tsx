import React, { useRef, useState } from 'react';
import { formatBytes, isTauriNativeApp } from '../tauriBridge';
import type { StorageNode } from '../types';

interface UploadModalAndSheetProps {
  open: boolean;
  nodes: StorageNode[];
  selectedNodeId: string;
  onSelectNode: (nodeId: string) => void;
  onClose: () => void;
  onUploadFiles: (files: FileList, verifiedMove: boolean) => Promise<void>;
  onCreateFolder: (folderName: string) => Promise<void>;
}

export const UploadModalAndSheet: React.FC<UploadModalAndSheetProps> = ({
  open,
  nodes,
  selectedNodeId,
  onSelectNode,
  onClose,
  onUploadFiles,
  onCreateFolder,
}) => {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const folderInputRef = useRef<HTMLInputElement | null>(null);
  const [creatingFolder, setCreatingFolder] = useState(false);
  const [newFolderName, setNewFolderName] = useState('');
  const [verifiedMove, setVerifiedMove] = useState(false);

  const isNative = isTauriNativeApp();
  const eligibleStorageNodes = nodes.filter((n) => Boolean(n.can_accept_migration));

  if (!open) return null;

  const handleFolderCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = newFolderName.trim();
    if (!cleaned) return;
    await onCreateFolder(cleaned);
    setNewFolderName('');
    setCreatingFolder(false);
    onClose();
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-end sm:items-center justify-center p-0 sm:p-4 bg-dark-background/45 backdrop-blur-xs"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="w-full max-w-md glass-elevated backdrop-blur-2xl rounded-t-3xl sm:rounded-2xl p-5 sm:p-6 space-y-4">
        <div className="w-10 h-1 rounded-full bg-light-outline-variant dark:bg-dark-outline-variant mx-auto sm:hidden" />

        <div className="flex items-center justify-between">
          <h2 className="font-headline text-lg font-bold text-light-on-surface dark:text-dark-on-surface">
            Upload to PrakosoDrive
          </h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Tutup panel upload"
            className="w-8 h-8 rounded-full flex items-center justify-center text-light-on-surface-variant dark:text-dark-on-surface-variant hover:bg-light-surface-container-high/60 dark:hover:bg-dark-surface-container-high/60"
          >
            <span className="material-symbols-outlined text-[20px]">close</span>
          </button>
        </div>

        {/* Target Storage Node (Android .apk Family Client excluded) */}
        <div className="flex flex-col gap-1.5">
          <label
            htmlFor="upload-target-node"
            className="text-xs font-semibold text-light-on-surface-variant dark:text-dark-on-surface-variant"
          >
            Target Storage Node
          </label>
          <select
            id="upload-target-node"
            value={selectedNodeId}
            onChange={(e) => onSelectNode(e.target.value)}
            className="w-full h-10 px-3 rounded-xl bg-light-surface-container-low/85 dark:bg-dark-surface-container-high/80 border border-light-outline-variant/70 dark:border-dark-outline-variant/60 text-sm text-light-on-surface dark:text-dark-on-surface"
          >
            {eligibleStorageNodes.map((node) => (
              <option key={node.node_id} value={node.node_id}>
                {node.node_name} · {node.role_badge} ({node.status} · {formatBytes(node.free_bytes)} free)
              </option>
            ))}
          </select>
        </div>

        {creatingFolder ? (
          <form onSubmit={handleFolderCreate} className="space-y-3">
            <input
              type="text"
              autoFocus
              required
              value={newFolderName}
              onChange={(e) => setNewFolderName(e.target.value)}
              placeholder="Nama folder baru..."
              className="w-full h-10 px-3 rounded-xl bg-light-surface-container-low/85 dark:bg-dark-surface-container-high/80 border border-light-outline-variant/70 dark:border-dark-outline-variant/60 text-sm"
            />
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setCreatingFolder(false)}
                className="px-3.5 py-2 rounded-lg border border-light-outline-variant/70 text-xs font-semibold"
              >
                Batal
              </button>
              <button
                type="submit"
                className="px-4 py-2 rounded-lg bg-light-primary dark:bg-dark-primary text-light-on-primary dark:text-dark-on-primary text-xs font-semibold"
              >
                Buat Folder
              </button>
            </div>
          </form>
        ) : (
          <div className="space-y-2.5">
            <input
              ref={fileInputRef}
              type="file"
              multiple
              className="hidden"
              onChange={(e) => {
                if (e.target.files && e.target.files.length > 0) {
                  void onUploadFiles(e.target.files, isNative && verifiedMove).then(onClose);
                }
              }}
            />
            <input
              ref={folderInputRef}
              type="file"
              multiple
              {...({ webkitdirectory: '', directory: '' } as Record<string, string>)}
              className="hidden"
              onChange={(e) => {
                if (e.target.files && e.target.files.length > 0) {
                  void onUploadFiles(e.target.files, isNative && verifiedMove).then(onClose);
                }
              }}
            />

            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              className="w-full flex items-center justify-between p-3.5 rounded-xl bg-light-primary dark:bg-dark-primary text-light-on-primary dark:text-dark-on-primary shadow-sm hover:opacity-95 transition-all text-left"
            >
              <span className="flex items-center gap-3">
                <span className="material-symbols-outlined text-[22px]">upload_file</span>
                <span>
                  <span className="block text-sm font-semibold">Upload Files (Any Type)</span>
                  <span className="block text-xs opacity-85">Photos, videos, PDFs, or documents</span>
                </span>
              </span>
              <span className="material-symbols-outlined text-[18px]">chevron_right</span>
            </button>

            <button
              type="button"
              onClick={() => folderInputRef.current?.click()}
              className="w-full flex items-center justify-between p-3.5 rounded-xl bg-light-surface-container-low/80 dark:bg-dark-surface-container-high/65 border border-light-outline-variant/60 dark:border-dark-outline-variant/50 hover:bg-light-surface-container dark:hover:bg-dark-surface-container-high transition-all text-left"
            >
              <span className="flex items-center gap-3">
                <span className="material-symbols-outlined text-[22px] text-type-folder">drive_folder_upload</span>
                <span>
                  <span className="block text-sm font-semibold">Upload Folder</span>
                  <span className="block text-xs text-light-on-surface-variant dark:text-dark-on-surface-variant">
                    Preserve entire directory structure
                  </span>
                </span>
              </span>
              <span className="material-symbols-outlined text-[18px]">chevron_right</span>
            </button>

            <button
              type="button"
              onClick={() => setCreatingFolder(true)}
              className="w-full flex items-center justify-between p-3.5 rounded-xl bg-light-surface-container-low/80 dark:bg-dark-surface-container-high/65 border border-light-outline-variant/60 dark:border-dark-outline-variant/50 hover:bg-light-surface-container dark:hover:bg-dark-surface-container-high transition-all text-left"
            >
              <span className="flex items-center gap-3">
                <span className="material-symbols-outlined text-[22px] text-light-primary dark:text-dark-primary">
                  create_new_folder
                </span>
                <span>
                  <span className="block text-sm font-semibold">Create New Folder</span>
                  <span className="block text-xs text-light-on-surface-variant dark:text-dark-on-surface-variant">
                    Organize your files in a new space
                  </span>
                </span>
              </span>
              <span className="material-symbols-outlined text-[18px]">chevron_right</span>
            </button>
          </div>
        )}

        {/* Verified Move Toggle — Default OFF; enabled ONLY on Tauri .exe & .apk */}
        <div
          className={`p-3.5 rounded-xl border flex items-start justify-between gap-3 ${
            isNative
              ? 'bg-amber-500/10 border-amber-500/40'
              : 'bg-light-surface-container-low/75 dark:bg-dark-surface-container-high/55 border-light-outline-variant/60 dark:border-dark-outline-variant/50 opacity-80'
          }`}
        >
          <div className="space-y-1">
            <div className="flex items-center gap-2 flex-wrap">
              <span className="text-xs font-semibold text-light-on-surface dark:text-dark-on-surface">
                Delete original file/folder after verified upload (SHA-256)
              </span>
              <span className="px-2 py-0.5 rounded-full text-[10px] font-mono font-semibold bg-light-error-container text-light-on-error-container">
                Verified Move · SHA-256
              </span>
            </div>
            <p className="text-[11px] text-light-on-surface-variant dark:text-dark-on-surface-variant">
              {isNative
                ? 'Default OFF. Menghapus file lokal hanya setelah verifikasi SHA-256 di Primary Hub berhasil.'
                : 'Dinonaktifkan di Web Browser: penghapusan file lokal otomatis hanya tersedia pada aplikasi Tauri (.exe & .apk).'}
            </p>
          </div>

          <button
            type="button"
            role="switch"
            aria-checked={isNative && verifiedMove}
            disabled={!isNative}
            onClick={() => {
              if (isNative) setVerifiedMove((v) => !v);
            }}
            aria-label="Delete original file/folder after verified upload (SHA-256)"
            className={`relative inline-flex h-6 w-11 shrink-0 rounded-full p-0.5 transition-colors ${
              !isNative
                ? 'cursor-not-allowed bg-light-surface-container-high dark:bg-dark-surface-container-high'
                : verifiedMove
                ? 'cursor-pointer bg-amber-600'
                : 'cursor-pointer bg-light-surface-container-high dark:bg-dark-surface-container-high'
            }`}
          >
            <span
              className={`pointer-events-none inline-block h-5 w-5 rounded-full bg-white shadow-sm transition-transform ${
                isNative && verifiedMove ? 'translate-x-5' : 'translate-x-0'
              }`}
            />
          </button>
        </div>
      </div>
    </div>
  );
};

import React, { useCallback, useEffect, useState } from 'react';
import { driveApi, getSavedToken } from './api';
import { AuthModal } from './components/AuthModal';
import { GlassBackdrop } from './components/GlassBackdrop';
import { PhotosMemoriesView } from './components/PhotosMemoriesView';
import { PreviewAndMigrateModal } from './components/PreviewAndMigrateModal';
import { SharedFamilyView } from './components/SharedFamilyView';
import { StorageNodesView } from './components/StorageNodesView';
import { UploadModalAndSheet } from './components/UploadModalAndSheet';
import { computeFileSha256, deleteVerifiedLocalSource, formatBytes, isTauriNativeApp } from './tauriBridge';
import type {
  BackupRule,
  BreadcrumbItem,
  DriveItem,
  FamilyUser,
  MainTab,
  StorageNode,
  ThemeMode,
  UploadProgressState,
} from './types';

const THEME_STORAGE_KEY = 'prakosodrive-theme';

const NAV_ITEMS: Array<{ id: MainTab; label: string; shortLabel: string; icon: string }> = [
  { id: 'my-drive', label: 'My Drive', shortLabel: 'My Drive', icon: 'folder' },
  { id: 'shared', label: 'Shared Family', shortLabel: 'Shared', icon: 'group' },
  { id: 'photos', label: 'Photos & Videos', shortLabel: 'Photos', icon: 'photo_library' },
  { id: 'recent', label: 'Recent', shortLabel: 'Recent', icon: 'schedule' },
  { id: 'trash', label: 'Trash', shortLabel: 'Trash', icon: 'delete' },
];

export function App(): React.ReactElement {
  const [themeMode, setThemeMode] = useState<ThemeMode>(() => {
    const saved = localStorage.getItem(THEME_STORAGE_KEY);
    if (saved === 'auto' || saved === 'light' || saved === 'dark') return saved;
    return 'auto';
  });

  const [currentUser, setCurrentUser] = useState<FamilyUser | null>(null);
  const [members, setMembers] = useState<FamilyUser[]>([]);
  const [authModalOpen, setAuthModalOpen] = useState(false);

  const [activeTab, setActiveTab] = useState<MainTab>('my-drive');
  const [parentId, setParentId] = useState<string | null>(null);
  const [breadcrumbs, setBreadcrumbs] = useState<BreadcrumbItem[]>([]);
  const [typeFilter, setTypeFilter] = useState<'all' | 'photo' | 'video' | 'doc'>('all');
  const [sortBy, setSortBy] = useState<'name' | 'date' | 'size'>('name');
  const [searchQuery, setSearchQuery] = useState('');
  const [isGridView, setIsGridView] = useState(true);

  const [items, setItems] = useState<DriveItem[]>([]);
  const [nodes, setNodes] = useState<StorageNode[]>([]);
  const [rules, setRules] = useState<BackupRule[]>([]);
  const [selectedNodeId, setSelectedNodeId] = useState('hub-k31am-primary');
  const [filterNodeId, setFilterNodeId] = useState<string | null>(null);

  const [uploadOpen, setUploadOpen] = useState(false);
  const [previewItem, setPreviewItem] = useState<DriveItem | null>(null);
  const [previewOpenMigrate, setPreviewOpenMigrate] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<UploadProgressState | null>(null);
  const [toastMsg, setToastMsg] = useState('');
  const [refreshing, setRefreshing] = useState(false);

  const showToast = useCallback((msg: string) => {
    setToastMsg(msg);
    window.setTimeout(() => setToastMsg(''), 2800);
  }, []);

  // 3-State Theme (Auto / Light / Dark) with real-time OS listener
  useEffect(() => {
    const root = document.documentElement;
    const mq = window.matchMedia('(prefers-color-scheme: dark)');

    const apply = () => {
      const isDark = themeMode === 'dark' || (themeMode === 'auto' && mq.matches);
      root.classList.toggle('dark', isDark);
      root.classList.toggle('light', !isDark);
    };

    apply();
    localStorage.setItem(THEME_STORAGE_KEY, themeMode);

    const onSystemChange = () => {
      if (themeMode === 'auto') apply();
    };
    mq.addEventListener('change', onSystemChange);
    return () => mq.removeEventListener('change', onSystemChange);
  }, [themeMode]);

  const cycleTheme = () => {
    setThemeMode((prev) => (prev === 'auto' ? 'light' : prev === 'light' ? 'dark' : 'auto'));
  };

  const loadWorkspaceData = useCallback(async () => {
    if (!getSavedToken()) return;
    const [itemsRes, nodesRes, rulesRes, membersRes] = await Promise.all([
      driveApi.listItems({
        tab: activeTab === 'nodes' ? 'my-drive' : activeTab,
        parentId,
        itemType: typeFilter,
        search: searchQuery,
        sortBy,
        nodeId: filterNodeId,
      }),
      driveApi.listNodes(),
      driveApi.listRules(),
      driveApi.listMembers(),
    ]);
    setItems(itemsRes.items);
    setBreadcrumbs(itemsRes.breadcrumbs);
    setNodes(nodesRes);
    setRules(rulesRes);
    setMembers(membersRes);
  }, [activeTab, parentId, typeFilter, searchQuery, sortBy, filterNodeId]);

  // Initial session check
  useEffect(() => {
    const bootstrap = async () => {
      if (getSavedToken()) {
        try {
          const res = await driveApi.me();
          setCurrentUser(res.user);
          return;
        } catch {
          // token expired
        }
      }
      setAuthModalOpen(true);
    };
    void bootstrap();
  }, []);

  useEffect(() => {
    if (currentUser) {
      void loadWorkspaceData().catch((err) => {
        showToast(err instanceof Error ? err.message : 'Gagal memuat data PrakosoDrive.');
      });
    }
  }, [currentUser, loadWorkspaceData, showToast]);

  const handleRefresh = async () => {
    setRefreshing(true);
    try {
      await loadWorkspaceData();
      showToast('Data PrakosoDrive disegarkan');
    } finally {
      window.setTimeout(() => setRefreshing(false), 300);
    }
  };

  const handleLogin = async (username: string, password: string) => {
    const res = await driveApi.login(username, password);
    setCurrentUser(res.user);
    showToast(`Selamat datang, ${res.user.display_name}`);
  };

  const handleSwitchUser = async (userId: string) => {
    const res = await driveApi.switchUser(userId);
    setCurrentUser(res.user);
    showToast(`Beralih ke akun ${res.user.display_name}`);
  };

  const handleLogout = async () => {
    await driveApi.logout();
    setCurrentUser(null);
    setItems([]);
    setAuthModalOpen(true);
  };

  const handleUploadFiles = async (files: FileList, verifiedMove: boolean) => {
    const targetNode = nodes.find((n) => n.node_id === selectedNodeId && n.can_accept_migration)
      ? selectedNodeId
      : 'hub-k31am-primary';

    const manifestEntries: Array<{ relative_path: string; sha256: string; size_bytes: number; localPath: string }> = [];
    for (const file of Array.from(files)) {
      const sha256 = await computeFileSha256(file);
      const relPath = (file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name;
      setUploadProgress({ filename: file.name, percent: 5, speedMbps: 0, sha256 });
      const res = await driveApi.uploadFileWithProgress(file, {
        parentId,
        relativePath: relPath,
        targetNodeId: targetNode,
        expectedSha256: sha256,
        isShared: activeTab === 'shared',
        onProgress: (percent, speedMbps) =>
          setUploadProgress({ filename: file.name, percent, speedMbps, sha256 }),
      });

      manifestEntries.push({
        relative_path: relPath,
        sha256: res.sha256,
        size_bytes: res.size_bytes,
        localPath: (file as File & { path?: string }).path || '',
      });
    }

    if (verifiedMove && isTauriNativeApp() && manifestEntries.length > 0) {
      const verifyRes = await driveApi.verifyUploadManifest({
        parent_id: parentId,
        is_shared: activeTab === 'shared',
        entries: manifestEntries.map(({ relative_path, sha256, size_bytes }) => ({
          relative_path,
          sha256,
          size_bytes,
        })),
      });
      if (verifyRes.safe_to_delete_local_source) {
        for (const entry of manifestEntries) {
          if (entry.localPath) {
            await deleteVerifiedLocalSource(entry.localPath, entry.sha256, entry.size_bytes);
          }
        }
      }
    }
    setUploadProgress(null);
    await loadWorkspaceData();
    showToast(`${files.length} file terverifikasi SHA-256 & tersimpan`);
  };

  const handleCreateFolder = async (folderName: string) => {
    await driveApi.createFolder({
      name: folderName,
      parent_id: parentId,
      is_shared: activeTab === 'shared',
      target_node_id: selectedNodeId,
    });
    await loadWorkspaceData();
    showToast(`Folder "${folderName}" dibuat`);
  };

  const primaryNode = nodes.find((n) => n.storage_tier === 'primary_hot') || nodes[0];
  const primaryPct =
    primaryNode && primaryNode.total_bytes > 0
      ? Math.min(100, Math.round((primaryNode.used_bytes / primaryNode.total_bytes) * 100))
      : 28;

  const canEdit = currentUser?.role === 'owner' || currentUser?.role === 'editor';
  const isOwner = currentUser?.role === 'owner';

  const getItemVisual = (item: DriveItem) => {
    switch (item.item_type) {
      case 'folder':
        return {
          icon: item.is_shared ? 'folder_shared' : 'folder',
          cls: 'text-type-folder bg-blue-500/15',
        };
      case 'photo':
        return { icon: 'image', cls: 'text-type-photo bg-pink-500/15' };
      case 'video':
        return { icon: 'movie', cls: 'text-type-video bg-violet-500/15' };
      case 'doc':
        return item.mime_type === 'application/pdf'
          ? { icon: 'picture_as_pdf', cls: 'text-type-pdf bg-red-500/15' }
          : { icon: 'description', cls: 'text-type-doc bg-sky-500/15' };
      case 'archive':
        return { icon: 'folder_zip', cls: 'text-type-archive bg-amber-500/15' };
      default:
        return { icon: 'draft', cls: 'text-slate-500 bg-slate-500/15' };
    }
  };

  const themeIcon =
    themeMode === 'auto' ? 'brightness_auto' : themeMode === 'light' ? 'light_mode' : 'dark_mode';

  return (
    <div className="glass-backdrop min-h-screen flex flex-col lg:flex-row relative overflow-x-hidden">
      <GlassBackdrop />

      {/* Desktop Frosted Sidebar */}
      <aside className="hidden lg:flex flex-col justify-between w-64 shrink-0 p-4 glass-panel backdrop-blur-xl border-r border-light-outline-variant/40 dark:border-dark-outline-variant/40 z-20 min-h-screen sticky top-0">
        <div className="space-y-5">
          {/* Brand Header */}
          <div className="flex items-center gap-2.5 px-1 pt-1">
            <img
              src="/prakosodrive-logo.png"
              alt="PrakosoDrive Logo"
              className="w-9 h-9 rounded-xl object-cover shadow-sm"
            />
            <div>
              <div className="font-headline text-base font-bold leading-tight">PrakosoDrive</div>
              <div className="font-mono text-[11px] text-light-on-surface-variant dark:text-dark-on-surface-variant">
                Family Cloud · :8484
              </div>
            </div>
          </div>

          {/* + Upload / New CTA */}
          {canEdit && (
            <button
              type="button"
              onClick={() => setUploadOpen(true)}
              className="w-full flex items-center justify-center gap-2 py-2.5 px-4 rounded-xl bg-light-primary dark:bg-dark-primary text-light-on-primary dark:text-dark-on-primary font-semibold text-sm shadow-md hover:opacity-95 transition-opacity"
            >
              <span className="material-symbols-outlined text-[20px]">add</span>
              <span>+ Upload / New</span>
            </button>
          )}

          {/* Primary Nav */}
          <nav className="flex flex-col gap-1">
            {NAV_ITEMS.map((nav) => {
              const active = activeTab === nav.id;
              return (
                <button
                  key={nav.id}
                  type="button"
                  onClick={() => {
                    setActiveTab(nav.id);
                    setParentId(null);
                  }}
                  className={`flex items-center gap-3 px-3 py-2.5 rounded-xl text-sm font-medium transition-colors text-left ${
                    active
                      ? 'bg-light-primary-container/75 dark:bg-dark-primary-container/45 text-light-on-primary-container dark:text-dark-on-primary-container font-semibold'
                      : 'text-light-on-surface-variant dark:text-dark-on-surface-variant hover:bg-light-surface-container-low/80 dark:hover:bg-dark-surface-container-high/50'
                  }`}
                >
                  <span
                    className={`material-symbols-outlined text-[20px] ${active ? 'icon-filled' : ''}`}
                  >
                    {nav.icon}
                  </span>
                  <span>{nav.label}</span>
                </button>
              );
            })}
            <button
              type="button"
              onClick={() => {
                setActiveTab('nodes');
                setParentId(null);
              }}
              className={`flex items-center gap-3 px-3 py-2.5 rounded-xl text-sm font-medium transition-colors text-left ${
                activeTab === 'nodes'
                  ? 'bg-light-primary-container/75 dark:bg-dark-primary-container/45 text-light-on-primary-container dark:text-dark-on-primary-container font-semibold'
                  : 'text-light-on-surface-variant dark:text-dark-on-surface-variant hover:bg-light-surface-container-low/80 dark:hover:bg-dark-surface-container-high/50'
              }`}
            >
              <span className="material-symbols-outlined text-[20px]">dns</span>
              <span>Storage Nodes</span>
            </button>
          </nav>
        </div>

        {/* Storage Quota & Nodes Summary */}
        <div className="space-y-3 pt-4 border-t border-light-outline-variant/40 dark:border-dark-outline-variant/40">
          {primaryNode && (
            <div className="p-3 rounded-xl bg-light-surface-container-low/75 dark:bg-dark-surface-container-high/50 space-y-1.5">
              <div className="flex items-center justify-between text-xs font-semibold">
                <span>Primary Vault</span>
                <span className="font-mono text-light-primary dark:text-dark-primary">{primaryPct}%</span>
              </div>
              <div className="w-full h-1.5 rounded-full bg-light-surface-container-high dark:bg-dark-surface-container-high overflow-hidden">
                <div
                  className="h-full rounded-full bg-light-primary dark:bg-dark-primary"
                  style={{ width: `${primaryPct}%` }}
                />
              </div>
              <p className="font-mono text-[11px] text-light-on-surface-variant dark:text-dark-on-surface-variant">
                {formatBytes(primaryNode.used_bytes)} / {formatBytes(primaryNode.total_bytes)}
              </p>
            </div>
          )}

          <div className="space-y-1.5">
            {nodes.slice(0, 2).map((n) => (
              <button
                key={n.node_id}
                type="button"
                onClick={() => {
                  setFilterNodeId(n.node_id === filterNodeId ? null : n.node_id);
                  setActiveTab('my-drive');
                  setParentId(null);
                }}
                className={`w-full p-2.5 rounded-xl border text-left hover:border-light-primary/50 ${
                  filterNodeId === n.node_id
                    ? 'bg-light-primary-container/50 dark:bg-dark-primary-container/30 border-light-primary'
                    : 'bg-light-surface-container-low/65 dark:bg-dark-surface-container-high/45 border-light-outline-variant/40 dark:border-dark-outline-variant/40'
                }`}
              >
                <div className="flex items-center justify-between gap-1">
                  <span className="text-xs font-semibold truncate">{n.node_name}</span>
                  <span
                    className={`px-1.5 py-0.5 rounded-full text-[10px] font-semibold ${
                      n.status === 'ONLINE'
                        ? 'bg-emerald-500/15 text-light-success dark:text-dark-success'
                        : 'bg-slate-500/15 text-light-on-surface-variant dark:text-dark-on-surface-variant'
                    }`}
                  >
                    {n.status}
                  </span>
                </div>
                <p className="font-mono text-[11px] text-light-on-surface-variant dark:text-dark-on-surface-variant mt-0.5">
                  {formatBytes(n.free_bytes)} free
                </p>
              </button>
            ))}
          </div>
        </div>
      </aside>

      {/* Main Column */}
      <div className="flex-1 min-w-0 flex flex-col z-10 pb-24 lg:pb-6">
        {/* Top Frosted Header (Desktop & Mobile) */}
        <header className="sticky top-0 z-20 px-4 lg:px-6 py-3 glass-panel backdrop-blur-xl border-b border-light-outline-variant/40 dark:border-dark-outline-variant/40">
          <div className="flex items-center justify-between gap-2.5">
            <div className="flex items-center gap-2 lg:hidden shrink-0">
              <img
                src="/prakosodrive-logo.png"
                alt="PrakosoDrive"
                className="w-8 h-8 rounded-lg object-cover"
              />
            </div>

            <div className="relative flex-1 max-w-xl">
              <span className="material-symbols-outlined absolute left-3 top-1/2 -translate-y-1/2 text-light-on-surface-variant dark:text-dark-on-surface-variant text-[18px]">
                search
              </span>
              <input
                type="search"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search files, photos, PDFs..."
                className="w-full h-10 pl-9 pr-4 rounded-full bg-light-surface-container-low/80 dark:bg-dark-surface-container-high/70 border border-light-outline-variant/60 dark:border-dark-outline-variant/50 text-sm focus:outline-none focus:ring-2 focus:ring-light-primary/30"
              />
            </div>

            <div className="flex items-center gap-2 shrink-0">
              <button
                type="button"
                onClick={() => setIsGridView((g) => !g)}
                aria-label="Toggle Grid/List View"
                className="w-9 h-9 rounded-full flex items-center justify-center glass-panel hover:bg-light-surface-container"
              >
                <span className="material-symbols-outlined text-[20px]">
                  {isGridView ? 'view_list' : 'grid_view'}
                </span>
              </button>

              <button
                type="button"
                onClick={cycleTheme}
                title={`Theme: ${themeMode}`}
                className="h-9 px-2.5 rounded-full flex items-center gap-1.5 glass-panel text-xs font-semibold capitalize"
              >
                <span className="material-symbols-outlined text-[18px]">{themeIcon}</span>
                <span className="hidden sm:inline">{themeMode}</span>
              </button>

              <button
                type="button"
                onClick={() => setAuthModalOpen(true)}
                className="flex items-center gap-2 pl-1 pr-2 py-1 rounded-full glass-panel"
              >
                <span className="w-7 h-7 rounded-full bg-light-primary dark:bg-dark-primary text-light-on-primary dark:text-dark-on-primary flex items-center justify-center text-xs font-bold">
                  {currentUser?.initials || 'PD'}
                </span>
                <span className="hidden sm:inline text-xs font-semibold">
                  {currentUser?.display_name || 'Sign In'}
                </span>
              </button>
            </div>
          </div>
        </header>

        {/* Main Workspace */}
        <main className="flex-1 p-4 lg:p-6 space-y-5">
          {/* Mobile Pull/Tap Refresh + Storage Node Pill */}
          <div className="flex items-center justify-between gap-2 lg:hidden">
            <button
              type="button"
              onClick={() => void handleRefresh()}
              className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full glass-panel text-xs font-medium"
            >
              <span className={`material-symbols-outlined text-[16px] ${refreshing ? 'animate-spin' : ''}`}>
                sync
              </span>
              <span>{refreshing ? 'Refreshing...' : 'Tap to refresh'}</span>
            </button>

            <button
              type="button"
              onClick={() => setActiveTab('nodes')}
              className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full glass-panel text-xs font-semibold"
            >
              <span className="w-2 h-2 rounded-full bg-light-success dark:bg-dark-success" />
              <span>Nodes ({nodes.length})</span>
            </button>
          </div>

          {!currentUser ? (
            <div className="glass-panel rounded-2xl p-8 text-center space-y-3 max-w-md mx-auto mt-8">
              <img
                src="/prakosodrive-logo.png"
                alt="PrakosoDrive"
                className="w-14 h-14 rounded-2xl mx-auto shadow-md"
              />
              <h1 className="font-headline text-xl font-bold">Selamat Datang di PrakosoDrive</h1>
              <p className="text-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">
                Personal Cloud Storage keluarga terenkripsi di LAN &amp; Tailscale.
              </p>
              <button
                type="button"
                onClick={() => setAuthModalOpen(true)}
                className="px-5 py-2.5 rounded-xl bg-light-primary dark:bg-dark-primary text-light-on-primary dark:text-dark-on-primary text-sm font-semibold shadow-sm"
              >
                Masuk ke PrakosoDrive
              </button>
            </div>
          ) : activeTab === 'nodes' ? (
            <StorageNodesView
              nodes={nodes}
              rules={rules}
              isOwner={isOwner}
              onToggleRule={async (ruleKey, enabled) => {
                await driveApi.toggleRule(ruleKey, enabled);
                await loadWorkspaceData();
                showToast('Aturan backup diperbarui');
              }}
            />
          ) : activeTab === 'shared' && !parentId ? (
            <SharedFamilyView
              folders={items.filter((i) => i.item_type === 'folder')}
              members={members}
              isOwner={isOwner}
              onOpenFolder={(folder) => setParentId(folder.item_id)}
              onInviteMember={async (payload) => {
                await driveApi.inviteMember(payload);
                await loadWorkspaceData();
                showToast(`Anggota keluarga ${payload.display_name} ditambahkan`);
              }}
            />
          ) : activeTab === 'photos' ? (
            <PhotosMemoriesView
              mediaItems={items}
              onPreviewItem={(item) => {
                setPreviewOpenMigrate(false);
                setPreviewItem(item);
              }}
            />
          ) : (
            <>
              {filterNodeId && (
                <div className="glass-panel rounded-xl px-4 py-2.5 flex items-center justify-between gap-2 text-xs">
                  <span className="font-mono">
                    Menampilkan katalog node: <strong>{nodes.find((n) => n.node_id === filterNodeId)?.node_name || filterNodeId}</strong>
                    {nodes.find((n) => n.node_id === filterNodeId)?.status === 'OFFLINE' && ' (Offline Cold Storage Catalog)'}
                  </span>
                  <button
                    type="button"
                    onClick={() => setFilterNodeId(null)}
                    className="px-2.5 py-1 rounded-lg bg-light-primary-container text-light-on-primary-container font-semibold"
                  >
                    Tampilkan Semua
                  </button>
                </div>
              )}
              {/* Breadcrumbs, Filter Pills, Sort */}
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div>
                  <div className="flex items-center flex-wrap gap-1 text-xs text-light-on-surface-variant dark:text-dark-on-surface-variant mb-1">
                    <button
                      type="button"
                      onClick={() => setParentId(null)}
                      className="font-semibold hover:text-light-primary"
                    >
                      {NAV_ITEMS.find((n) => n.id === activeTab)?.label || 'My Drive'}
                    </button>
                    {breadcrumbs.map((bc) => (
                      <React.Fragment key={bc.item_id}>
                        <span className="material-symbols-outlined text-[16px]">chevron_right</span>
                        <button
                          type="button"
                          onClick={() => setParentId(bc.item_id)}
                          className="font-semibold text-light-primary dark:text-dark-primary"
                        >
                          {bc.name}
                        </button>
                      </React.Fragment>
                    ))}
                  </div>
                  <h1 className="font-headline text-xl font-bold">
                    {breadcrumbs[breadcrumbs.length - 1]?.name ||
                      NAV_ITEMS.find((n) => n.id === activeTab)?.label ||
                      'My Drive'}
                  </h1>
                </div>

                <div className="flex items-center flex-wrap gap-2">
                  {(['all', 'photo', 'video', 'doc'] as const).map((f) => (
                    <button
                      key={f}
                      type="button"
                      onClick={() => setTypeFilter(f)}
                      className={`px-3 py-1 rounded-full text-xs font-semibold transition-colors ${
                        typeFilter === f
                          ? 'bg-light-primary dark:bg-dark-primary text-light-on-primary dark:text-dark-on-primary'
                          : 'glass-panel text-light-on-surface-variant dark:text-dark-on-surface-variant'
                      }`}
                    >
                      {f === 'all' ? 'All Files' : f === 'photo' ? 'Photos' : f === 'video' ? 'Videos' : 'Docs'}
                    </button>
                  ))}

                  <select
                    aria-label="Urutkan file"
                    value={sortBy}
                    onChange={(e) => setSortBy(e.target.value as 'name' | 'date' | 'size')}
                    className="h-8 px-2.5 rounded-lg glass-panel text-xs font-semibold"
                  >
                    <option value="name">Sort: Name</option>
                    <option value="date">Sort: Date</option>
                    <option value="size">Sort: Size</option>
                  </select>
                </div>
              </div>

              {/* Files Grid / List */}
              {items.length === 0 ? (
                <div className="glass-panel rounded-2xl p-12 text-center space-y-2 border-dashed border-2 border-light-outline-variant/60">
                  <span className="material-symbols-outlined text-[44px] text-light-outline">folder_open</span>
                  <p className="font-semibold">Tidak ada file atau folder</p>
                  <p className="text-xs text-light-on-surface-variant dark:text-dark-on-surface-variant">
                    Coba ubah kata kunci pencarian atau unggah file baru.
                  </p>
                </div>
              ) : isGridView ? (
                <section className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-3.5">
                  {items.map((item) => {
                    const vis = getItemVisual(item);
                    return (
                      <article
                        key={item.item_id}
                        onClick={() => {
                          if (item.item_type === 'folder' && !item.is_trashed) {
                            setParentId(item.item_id);
                          } else {
                            setPreviewOpenMigrate(false);
                            setPreviewItem(item);
                          }
                        }}
                        className="glass-panel rounded-xl p-3.5 flex flex-col justify-between gap-3 cursor-pointer hover:border-light-primary/50 hover:shadow-md transition-all"
                      >
                        <div className="flex items-start justify-between gap-2">
                          {item.item_type === 'photo' ? (
                            <img
                              src={driveApi.getContentUrl(item.item_id)}
                              alt={item.name}
                              className="w-11 h-11 rounded-lg object-cover"
                            />
                          ) : (
                            <div className={`w-10 h-10 rounded-lg flex items-center justify-center ${vis.cls}`}>
                              <span className="material-symbols-outlined icon-filled text-[22px]">
                                {vis.icon}
                              </span>
                            </div>
                          )}

                          {canEdit && item.item_type !== 'folder' && !item.is_trashed && (
                            <button
                              type="button"
                              title="Migrate to Device"
                              onClick={(e) => {
                                e.stopPropagation();
                                setPreviewOpenMigrate(true);
                                setPreviewItem(item);
                              }}
                              className="w-7 h-7 rounded-full flex items-center justify-center hover:bg-light-surface-container-high/60 text-light-on-surface-variant dark:text-dark-on-surface-variant"
                            >
                              <span className="material-symbols-outlined text-[18px]">drive_file_move</span>
                            </button>
                          )}
                        </div>

                        <div className="min-w-0">
                          <h3 className="text-sm font-semibold truncate">{item.name}</h3>
                          <p className="font-mono text-[11px] text-light-on-surface-variant dark:text-dark-on-surface-variant mt-0.5 truncate">
                            {item.item_type === 'folder'
                              ? `${item.child_count ?? 0} items`
                              : `${formatBytes(item.size_bytes)} · ${item.media_badge || 'SHA-256'}`}
                          </p>
                        </div>
                      </article>
                    );
                  })}
                </section>
              ) : (
                <section className="glass-panel rounded-2xl divide-y divide-light-outline-variant/40 dark:divide-dark-outline-variant/40 overflow-hidden">
                  {items.map((item) => {
                    const vis = getItemVisual(item);
                    return (
                      <div
                        key={item.item_id}
                        onClick={() => {
                          if (item.item_type === 'folder' && !item.is_trashed) {
                            setParentId(item.item_id);
                          } else {
                            setPreviewOpenMigrate(false);
                            setPreviewItem(item);
                          }
                        }}
                        className="flex items-center justify-between gap-3 px-4 py-3 hover:bg-light-surface-container-low/60 dark:hover:bg-dark-surface-container-high/40 cursor-pointer"
                      >
                        <div className="flex items-center gap-3 min-w-0">
                          <div className={`w-9 h-9 rounded-lg flex items-center justify-center shrink-0 ${vis.cls}`}>
                            <span className="material-symbols-outlined text-[20px]">{vis.icon}</span>
                          </div>
                          <div className="min-w-0">
                            <p className="text-sm font-semibold truncate">{item.name}</p>
                            <p className="font-mono text-[11px] text-light-on-surface-variant dark:text-dark-on-surface-variant truncate">
                              {item.owner_name} · {item.updated_at.slice(0, 10)}
                            </p>
                          </div>
                        </div>

                        <div className="flex items-center gap-3 shrink-0">
                          <span className="font-mono text-xs text-light-on-surface-variant dark:text-dark-on-surface-variant">
                            {item.item_type === 'folder'
                              ? `${item.child_count ?? 0} items`
                              : formatBytes(item.size_bytes)}
                          </span>
                        </div>
                      </div>
                    );
                  })}
                </section>
              )}
            </>
          )}
        </main>
      </div>

      {/* Mobile Floating Action Button (+) */}
      {currentUser && canEdit && (
        <button
          type="button"
          onClick={() => setUploadOpen(true)}
          aria-label="Upload or Create New"
          className="lg:hidden fixed bottom-20 right-4 z-30 w-14 h-14 rounded-2xl bg-light-primary dark:bg-dark-primary text-light-on-primary dark:text-dark-on-primary shadow-lg flex items-center justify-center"
        >
          <span className="material-symbols-outlined text-[28px]">add</span>
        </button>
      )}

      {/* Mobile 5-Tab Frosted Bottom Navigation */}
      <nav className="lg:hidden fixed bottom-0 left-0 right-0 z-30 glass-panel backdrop-blur-xl border-t border-light-outline-variant/40 dark:border-dark-outline-variant/40 px-1.5 py-2">
        <div className="grid grid-cols-5 gap-0.5">
          {NAV_ITEMS.map((nav) => {
            const active = activeTab === nav.id;
            return (
              <button
                key={nav.id}
                type="button"
                onClick={() => {
                  setActiveTab(nav.id);
                  setParentId(null);
                }}
                className={`flex flex-col items-center justify-center py-1 rounded-xl ${
                  active
                    ? 'text-light-primary dark:text-dark-primary font-semibold'
                    : 'text-light-on-surface-variant dark:text-dark-on-surface-variant'
                }`}
              >
                <span className={`material-symbols-outlined text-[21px] ${active ? 'icon-filled' : ''}`}>
                  {nav.icon}
                </span>
                <span className="text-[11px] mt-0.5">{nav.shortLabel}</span>
              </button>
            );
          })}
        </div>
      </nav>

      {/* Live Upload Progress Tray */}
      {uploadProgress && (
        <div className="fixed bottom-20 lg:bottom-5 right-4 lg:right-5 z-40 w-80 glass-elevated rounded-2xl p-4 space-y-2">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 min-w-0">
              <span className="material-symbols-outlined text-light-primary text-[20px] animate-pulse">
                cloud_upload
              </span>
              <span className="text-xs font-semibold truncate">{uploadProgress.filename}</span>
            </div>
            <span className="font-mono text-xs font-bold">{uploadProgress.percent}%</span>
          </div>
          <p className="font-mono text-[11px] text-light-on-surface-variant dark:text-dark-on-surface-variant">
            Staging .agpart · {uploadProgress.speedMbps} MB/s
          </p>
          <div className="w-full h-1.5 rounded-full bg-light-surface-container-high overflow-hidden">
            <div
              className="h-full bg-light-primary dark:bg-dark-primary transition-all"
              style={{ width: `${uploadProgress.percent}%` }}
            />
          </div>
        </div>
      )}

      {/* Toast */}
      {toastMsg && (
        <div className="fixed top-16 left-1/2 -translate-x-1/2 z-50 px-4 py-2 rounded-full bg-slate-900/90 text-white dark:bg-slate-100/95 dark:text-slate-900 text-xs font-semibold shadow-lg">
          {toastMsg}
        </div>
      )}

      {/* Modals */}
      <UploadModalAndSheet
        open={uploadOpen}
        nodes={nodes}
        selectedNodeId={selectedNodeId}
        onSelectNode={setSelectedNodeId}
        onClose={() => setUploadOpen(false)}
        onUploadFiles={handleUploadFiles}
        onCreateFolder={handleCreateFolder}
      />

      <PreviewAndMigrateModal
        item={previewItem}
        nodes={nodes}
        canEdit={canEdit}
        canDeletePermanent={isOwner}
        initialShowMigrate={previewOpenMigrate}
        onClose={() => {
          setPreviewItem(null);
          setPreviewOpenMigrate(false);
        }}
        onRename={async (id, name) => {
          const updated = await driveApi.renameItem(id, name);
          setPreviewItem(updated);
          await loadWorkspaceData();
          showToast('Nama file diperbarui');
        }}
        onTrash={async (id) => {
          await driveApi.trashItem(id);
          await loadWorkspaceData();
          showToast('Dipindahkan ke Trash');
        }}
        onRestore={async (id) => {
          await driveApi.restoreItem(id);
          await loadWorkspaceData();
          showToast('File dipulihkan dari Trash');
        }}
        onDeletePermanent={async (id) => {
          await driveApi.deletePermanent(id);
          await loadWorkspaceData();
          showToast('File dihapus permanen');
        }}
        onMigrate={async (payload) => {
          const job = await driveApi.startMigration(payload);
          await loadWorkspaceData();
          showToast(`Migrasi ${job.state} · SHA-256 Verified`);
          return job;
        }}
      />

      <AuthModal
        open={authModalOpen}
        currentUser={currentUser}
        members={members}
        onClose={() => setAuthModalOpen(false)}
        onLogin={handleLogin}
        onSwitchUser={handleSwitchUser}
        onLogout={handleLogout}
      />
    </div>
  );
}

export default App;

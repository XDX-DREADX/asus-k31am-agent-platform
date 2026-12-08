import React, { useState } from 'react';
import { driveApi } from '../api';
import { formatBytes } from '../tauriBridge';
import type { BackupRule, StorageNode } from '../types';

interface StorageNodesViewProps {
  nodes: StorageNode[];
  rules: BackupRule[];
  isOwner: boolean;
  onToggleRule: (ruleKey: string, enabled: boolean) => Promise<void>;
}

export const StorageNodesView: React.FC<StorageNodesViewProps> = ({
  nodes,
  rules,
  isOwner,
  onToggleRule,
}) => {
  const [linkOpen, setLinkOpen] = useState(false);
  const [pairingCode, setPairingCode] = useState('482-915');
  const [assignedRole, setAssignedRole] = useState<'cold' | 'client' | 'primary'>('cold');

  const totalUsed = nodes.reduce((acc, n) => acc + n.used_bytes, 0);
  const totalCap = nodes.reduce((acc, n) => acc + n.total_bytes, 0);

  const handleOpenLinkModal = async () => {
    setLinkOpen(true);
    if (isOwner) {
      try {
        const res = await driveApi.generatePairingCode(assignedRole);
        setPairingCode(res.pairing_code);
      } catch {
        // fallback preview code
      }
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h1 className="font-headline text-2xl font-bold text-light-on-surface dark:text-dark-on-surface">
            Storage Nodes &amp; Backup Rules
          </h1>
          <p className="text-xs text-light-on-surface-variant dark:text-dark-on-surface-variant mt-0.5">
            Multi-Node Family Vault · ASUS K31AM-J (Debian 12 Linux) &amp; Cold Storage
          </p>
        </div>
        {isOwner && (
          <button
            type="button"
            onClick={() => void handleOpenLinkModal()}
            className="inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl bg-light-primary dark:bg-dark-primary text-light-on-primary dark:text-dark-on-primary text-sm font-semibold shadow-sm shrink-0"
          >
            <span className="material-symbols-outlined text-[20px]">add_link</span>
            <span>Link New Device</span>
          </button>
        )}
      </div>

      {/* Connected Home Devices Grid */}
      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="font-headline text-base font-bold">Connected Home Devices</h2>
          <span className="font-mono text-xs text-light-on-surface-variant dark:text-dark-on-surface-variant">
            {formatBytes(totalUsed)} / {formatBytes(totalCap)} Total Used
          </span>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          {nodes.map((node) => {
            const pct = node.total_bytes > 0 ? Math.min(100, Math.round((node.used_bytes / node.total_bytes) * 100)) : 0;
            const isOnline = node.status === 'ONLINE';
            const iconName =
              node.os_type === 'android'
                ? 'smartphone'
                : node.is_laptop
                ? 'laptop_mac'
                : 'dns';

            return (
              <article key={node.node_id} className="glass-panel rounded-xl p-4 flex flex-col justify-between gap-3">
                <div className="space-y-2.5">
                  <header className="flex items-start justify-between gap-2">
                    <div className="flex items-center gap-2.5 min-w-0">
                      <div className="w-10 h-10 rounded-lg bg-light-primary-container/70 dark:bg-dark-primary-container/40 text-light-on-primary-container dark:text-dark-on-primary-container flex items-center justify-center shrink-0">
                        <span className="material-symbols-outlined text-[22px]">{iconName}</span>
                      </div>
                      <div className="min-w-0">
                        <h3 className="font-headline text-sm font-bold truncate">{node.node_name}</h3>
                        <p className="font-mono text-[11px] text-light-on-surface-variant dark:text-dark-on-surface-variant truncate">
                          {node.ip_address ? `${node.ip_address} · ` : ''}
                          {node.platform_label}
                        </p>
                      </div>
                    </div>
                    <span
                      className={`px-2 py-0.5 rounded-full text-[11px] font-semibold shrink-0 ${
                        node.storage_tier === 'primary_hot'
                          ? 'bg-light-primary-container text-light-on-primary-container'
                          : 'bg-light-surface-container-high dark:bg-dark-surface-container-high text-light-on-surface-variant dark:text-dark-on-surface-variant'
                      }`}
                    >
                      {node.role_badge}
                    </span>
                  </header>

                  <div className="flex items-center justify-between text-xs">
                    <span
                      className={`inline-flex items-center gap-1.5 font-semibold ${
                        isOnline ? 'text-light-success dark:text-dark-success' : 'text-light-outline'
                      }`}
                    >
                      <span
                        className={`w-2 h-2 rounded-full ${
                          isOnline ? 'bg-light-success dark:bg-dark-success' : 'bg-light-outline'
                        }`}
                      />
                      {node.status}
                    </span>
                    <span className="font-mono text-xs">
                      {formatBytes(node.used_bytes)} / {formatBytes(node.total_bytes)}
                    </span>
                  </div>

                  <div className="w-full h-2 rounded-full bg-light-surface-container-high dark:bg-dark-surface-container-high overflow-hidden">
                    <div
                      className={`h-full rounded-full ${
                        isOnline ? 'bg-light-primary dark:bg-dark-primary' : 'bg-light-outline'
                      }`}
                      style={{ width: `${pct}%` }}
                    />
                  </div>

                  <p className="text-xs text-light-on-surface-variant dark:text-dark-on-surface-variant">
                    {node.subtitle}
                  </p>
                </div>

                <footer className="flex items-center justify-between pt-2 border-t border-light-outline-variant/50 dark:border-dark-outline-variant/40 text-xs">
                  <span className="font-mono text-light-success dark:text-dark-success">
                    {node.footer_status}
                  </span>
                  <span className="font-mono text-[11px] text-light-on-surface-variant dark:text-dark-on-surface-variant">
                    {node.can_accept_migration ? 'Migration Ready' : 'Client Only'}
                  </span>
                </footer>
              </article>
            );
          })}
        </div>
      </section>

      {/* Backup & Integrity Rules */}
      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="font-headline text-base font-bold">Backup &amp; Integrity Rules</h2>
          <span className="font-mono text-xs text-light-on-surface-variant dark:text-dark-on-surface-variant">
            Applies to all linked nodes
          </span>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {rules.map((rule) => {
            const active = Boolean(rule.enabled);
            return (
              <div
                key={rule.rule_key}
                className="glass-panel rounded-xl p-4 flex items-start justify-between gap-4"
              >
                <div className="flex items-start gap-3">
                  <span
                    className={`material-symbols-outlined text-[22px] shrink-0 mt-0.5 ${
                      rule.native_only
                        ? 'text-light-warning dark:text-dark-warning'
                        : 'text-light-primary dark:text-dark-primary'
                    }`}
                  >
                    {rule.rule_key === 'mandatory_sha256'
                      ? 'verified_user'
                      : rule.rule_key === 'auto_mirror_cold'
                      ? 'sync'
                      : rule.rule_key === 'auto_clean_local_source'
                      ? 'shield'
                      : 'lan'}
                  </span>
                  <div>
                    <h3 className="text-sm font-semibold">{rule.title}</h3>
                    <p className="text-xs text-light-on-surface-variant dark:text-dark-on-surface-variant mt-0.5">
                      {rule.description}
                    </p>
                  </div>
                </div>

                <button
                  type="button"
                  role="switch"
                  disabled={!isOwner}
                  aria-checked={active}
                  onClick={() => void onToggleRule(rule.rule_key, !active)}
                  className={`relative inline-flex h-6 w-11 shrink-0 rounded-full p-0.5 transition-colors ${
                    active
                      ? 'bg-light-primary dark:bg-dark-primary'
                      : 'bg-light-surface-container-high dark:bg-dark-surface-container-high'
                  } ${!isOwner ? 'opacity-60 cursor-not-allowed' : 'cursor-pointer'}`}
                >
                  <span
                    className={`pointer-events-none inline-block h-5 w-5 rounded-full bg-white shadow-sm transition-transform ${
                      active ? 'translate-x-5' : 'translate-x-0'
                    }`}
                  />
                </button>
              </div>
            );
          })}
        </div>
      </section>

      {linkOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-dark-background/50 backdrop-blur-sm">
          <div className="w-full max-w-md glass-elevated rounded-2xl p-6 space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="font-headline text-lg font-bold">Link New Home Device</h3>
              <button
                type="button"
                onClick={() => setLinkOpen(false)}
                className="w-8 h-8 rounded-full flex items-center justify-center hover:bg-light-surface-container-high/60"
              >
                <span className="material-symbols-outlined text-[20px]">close</span>
              </button>
            </div>
            <p className="text-xs text-light-on-surface-variant dark:text-dark-on-surface-variant">
              Pasang PrakosoDrive atau jalankan provisioning node baru di jaringan LAN / Tailscale, lalu masukkan kode pairing 6-digit ini.
            </p>
            <div className="p-4 rounded-xl bg-light-surface-container-low/80 dark:bg-dark-surface-container-high/60 border border-light-outline-variant/60 flex flex-col items-center gap-1">
              <span className="text-[11px] font-semibold uppercase text-light-on-surface-variant dark:text-dark-on-surface-variant">
                Home Hub Pairing Code
              </span>
              <span className="font-mono text-3xl font-bold text-light-primary dark:text-dark-primary tracking-widest">
                {pairingCode}
              </span>
              <span className="font-mono text-xs text-light-on-surface-variant dark:text-dark-on-surface-variant">
                Primary Hub: ASUS K31AM-J (Debian 12 · :8484)
              </span>
            </div>
            <select
              value={assignedRole}
              onChange={(e) => setAssignedRole(e.target.value as 'cold' | 'client' | 'primary')}
              className="w-full h-10 px-3 rounded-lg bg-light-surface-container-low border border-light-outline-variant text-sm"
            >
              <option value="cold">Cold Storage (Archive &amp; Mirror Vault)</option>
              <option value="client">Family Client (Upload &amp; Browse Only)</option>
              <option value="primary">Secondary Hub (Always-On)</option>
            </select>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setLinkOpen(false)}
                className="px-4 py-2 rounded-lg border text-xs font-semibold"
              >
                Tutup
              </button>
              <button
                type="button"
                onClick={() => void handleOpenLinkModal()}
                className="px-4 py-2 rounded-lg bg-light-primary text-light-on-primary text-xs font-semibold"
              >
                Regenerate Code
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

import React, { useState } from 'react';
import { getSavedHubUrl, saveHubUrl } from '../api';
import type { FamilyUser } from '../types';

interface AuthModalProps {
  open: boolean;
  currentUser: FamilyUser | null;
  members: FamilyUser[];
  onClose: () => void;
  onLogin: (username: string, password: string) => Promise<void>;
  onSwitchUser: (userId: string) => Promise<void>;
  onLogout: () => Promise<void>;
}

export const AuthModal: React.FC<AuthModalProps> = ({
  open,
  currentUser,
  members,
  onClose,
  onLogin,
  onSwitchUser,
  onLogout,
}) => {
  const [username, setUsername] = useState('budi.prakoso');
  const [password, setPassword] = useState('prakoso2026');
  const [showPwd, setShowPwd] = useState(false);
  const [rememberMe, setRememberMe] = useState(true);
  const [hubUrl, setHubUrl] = useState(getSavedHubUrl());
  const [busy, setBusy] = useState(false);
  const [errMsg, setErrMsg] = useState('');

  if (!open) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErrMsg('');
    try {
      saveHubUrl(hubUrl);
      await onLogin(username, password);
      onClose();
    } catch (err) {
      setErrMsg(err instanceof Error ? err.message : 'Gagal masuk ke PrakosoDrive.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-dark-background/50 backdrop-blur-sm">
      <div className="w-full max-w-md glass-elevated backdrop-blur-2xl rounded-2xl p-6 space-y-5">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <img
              src="/prakosodrive-logo.png"
              alt="PrakosoDrive Logo"
              className="w-9 h-9 rounded-xl object-cover shadow-sm"
            />
            <div>
              <h2 className="font-headline text-lg font-bold text-light-on-surface dark:text-dark-on-surface">
                Masuk ke PrakosoDrive
              </h2>
              <p className="text-xs text-light-on-surface-variant dark:text-dark-on-surface-variant">
                Akses Keluarga Privat · Port 8484
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Tutup modal login"
            className="w-8 h-8 rounded-full flex items-center justify-center text-light-on-surface-variant dark:text-dark-on-surface-variant hover:bg-light-surface-container-high/60 dark:hover:bg-dark-surface-container-high/60"
          >
            <span className="material-symbols-outlined text-[20px]">close</span>
          </button>
        </div>

        {currentUser && (
          <div className="p-3 rounded-xl bg-light-primary-container/45 dark:bg-dark-primary-container/25 border border-light-primary/25 dark:border-dark-primary/30 space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2.5">
                <div className="w-9 h-9 rounded-full bg-light-primary dark:bg-dark-primary text-light-on-primary dark:text-dark-on-primary flex items-center justify-center text-xs font-semibold">
                  {currentUser.initials}
                </div>
                <div>
                  <p className="text-sm font-semibold text-light-on-surface dark:text-dark-on-surface">
                    {currentUser.display_name}
                  </p>
                  <p className="text-xs text-light-on-surface-variant dark:text-dark-on-surface-variant capitalize">
                    {currentUser.role} · {currentUser.device_hint}
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => void onLogout().then(onClose)}
                className="px-2.5 py-1 rounded-lg text-xs font-semibold text-light-error dark:text-dark-error hover:bg-light-error-container/50 dark:hover:bg-dark-error-container/40"
              >
                Keluar
              </button>
            </div>

            {currentUser.role === 'owner' && members.length > 1 && (
              <div className="pt-2 border-t border-light-outline-variant/40 dark:border-dark-outline-variant/40">
                <p className="text-[11px] font-medium text-light-on-surface-variant dark:text-dark-on-surface-variant mb-1.5">
                  Ganti Profil Keluarga (Quick Switch):
                </p>
                <div className="flex flex-wrap gap-1.5">
                  {members.map((m) => (
                    <button
                      key={m.user_id}
                      type="button"
                      disabled={m.user_id === currentUser.user_id}
                      onClick={() => void onSwitchUser(m.user_id).then(onClose)}
                      className={`px-2.5 py-1 rounded-full text-xs font-medium transition-colors ${
                        m.user_id === currentUser.user_id
                          ? 'bg-light-primary dark:bg-dark-primary text-light-on-primary dark:text-dark-on-primary'
                          : 'bg-light-background/80 dark:bg-dark-surface-container-high/80 text-light-on-surface dark:text-dark-on-surface hover:bg-light-primary-container/50'
                      }`}
                    >
                      {m.display_name} ({m.role})
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-3.5">
          <div>
            <label className="block text-xs font-medium text-light-on-surface-variant dark:text-dark-on-surface-variant mb-1">
              PrakosoDrive Hub URL (Opsional untuk .exe / .apk)
            </label>
            <input
              type="text"
              value={hubUrl}
              onChange={(e) => setHubUrl(e.target.value)}
              placeholder="Kosongkan untuk same-origin, atau http://100.64.0.1:8484"
              className="w-full h-10 px-3 rounded-lg bg-light-surface-container-low/80 dark:bg-dark-surface-container-high/70 border border-light-outline-variant/70 dark:border-dark-outline-variant/60 font-mono text-xs text-light-on-surface dark:text-dark-on-surface"
            />
          </div>

          <div>
            <label className="block text-xs font-medium text-light-on-surface-variant dark:text-dark-on-surface-variant mb-1">
              Username
            </label>
            <input
              type="text"
              required
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              placeholder="budi.prakoso"
              className="w-full h-10 px-3 rounded-lg bg-light-surface-container-low/80 dark:bg-dark-surface-container-high/70 border border-light-outline-variant/70 dark:border-dark-outline-variant/60 text-sm text-light-on-surface dark:text-dark-on-surface"
            />
          </div>

          <div>
            <label className="block text-xs font-medium text-light-on-surface-variant dark:text-dark-on-surface-variant mb-1">
              Password
            </label>
            <div className="relative">
              <input
                type={showPwd ? 'text' : 'password'}
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="w-full h-10 pl-3 pr-10 rounded-lg bg-light-surface-container-low/80 dark:bg-dark-surface-container-high/70 border border-light-outline-variant/70 dark:border-dark-outline-variant/60 text-sm text-light-on-surface dark:text-dark-on-surface"
              />
              <button
                type="button"
                onClick={() => setShowPwd((v) => !v)}
                aria-label="Tampilkan password"
                className="absolute right-2.5 top-1/2 -translate-y-1/2 text-light-on-surface-variant dark:text-dark-on-surface-variant"
              >
                <span className="material-symbols-outlined text-[18px]">
                  {showPwd ? 'visibility_off' : 'visibility'}
                </span>
              </button>
            </div>
          </div>

          <div className="flex items-center justify-between">
            <label className="inline-flex items-center gap-2 text-xs text-light-on-surface-variant dark:text-dark-on-surface-variant cursor-pointer">
              <input
                type="checkbox"
                checked={rememberMe}
                onChange={(e) => setRememberMe(e.target.checked)}
                className="rounded border-light-outline-variant text-light-primary"
              />
              <span>Remember Me</span>
            </label>
            <span className="font-mono text-[11px] text-light-on-surface-variant dark:text-dark-on-surface-variant">
              Default: budi.prakoso
            </span>
          </div>

          {errMsg && (
            <div className="p-2.5 rounded-lg bg-light-error-container/70 dark:bg-dark-error-container/60 text-light-on-error-container dark:text-dark-on-error-container text-xs">
              {errMsg}
            </div>
          )}

          <div className="flex items-center justify-end gap-2 pt-1">
            <button
              type="button"
              onClick={onClose}
              className="px-4 py-2 rounded-lg border border-light-outline-variant/70 dark:border-dark-outline-variant/60 text-sm font-medium"
            >
              Batal
            </button>
            <button
              type="submit"
              disabled={busy}
              className="px-4 py-2 rounded-lg bg-light-primary dark:bg-dark-primary text-light-on-primary dark:text-dark-on-primary text-sm font-semibold shadow-sm"
            >
              {busy ? 'Memproses...' : 'Sign In'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
};

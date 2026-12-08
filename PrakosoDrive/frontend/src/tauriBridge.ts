/**
 * Bridge ke runtime native Tauri v2 (.exe Windows & .apk Android).
 * Toggle "Delete original file/folder after verified upload (SHA-256)" HANYA
 * aktif pada build native Tauri (.exe & .apk) dan nonaktif di Web Browser.
 */

export function isTauriNativeApp(): boolean {
  if (typeof window === 'undefined') return false;
  const w = window as unknown as Record<string, unknown>;
  return Boolean(w.__TAURI_INTERNALS__ || w.__TAURI__);
}

export async function computeFileSha256(file: File): Promise<string> {
  if (typeof crypto === 'undefined' || !crypto.subtle) {
    return '';
  }
  const buf = await file.arrayBuffer();
  const hashBuf = await crypto.subtle.digest('SHA-256', buf);
  const bytes = new Uint8Array(hashBuf);
  return Array.from(bytes)
    .map((b) => b.toString(16).padStart(2, '0'))
    .join('');
}

export async function deleteVerifiedLocalSource(
  localPath: string,
  expectedSha256: string,
  expectedSizeBytes: number,
): Promise<boolean> {
  if (!isTauriNativeApp() || !localPath || !expectedSha256) {
    return false;
  }
  const w = window as unknown as {
    __TAURI_INTERNALS__?: {
      invoke?: <T>(cmd: string, args?: Record<string, unknown>) => Promise<T>;
    };
  };
  if (!w.__TAURI_INTERNALS__?.invoke) {
    return false;
  }
  return w.__TAURI_INTERNALS__.invoke<boolean>('delete_verified_local_source', {
    localPath,
    expectedSha256,
    expectedSizeBytes,
  });
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let idx = 0;
  let val = bytes;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx += 1;
  }
  return `${val >= 10 || idx === 0 ? val.toFixed(0) : val.toFixed(1)} ${units[idx]}`;
}

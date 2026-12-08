use serde::Deserialize;
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::fs::{self, File};
use std::io::Read;
use std::path::{Path, PathBuf};

#[derive(Deserialize)]
pub struct ManifestFileEntry {
    pub relative_path: String,
    pub sha256: String,
    pub size_bytes: u64,
}

fn compute_file_sha256_and_size(path: &Path) -> Result<(String, u64), String> {
    let meta = fs::metadata(path).map_err(|e| format!("Gagal membaca metadata: {e}"))?;
    let mut fp = File::open(path).map_err(|e| format!("Gagal membuka file: {e}"))?;
    let mut hasher = Sha256::new();
    let mut buf = [0u8; 65536];
    loop {
        let n = fp.read(&mut buf).map_err(|e| format!("Gagal membaca file: {e}"))?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
    }
    Ok((format!("{:x}", hasher.finalize()), meta.len()))
}

#[tauri::command]
fn delete_verified_local_source(
    local_path: String,
    expected_sha256: String,
    expected_size_bytes: u64,
) -> Result<bool, String> {
    let target = Path::new(&local_path);
    if !target.is_file() {
        return Err("File sumber lokal tidak ditemukan.".to_string());
    }
    let (digest_hex, actual_size) = compute_file_sha256_and_size(target)?;
    if actual_size != expected_size_bytes {
        return Err("Ukuran file lokal tidak cocok; file lokal TIDAK dihapus.".to_string());
    }
    if digest_hex.to_lowercase() != expected_sha256.trim().to_lowercase() {
        return Err("SHA-256 tidak cocok; file lokal TIDAK dihapus.".to_string());
    }
    fs::remove_file(target).map_err(|e| format!("Gagal menghapus file terverifikasi: {e}"))?;
    Ok(true)
}

fn collect_files_recursive(root: &Path, cur: &Path, out: &mut Vec<(String, PathBuf)>) -> Result<(), String> {
    let entries = fs::read_dir(cur).map_err(|e| format!("Gagal membaca folder: {e}"))?;
    for ent in entries {
        let ent = ent.map_err(|e| format!("Gagal membaca entri folder: {e}"))?;
        let p = ent.path();
        if p.is_symlink() {
            return Err("Symlink di dalam folder sumber ditolak demi keamanan.".to_string());
        }
        if p.is_dir() {
            collect_files_recursive(root, &p, out)?;
        } else if p.is_file() {
            let rel = p
                .strip_prefix(root)
                .map_err(|e| format!("Gagal menghitung relative path: {e}"))?
                .to_string_lossy()
                .replace('\\', "/");
            out.push((rel, p));
        }
    }
    Ok(())
}

#[tauri::command]
fn delete_verified_local_folder(
    folder_path: String,
    entries: Vec<ManifestFileEntry>,
) -> Result<bool, String> {
    let root = Path::new(&folder_path);
    if !root.is_dir() || entries.is_empty() {
        return Err("Folder sumber lokal tidak valid atau manifest kosong.".to_string());
    }

    let mut local_files: Vec<(String, PathBuf)> = Vec::new();
    collect_files_recursive(root, root, &mut local_files)?;
    if local_files.len() != entries.len() {
        return Err("Jumlah file lokal tidak sama dengan manifest terverifikasi; folder TIDAK dihapus.".to_string());
    }

    let mut manifest_map: HashMap<String, (String, u64)> = HashMap::new();
    for e in entries {
        let norm = e.relative_path.replace('\\', "/");
        manifest_map.insert(norm, (e.sha256.trim().to_lowercase(), e.size_bytes));
    }

    // Phase 1: All-or-nothing check sebelum menghapus file apa pun
    for (rel, path) in &local_files {
        let Some((exp_sha, exp_size)) = manifest_map.get(rel) else {
            return Err(format!("File lokal '{rel}' belum terverifikasi di manifest; folder TIDAK dihapus."));
        };
        let (actual_sha, actual_size) = compute_file_sha256_and_size(path)?;
        if actual_size != *exp_size || actual_sha.to_lowercase() != *exp_sha {
            return Err(format!("Checksum atau ukuran '{rel}' tidak cocok; folder TIDAK dihapus."));
        }
    }

    // Phase 2: 100% file cocok, aman menghapus folder sumber lokal
    fs::remove_dir_all(root).map_err(|e| format!("Gagal menghapus folder terverifikasi: {e}"))?;
    Ok(true)
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![
            delete_verified_local_source,
            delete_verified_local_folder
        ])
        .run(tauri::generate_context!())
        .expect("error while running PrakosoDrive Tauri application");
}

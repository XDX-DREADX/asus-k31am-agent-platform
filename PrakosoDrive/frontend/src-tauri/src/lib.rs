use sha2::{Digest, Sha256};
use std::fs::{self, File};
use std::io::Read;
use std::path::Path;

#[tauri::command]
fn delete_verified_local_source(local_path: String, expected_sha256: String) -> Result<bool, String> {
    let target = Path::new(&local_path);
    if !target.is_file() {
        return Err("File sumber lokal tidak ditemukan.".to_string());
    }
    let mut fp = File::open(target).map_err(|e| format!("Gagal membuka file: {e}"))?;
    let mut hasher = Sha256::new();
    let mut buf = [0u8; 65536];
    loop {
        let n = fp.read(&mut buf).map_err(|e| format!("Gagal membaca file: {e}"))?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
    }
    let digest_hex = format!("{:x}", hasher.finalize());
    if digest_hex.to_lowercase() != expected_sha256.trim().to_lowercase() {
        return Err("SHA-256 tidak cocok; file lokal TIDAK dihapus.".to_string());
    }
    fs::remove_file(target).map_err(|e| format!("Gagal menghapus file terverifikasi: {e}"))?;
    Ok(true)
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![delete_verified_local_source])
        .run(tauri::generate_context!())
        .expect("error while running PrakosoDrive Tauri application");
}

"""
Konstanta kontrak dan tipe pengecualian yang diselaraskan dengan `shared/contract.yaml`.
"""

from __future__ import annotations

import re
from pathlib import Path

MANIFEST_FILENAME = "ag-manifest.json"
MANIFEST_VERSION = "1.0"
CONTEXT_ARCHIVE_DIR = ".ag-context"
CONTEXT_INDEX_FILENAME = "context-index.json"

TOKEN_WORKSPACE_ROOT = "{{WORKSPACE_ROOT}}"
TOKEN_GEMINI_HOME = "{{GEMINI_HOME}}"

# Default .scaffoldignore sesuai spesifikasi wajib + pengaman kontrak
DEFAULT_SCAFFOLD_IGNORE_PATTERNS: tuple[str, ...] = (
    "node_modules/",
    ".venv/",
    "__pycache__/",
    ".next/",
    "dist/",
    ".dart_tool/",
    "build/",
    ".git/",
    ".env",
    "*.agpack.zip",
    "*.agpack.zip.sha256",
)

# Stack & package manager resmi sesuai shared/contract.yaml
SUPPORTED_STACKS: dict[str, tuple[str, ...]] = {
    "auto": ("auto",),
    "nodejs": ("npm", "pnpm"),
    "python": ("pip", "uv"),
    "flutter": ("dart", "flutter"),
}

# Sub-direktori cache paket lokal pada node Debian 12 (/srv/ag/workspaces/pkg-cache)
NODE_PKG_CACHE_ROOT = Path("/srv/ag/workspaces/pkg-cache")
PKG_CACHE_SUBDIRS: dict[str, str] = {
    "npm": "npm",
    "pnpm": "pnpm-store",
    "pip": "pip",
    "uv": "uv",
    "dart": "pub-cache",
    "flutter": "flutter-cache",
}

# State machine & retry policy
STATE_FAILED_INTEGRITY_HALT = "FAILED_INTEGRITY_HALT"
UNPACK_RETRY_DELAYS_SECONDS: tuple[int, int, int] = (5, 15, 45)

# Guardrail ntfy.sh sesuai shared/contract.yaml
NTFY_DEFAULT_SERVER = "https://ntfy.sh"
NTFY_TOPIC_REGEX = re.compile(r"^[A-Za-z0-9_-]{24,64}$")
NTFY_MAX_MESSAGE_LEN = 280


class ScaffolderError(Exception):
    """Base exception untuk seluruh kesalahan di scaffolder-cli."""


class SecurityViolationError(ScaffolderError):
    """Pelanggaran keamanan (Zip Slip, path traversal, unnormalized path)."""


class ZipSlipError(SecurityViolationError):
    """Terdeteksi entri berbahaya di dalam arsip ZIP (../ atau path absolut)."""


class ArchiveVerificationError(ScaffolderError):
    """Kegagalan verifikasi SHA-256 atau uji integritas arsip ZIP (zip -T)."""


class IntegrityHaltError(ScaffolderError):
    """Kegagalan integritas permanen setelah batas retry habis -> FAILED_INTEGRITY_HALT."""

    def __init__(self, message: str, job_id: str | None = None) -> None:
        super().__init__(message)
        self.job_id = job_id
        self.state = STATE_FAILED_INTEGRITY_HALT

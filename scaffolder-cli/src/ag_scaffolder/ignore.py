"""
Evaluator `.scaffoldignore` untuk menyaring direktori cache/build sebelum pengemasan.
"""

from __future__ import annotations

import fnmatch
from pathlib import Path, PurePosixPath
from typing import Iterable

from .contract import CONTEXT_ARCHIVE_DIR, DEFAULT_SCAFFOLD_IGNORE_PATTERNS

SCAFFOLDIGNORE_FILENAME = ".scaffoldignore"


class ScaffoldIgnoreMatcher:
    """Mencocokkan path relatif proyek terhadap pola default + `.scaffoldignore`."""

    def __init__(self, extra_patterns: Iterable[str] = ()) -> None:
        raw_list = list(DEFAULT_SCAFFOLD_IGNORE_PATTERNS) + list(extra_patterns)
        self.dir_names: set[str] = set()
        self.dir_prefixes: list[str] = []
        self.globs: list[str] = []

        # Selalu abaikan folder staging internal .ag-context jika sempat tertinggal
        self.dir_names.add(CONTEXT_ARCHIVE_DIR)

        for raw in raw_list:
            pat = raw.strip()
            if not pat or pat.startswith("#"):
                continue
            pat = pat.replace("\\", "/")
            if pat.startswith("./"):
                pat = pat[2:]

            if pat.endswith("/**"):
                pat = pat[:-3] + "/"

            if pat.endswith("/"):
                clean = pat.strip("/")
                if "/" not in clean and "*" not in clean and "?" not in clean:
                    self.dir_names.add(clean)
                else:
                    self.dir_prefixes.append(clean)
            else:
                self.globs.append(pat)

    @classmethod
    def from_workspace(
        cls,
        workspace_root: Path,
        extra_patterns: Iterable[str] = (),
    ) -> "ScaffoldIgnoreMatcher":
        custom_lines: list[str] = []
        ignore_file = workspace_root / SCAFFOLDIGNORE_FILENAME
        if ignore_file.is_file():
            custom_lines = ignore_file.read_text(encoding="utf-8", errors="replace").splitlines()
        return cls(list(custom_lines) + list(extra_patterns))

    def is_ignored(self, rel_posix_path: str, is_dir: bool = False) -> bool:
        """Mengembalikan True jika path relatif POSIX harus diabaikan dari arsip."""
        norm = rel_posix_path.replace("\\", "/").strip("/")
        if not norm:
            return False

        parts = PurePosixPath(norm).parts
        # 1. Cek apakah ada komponen direktori yang termasuk daftar dir_names (mis. node_modules)
        dir_parts = parts if is_dir else parts[:-1]
        for seg in dir_parts:
            if seg in self.dir_names:
                return True

        if is_dir and parts[-1] in self.dir_names:
            return True

        # 2. Cek prefix direktori spesifik (mis. apps/web/build/)
        for prefix in self.dir_prefixes:
            if norm == prefix or norm.startswith(prefix + "/"):
                return True

        # 3. Cek pola glob terhadap full relative path maupun basename
        basename = parts[-1]
        for pat in self.globs:
            if "/" in pat:
                if fnmatch.fnmatchcase(norm, pat):
                    return True
            else:
                if fnmatch.fnmatchcase(basename, pat) or fnmatch.fnmatchcase(norm, pat):
                    return True

        return False

    def export_patterns(self) -> list[str]:
        patterns: list[str] = [f"{d}/**" for d in sorted(self.dir_names) if d != CONTEXT_ARCHIVE_DIR]
        patterns.extend(f"{p}/**" for p in self.dir_prefixes)
        patterns.extend(self.globs)
        return patterns

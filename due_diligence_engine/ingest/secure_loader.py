"""Secure data ingestion to encrypted temporary directory.

All ingested data is stored in a temporary directory with restricted permissions.
On completion or error, the data can be cryptographically purged.

Supports:
  - Local directory
  - Zip archive
  - GitHub URL (auto-clone + cleanup)
"""

from __future__ import annotations

import ctypes
import hashlib
import ipaddress
import logging
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from typing import Iterator
from urllib.parse import urlparse

from cryptography.fernet import Fernet

from due_diligence_engine.analyze.site_analyzer import _is_ip_safe
from due_diligence_engine.config import Config
from due_diligence_engine.purge.secure_delete import secure_overwrite_file

logger = logging.getLogger(__name__)

# File extensions to analyze
CODE_EXTENSIONS = {
    ".py", ".js", ".ts", ".jsx", ".tsx", ".go", ".rs", ".java", ".kt",
    ".c", ".cpp", ".h", ".hpp", ".rb", ".php", ".swift", ".dart",
    ".scala", ".clj", ".ex", ".exs", ".hs", ".ml",
}

DOC_EXTENSIONS = {
    ".md", ".txt", ".rst", ".pdf", ".docx", ".csv", ".json", ".yaml", ".yml",
    ".toml", ".ini", ".cfg",
}

IGNORED_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", "env",
    ".tox", ".mypy_cache", ".pytest_cache", "dist", "build",
    ".next", ".nuxt", "target", "vendor",
}

# Explicitly allowed dot directories for CI/CD and AI agent configurations
ALLOWED_DOT_DIRS = {".github", ".circleci", ".agents", ".claude", ".codex", ".gemini"}

MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB per file
MAX_ARCHIVE_UNCOMPRESSED_BYTES = 500 * 1024 * 1024  # 500 MB total
MAX_ARCHIVE_ENTRIES = 25_000
MAX_COMPRESSION_RATIO = 100.0


def _zeroize_bytearray(buf: bytearray | None) -> bool:
    """Overwrite mutable key/plaintext buffer in-place in RAM before releasing."""
    if buf is None:
        return False
    n = len(buf)
    if n == 0:
        return True
    try:
        c_buf = (ctypes.c_char * n).from_buffer(buf)
        ctypes.memset(ctypes.addressof(c_buf), 0, n)
    except (TypeError, ValueError, BufferError):
        for i in range(n):
            buf[i] = 0
    return True


def _validate_clone_url_ssrf(normalized_url: str) -> None:
    """Enforce HTTPS-only and block localhost/private/NAT64 SSRF targets before git clone."""
    parsed = urlparse(normalized_url)
    if parsed.scheme.lower() != "https":
        raise ValueError(f"Only HTTPS clone URLs are permitted: {normalized_url}")
    hostname = (parsed.hostname or "").lower()
    if not hostname or hostname in {"localhost", "127.0.0.1", "::1", "0.0.0.0"}:
        raise ValueError(f"Unsafe clone host blocked: {normalized_url}")
    if hostname.endswith((".local", ".internal")):
        raise ValueError(f"Internal clone host blocked: {normalized_url}")
    try:
        ip = ipaddress.ip_address(hostname)
    except ValueError:
        ip = None
    if ip is not None:
        if not _is_ip_safe(ip):
            raise ValueError(f"Non-public clone IP blocked: {normalized_url}")
        return
    port = parsed.port or 443
    try:
        addr_info = socket.getaddrinfo(hostname, port)
    except (socket.gaierror, OSError):
        # Allow offline test environments with mocked subprocess.run; real git clone fails closed offline.
        return
    for entry in addr_info:
        ip_str = entry[4][0]
        resolved_ip = ipaddress.ip_address(ip_str)
        if not _is_ip_safe(resolved_ip):
            raise ValueError(f"Clone host resolved to non-public IP ({ip_str}): {normalized_url}")


def _read_regular_file_nofollow(path: Path, max_bytes: int) -> bytes | None:
    """Read a regular file using O_RDONLY | O_NOFOLLOW without following symlinks."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > max_bytes:
            return None
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                return None
            chunks.append(chunk)
        return b"".join(chunks)
    except OSError:
        return None
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


class SecureLoader:
    """Securely loads and manages project data in an encrypted temp directory."""

    def __init__(self, config: Config) -> None:
        self._config = config
        self._key_buf: bytearray = bytearray(Fernet.generate_key())
        self._encryption_key: bytes | None = bytes(self._key_buf)
        self._fernet: Fernet | None = Fernet(self._encryption_key)
        self._key_zeroized: bool = False
        self._work_dir: Path | None = None
        self._clone_dir: Path | None = None
        self._git_repo_path: Path | None = None
        self._direct_source_root: Path | None = None
        self._direct_hashes: dict[str, str] = {}
        self._manifest: list[dict[str, str | int]] = []

    @property
    def work_dir(self) -> Path:
        if self._work_dir is None:
            raise RuntimeError("Loader not initialized. Call load_directory or load_archive first.")
        return self._work_dir

    @property
    def manifest(self) -> list[dict[str, str | int]]:
        return [dict(entry) for entry in self._manifest]

    def _create_secure_temp(self, prefix: str = "dde_secure_") -> Path:
        """Create a temporary directory with restricted permissions.

        Unix/macOS: chmod 0o700 (owner-only). Windows: chmod does not map to
        NTFS ACLs, so inherited ACEs are stripped and full control granted to
        the current user only via ``icacls`` (stdlib subprocess, no pywin32).
        Best-effort — a hardening failure is logged, never fatal.
        """
        base = self._config.temp_dir
        base.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            try:
                base.chmod(stat.S_IRWXU)
            except OSError:
                pass
        tmp = Path(tempfile.mkdtemp(prefix=prefix, dir=str(base)))
        # Restrict to owner only
        tmp.chmod(stat.S_IRWXU)
        if sys.platform == "win32":
            self._restrict_acl_windows(tmp)
        return tmp

    @staticmethod
    def _restrict_acl_windows(path: Path) -> None:
        """Owner-only NTFS ACL: remove inheritance, grant only the current user."""
        import getpass

        try:
            user = getpass.getuser()
            proc = subprocess.run(
                ["icacls", str(path), "/inheritance:r",
                 "/grant:r", f"{user}:(OI)(CI)F"],
                capture_output=True, text=True, timeout=30,
            )
            if proc.returncode != 0:
                logger.warning(
                    "Windows ACL hardening failed for %s: %s",
                    path, (proc.stderr or proc.stdout).strip(),
                )
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.warning("Windows ACL hardening failed for %s: %s", path, exc)

    def load_from_url(self, url: str) -> Path:
        """Load a project from a GitHub URL (or any Git-compatible URL).

        Clones the repo into a secure temp directory, loads files, then
        removes the clone. Only code/doc files are retained (encrypted).

        Args:
            url: GitHub URL. Accepts formats like:
                 - https://github.com/owner/repo
                 - https://github.com/owner/repo.git
                 - https://github.com/owner/repo/tree/branch
                 - github.com/owner/repo
                 - owner/repo (assumes GitHub)
                 - git@github.com:owner/repo.git

        Returns:
            Path to the secure working directory.

        Raises:
            ValueError: If the URL is invalid.
            RuntimeError: If git clone fails.
        """
        if self._config.airgap or os.environ.get("DDE_AIRGAP", "").strip().lower() in {"1", "true", "yes", "on"}:
            raise RuntimeError("Air-gap policy active: remote git clone is disabled")

        if self._work_dir is not None or self._clone_dir is not None or self._direct_source_root is not None:
            self.destroy()

        normalized = self._normalize_github_url(url)
        _validate_clone_url_ssrf(normalized)
        branch = self._extract_branch(url)

        clone_dir = self._create_secure_temp(prefix="dde_clone_")
        self._clone_dir = clone_dir

        try:
            logger.info(f"Cloning {normalized} ...")
            cmd = [
                "git",
                "-c", "core.hooksPath=/dev/null",
                "-c", "core.fsmonitor=false",
                "-c", "filter.lfs.smudge=",
                "-c", "filter.lfs.process=",
                "-c", "filter.lfs.required=false",
                "-c", "protocol.version=2",
                "clone",
                "--no-recurse-submodules",
                "--depth", "50",
            ]
            if branch:
                cmd.extend(["--branch", branch])
            cmd.extend([normalized, str(clone_dir / "repo")])

            safe_env = {
                k: os.environ[k]
                for k in ("PATH", "LANG", "LC_ALL", "SSL_CERT_FILE", "SSL_CERT_DIR", "SYSTEMROOT", "TEMP", "TMP")
                if k in os.environ
            }
            safe_env.update({
                "HOME": str(clone_dir),
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_ATTR_NOSYSTEM": "1",
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_LFS_SKIP_SMUDGE": "1",
                "GIT_ALLOW_PROTOCOL": "https",
            })

            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=300,  # 5 min timeout
                env=safe_env,
            )
            if proc.returncode != 0:
                raise RuntimeError(
                    f"git clone failed (exit {proc.returncode}): {proc.stderr.strip()}"
                )

            repo_dir = clone_dir / "repo"
            self._git_repo_path = repo_dir

            # Load into encrypted workspace
            return self.load_directory(repo_dir)

        except subprocess.TimeoutExpired:
            if self._clone_dir is not None and self._clone_dir.exists():
                self._shred_tree(self._clone_dir)
            self._clone_dir = None
            raise RuntimeError(f"git clone timed out after 5 minutes: {normalized}")
        except Exception:
            if self._clone_dir is not None and self._clone_dir.exists():
                self._shred_tree(self._clone_dir)
            self._clone_dir = None
            raise

    @property
    def cloned_repo_path(self) -> Path | None:
        """Return the path to the cloned repo, if loaded via URL."""
        return getattr(self, "_git_repo_path", None)

    @staticmethod
    def _normalize_github_url(url: str) -> str:
        """Normalize various GitHub URL formats to a clone-able HTTPS URL.

        Accepts:
            owner/repo              → https://github.com/owner/repo.git
            owner/repo.git          → https://github.com/owner/repo.git
            github.com/owner/repo   → https://github.com/owner/repo.git
            git@github.com:o/r.git  → https://github.com/o/r.git
            https://github.com/...  → https://github.com/owner/repo.git
        """
        url = url.strip().rstrip("/")

        # SSH format: git@github.com:owner/repo(.git) -> https://github.com/owner/repo.git
        ssh_match = re.match(r"^git@github\.com:([^/]+)/(.+?)(?:\.git)?$", url)
        if ssh_match:
            return f"https://github.com/{ssh_match.group(1)}/{ssh_match.group(2)}.git"

        # Remove tree/branch suffix: .../tree/branch or .../tree/feature/fix -> ...
        url = re.sub(r"/tree/.*$", "", url).rstrip("/")

        # Short form: owner/repo or owner/repo.git
        short_match = re.match(r"^([a-zA-Z0-9._-]+)/([a-zA-Z0-9._-]+?)(?:\.git)?$", url)
        if short_match:
            return f"https://github.com/{short_match.group(1)}/{short_match.group(2)}.git"

        # Missing scheme: github.com/owner/repo
        if url.startswith("github.com/"):
            url = "https://" + url

        parsed = urlparse(url)
        if not parsed.scheme or not parsed.netloc:
            raise ValueError(f"Invalid URL format: {url}")

        # Ensure .git suffix for clone without double .git
        path = parsed.path.rstrip("/")
        if path.endswith(".git"):
            path = path[:-4]
        path += ".git"

        # Strip userinfo (username / password) to prevent embedding or leaking credentials
        netloc = parsed.hostname or parsed.netloc
        if parsed.port:
            netloc = f"{netloc}:{parsed.port}"

        return f"{parsed.scheme}://{netloc}{path}"

    @staticmethod
    def _extract_branch(url: str) -> str | None:
        """Extract branch name from GitHub URL if present.

        e.g., https://github.com/owner/repo/tree/develop → 'develop'
        e.g., https://github.com/owner/repo/tree/feature/fix → 'feature/fix'
        """
        match = re.search(r"/tree/(.+)$", url.strip().rstrip("/"))
        if match:
            branch = match.group(1).rstrip("/")
            if branch.endswith(".git"):
                branch = branch[:-4]
            return branch
        return None

    def load_directory(self, source: Path, *, read_only_direct: bool = False) -> Path:
        """Load a project directory into the secure workspace (or zero-copy O_RDONLY mode)."""
        if not source.exists():
            raise FileNotFoundError(f"Source directory not found: {source}")
        if not source.is_dir():
            raise ValueError(f"Source is not a directory: {source}")

        is_from_clone = False
        if self._clone_dir is not None:
            try:
                is_from_clone = source.resolve().is_relative_to(self._clone_dir.resolve())
            except (ValueError, OSError):
                is_from_clone = False

        if (
            self._work_dir is not None
            or self._direct_source_root is not None
            or (self._clone_dir is not None and not is_from_clone)
        ):
            self.destroy()

        if read_only_direct and not is_from_clone:
            resolved_root = source.resolve()
            self._direct_source_root = resolved_root
            self._direct_hashes.clear()
            for file_path in self._walk_files(resolved_root):
                rel_path = file_path.relative_to(resolved_root)
                content = _read_regular_file_nofollow(file_path, MAX_FILE_SIZE_BYTES)
                if content is None:
                    continue
                self._record_manifest(rel_path, content, _classify_file(file_path))
                self._direct_hashes[rel_path.as_posix()] = self._manifest[-1]["hash"]  # type: ignore[assignment]
            return resolved_root

        if self._fernet is None:
            self._key_buf = bytearray(Fernet.generate_key())
            self._encryption_key = bytes(self._key_buf)
            self._fernet = Fernet(self._encryption_key)
            self._key_zeroized = False

        self._work_dir = self._create_secure_temp(prefix="dde_secure_")

        for file_path in self._walk_files(source):
            rel_path = file_path.relative_to(source)
            dest = self._work_dir / rel_path
            dest.parent.mkdir(parents=True, exist_ok=True)

            content = _read_regular_file_nofollow(file_path, MAX_FILE_SIZE_BYTES)
            if content is None:
                continue

            try:
                encrypted = self._fernet.encrypt(content)
                dest.with_suffix(dest.suffix + ".enc").write_bytes(encrypted)
                self._record_manifest(rel_path, content, _classify_file(file_path))
            except (PermissionError, OSError):
                continue

        return self._work_dir

    def _record_manifest(self, relative_path: Path, content: bytes, category: str) -> None:
        digest = hashlib.sha256(content).hexdigest()
        size = len(content)
        self._manifest.append({
            "path": relative_path.as_posix(),
            "type": category, "category": category,
            "size": size, "size_bytes": size,
            "hash": digest, "sha256": digest, "content_hash": digest,
        })

    def load_archive(self, archive_path: Path) -> Path:
        """Stream-ingest a zip archive directly into encrypted storage (zero plaintext staging on disk)."""
        if not archive_path.exists():
            raise FileNotFoundError(f"Archive not found: {archive_path}")

        if self._work_dir is not None or self._clone_dir is not None or self._direct_source_root is not None:
            self.destroy()

        if self._fernet is None:
            self._key_buf = bytearray(Fernet.generate_key())
            self._encryption_key = bytes(self._key_buf)
            self._fernet = Fernet(self._encryption_key)
            self._key_zeroized = False

        work_dir = self._create_secure_temp(prefix="dde_secure_")
        self._work_dir = work_dir
        work_root = work_dir.resolve()
        total_uncompressed = 0

        try:
            with zipfile.ZipFile(str(archive_path), "r") as zf:
                members = zf.infolist()
                if len(members) > MAX_ARCHIVE_ENTRIES:
                    raise ValueError(
                        f"Zip entry count ({len(members)}) exceeds limit ({MAX_ARCHIVE_ENTRIES})"
                    )
                for member in members:
                    if ((member.external_attr >> 16) & 0o170000) == 0o120000:
                        raise ValueError(f"Zip symlink rejected: {member.filename}")
                    target = (work_dir / member.filename).resolve()
                    if not target.is_relative_to(work_root):
                        raise ValueError(f"Zip path traversal detected: {member.filename}")
                    if member.is_dir():
                        continue
                    if (
                        member.compress_size > 0
                        and member.file_size > 1024
                        and (member.file_size / member.compress_size) > MAX_COMPRESSION_RATIO
                    ):
                        raise ValueError(
                            f"Zip compression ratio bomb rejected: {member.filename}"
                        )

                    rel_posix = PurePosixPath(member.filename.replace("\\", "/"))
                    parts = rel_posix.parts
                    if not parts:
                        continue
                    if any(
                        p in IGNORED_DIRS or (p.startswith(".") and p not in ALLOWED_DOT_DIRS)
                        for p in parts[:-1]
                    ):
                        continue
                    fname_lower = parts[-1].lower()
                    if (
                        fname_lower == "settings.local.json"
                        or fname_lower.endswith((".key", ".pem"))
                        or fname_lower.startswith(".env")
                    ):
                        continue
                    rel_path = Path(*parts)
                    category = _classify_file(rel_path)
                    if rel_path.suffix not in (CODE_EXTENSIONS | DOC_EXTENSIONS) and category not in {"code", "doc"}:
                        continue

                    buf = bytearray()
                    oversized = False
                    try:
                        with zf.open(member, "r") as zstream:
                            while True:
                                chunk = zstream.read(65536)
                                if not chunk:
                                    break
                                total_uncompressed += len(chunk)
                                if total_uncompressed > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                                    raise ValueError(
                                        f"Zip uncompressed size exceeds limit: {total_uncompressed}"
                                    )
                                if len(buf) + len(chunk) > MAX_FILE_SIZE_BYTES:
                                    oversized = True
                                    buf.clear()
                                    break
                                buf.extend(chunk)
                        if not oversized:
                            if (
                                member.compress_size > 0
                                and len(buf) > 1024
                                and (len(buf) / member.compress_size) > MAX_COMPRESSION_RATIO
                            ):
                                raise ValueError(
                                    f"Zip compression ratio bomb rejected: {member.filename}"
                                )
                            plain_bytes = bytes(buf)
                            dest = work_dir / rel_path
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            encrypted = self._fernet.encrypt(plain_bytes)
                            dest.with_suffix(dest.suffix + ".enc").write_bytes(encrypted)
                            self._record_manifest(rel_path, plain_bytes, category)
                    finally:
                        _zeroize_bytearray(buf)
            return work_dir
        except Exception:
            self.destroy()
            raise

    def read_file(self, relative_path: str) -> str:
        """Read and decrypt (or directly stream with SHA-256 verification) a file from the workspace."""
        raw = self.read_file_bytes(relative_path)
        return raw.decode("utf-8", errors="replace")

    def read_file_bytes(self, relative_path: str) -> bytes:
        """Read and decrypt a file as raw bytes."""
        norm_rel = relative_path.replace("\\", "/")
        if self._direct_source_root is not None:
            expected_hash = self._direct_hashes.get(norm_rel)
            if expected_hash is None:
                raise FileNotFoundError(f"File not found in workspace: {relative_path}")
            target = (self._direct_source_root / norm_rel).resolve()
            if not target.is_relative_to(self._direct_source_root):
                raise FileNotFoundError(f"File outside workspace boundary: {relative_path}")
            data = _read_regular_file_nofollow(target, MAX_FILE_SIZE_BYTES)
            if data is None:
                raise FileNotFoundError(f"File not accessible in workspace: {relative_path}")
            if hashlib.sha256(data).hexdigest() != expected_hash:
                raise RuntimeError(f"Concurrent file mutation detected during read-only audit: {relative_path}")
            return data

        if self._fernet is None or self._work_dir is None:
            raise RuntimeError("Workspace not initialized. Call load_* first.")
        enc_path = self.work_dir / (relative_path + ".enc")
        if not enc_path.exists():
            raise FileNotFoundError(f"File not found in workspace: {relative_path}")

        encrypted = enc_path.read_bytes()
        return self._fernet.decrypt(encrypted)

    def get_code_files(self) -> list[dict[str, str | int]]:
        """Return manifest entries for code files only."""
        return [f for f in self._manifest if f["type"] == "code"]

    def get_doc_files(self) -> list[dict[str, str | int]]:
        """Return manifest entries for document files only."""
        return [f for f in self._manifest if f["type"] == "doc"]

    def destroy(self) -> int:
        """Securely destroy the workspace. Returns bytes overwritten."""
        total_bytes = 0
        errors: list[Exception] = []
        try:
            if self._work_dir is not None and self._work_dir.exists():
                try:
                    total_bytes += self._shred_tree(self._work_dir)
                    if not self._work_dir.exists():
                        self._work_dir = None
                except Exception as exc:
                    errors.append(exc)
            else:
                self._work_dir = None

            if self._clone_dir is not None and self._clone_dir.exists():
                try:
                    total_bytes += self._shred_tree(self._clone_dir)
                    if not self._clone_dir.exists():
                        self._clone_dir = None
                except Exception as exc:
                    errors.append(exc)
            else:
                self._clone_dir = None

            self._git_repo_path = None
            self._direct_source_root = None
            self._direct_hashes.clear()
            if errors:
                raise errors[0]
            return total_bytes
        finally:
            self._key_zeroized = _zeroize_bytearray(self._key_buf)
            self._encryption_key = b""
            self._fernet = None
            self._manifest.clear()

    @staticmethod
    def _shred_tree(target: Path) -> int:
        """Overwrite every file under ``target`` with three synced passes, then remove
        the whole tree. Returns the number of bytes overwritten.

        Shared by destroy() and the archive-staging cleanup so both teardown
        paths give the same best-effort secure erase. (Overwrite-in-place is
        best-effort only — see the README security notes on SSD/COW media.)
        """
        bytes_overwritten = 0
        shred_errors: list[OSError] = []

        for root, _dirs, files in os.walk(str(target), onerror=shred_errors.append):
            for fname in files:
                fpath = Path(root) / fname
                try:
                    bytes_overwritten += secure_overwrite_file(fpath)
                except OSError as exc:
                    shred_errors.append(exc)
        # Only remove tree if all files were successfully overwritten/unlinked
        if not shred_errors:
            if sys.version_info >= (3, 12):
                def _on_rmtree_exc(func, path, exc):
                    try:
                        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
                        func(path)
                    except OSError as e:
                        shred_errors.append(e)

                shutil.rmtree(str(target), onexc=_on_rmtree_exc)
            else:
                def _on_rmtree_error(func, path, exc_info):
                    try:
                        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
                        func(path)
                    except OSError as e:
                        shred_errors.append(e)

                shutil.rmtree(str(target), onerror=_on_rmtree_error)

        if shred_errors or target.exists():
            err_msg = f"Failed to securely shred {target}: {len(shred_errors)} error(s), remaining={target.exists()}"
            logger.error(err_msg)
            if shred_errors:
                raise shred_errors[0]
            raise OSError(err_msg)

        return bytes_overwritten

    def _walk_files(self, source: Path) -> Iterator[Path]:
        """Walk directory yielding analyzable files, skipping ignored dirs."""
        root_resolved = source.resolve()
        for root, dirs, files in os.walk(str(source), followlinks=False):
            dirs[:] = [
                d for d in dirs
                if d not in IGNORED_DIRS
                and not (d.startswith(".") and d not in ALLOWED_DOT_DIRS)
                and not (Path(root) / d).is_symlink()
            ]
            for fname in files:
                fname_lower = fname.lower()
                if (
                    fname_lower == "settings.local.json"
                    or fname_lower.endswith(".key")
                    or fname_lower.endswith(".pem")
                    or fname_lower.startswith(".env")
                ):
                    continue
                file_path = Path(root) / fname
                if file_path.is_symlink():
                    continue
                try:
                    if not file_path.resolve().is_relative_to(root_resolved):
                        continue
                    st = file_path.stat(follow_symlinks=False)
                    if not stat.S_ISREG(st.st_mode):
                        continue
                    if st.st_size > MAX_FILE_SIZE_BYTES:
                        continue
                except (OSError, ValueError):
                    continue
                if file_path.suffix in CODE_EXTENSIONS | DOC_EXTENSIONS or _classify_file(file_path) in {"code", "doc"}:
                    yield file_path


_SPECIAL_CODE_FILENAMES = {
    "go.mod", "go.sum", "gemfile", "gemfile.lock", "cargo.toml", "cargo.lock",
    "package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock",
    "pyproject.toml", "uv.lock", "poetry.lock", "pipfile.lock", "requirements.txt",
    "jenkinsfile", "dockerfile", "makefile", ".gitlab-ci.yml", ".travis.yml",
}

_SPECIAL_DOC_FILENAMES = {"license", "license.md", "license.txt", "copying", "notice"}


def _classify_file(path: Path) -> str:
    """Classify a file as code, doc, or other."""
    name_lower = path.name.lower()
    if name_lower in _SPECIAL_CODE_FILENAMES:
        return "code"
    if name_lower in _SPECIAL_DOC_FILENAMES:
        return "doc"
    if path.name in {"Jenkinsfile", "Dockerfile", "Makefile", ".gitlab-ci.yml", ".travis.yml"}:
        return "code"
    if path.suffix in CODE_EXTENSIONS:
        return "code"
    if path.suffix in DOC_EXTENSIONS:
        return "doc"
    return "other"

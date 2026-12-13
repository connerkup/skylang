"""Ephemeral PostgreSQL 16 cluster/database manager for isolated benchmark trials."""

from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import urllib.parse
import uuid
from typing import Iterator, Optional


def find_pg_bin(tool: str) -> Optional[Path]:
    found = shutil.which(tool)
    if found:
        return Path(found)
    ext = ".exe" if os.name == "nt" else ""
    for candidate_dir in (
        Path(r"C:\Program Files\PostgreSQL\16\bin"),
        Path("/usr/lib/postgresql/16/bin"),
        Path("/opt/homebrew/opt/postgresql@16/bin"),
    ):
        cand = candidate_dir / f"{tool}{ext}"
        if cand.is_file():
            return cand
    return None


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _run_psql(psql_bin: Path, url: str, sql: str) -> None:
    proc = subprocess.run(
        [str(psql_bin), "-X", "-v", "ON_ERROR_STOP=1", "-d", url, "-c", sql],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"psql failed ({proc.returncode}): {proc.stderr or proc.stdout}")


def _replace_db_name(url: str, db_name: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, f"/{db_name}", parsed.query, parsed.fragment))


class EphemeralPostgres:
    """Provides an isolated PostgreSQL 16 database URL and cleans up automatically."""

    def __init__(self, base_url: Optional[str] = None) -> None:
        self.base_url = base_url if base_url is not None else os.environ.get("LX_DATABASE_URL")
        self.database_url: str = ""
        self._admin_url: Optional[str] = None
        self._isolated_db: Optional[str] = None
        self._cluster_dir: Optional[Path] = None
        self._pg_ctl: Optional[Path] = None
        self._psql: Optional[Path] = find_pg_bin("psql")

    def __enter__(self) -> str:
        if self.base_url:
            self._admin_url = self.base_url
            if self._psql is None:
                # No psql binary to create isolated DB; use caller-provided URL directly.
                self.database_url = self.base_url
                return self.database_url
            db_name = f"lg_{uuid.uuid4().hex[:12]}"
            _run_psql(self._psql, self.base_url, f"CREATE DATABASE {db_name};")
            self._isolated_db = db_name
            self.database_url = _replace_db_name(self.base_url, db_name)
            return self.database_url

        initdb = find_pg_bin("initdb")
        pg_ctl = find_pg_bin("pg_ctl")
        if initdb is None or pg_ctl is None or self._psql is None:
            raise RuntimeError("PostgreSQL 16 binaries (initdb, pg_ctl, psql) are required when LX_DATABASE_URL is unset")

        self._pg_ctl = pg_ctl
        self._cluster_dir = Path(tempfile.mkdtemp(prefix="skylang_pg16_"))
        data_dir = self._cluster_dir / "data"
        log_file = self._cluster_dir / "postgres.log"
        port = _pick_free_port()

        init_proc = subprocess.run(
            [str(initdb), "-D", str(data_dir), "-U", "lx", "-A", "trust", "--encoding=UTF8", "--no-locale"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if init_proc.returncode != 0:
            raise RuntimeError(f"initdb failed: {init_proc.stderr or init_proc.stdout}")

        opts = f"-p {port} -h 127.0.0.1"
        if os.name != "nt":
            opts += " -k ''"
        # On Windows, background postgres.exe inherits open pipe handles from pg_ctl,
        # which blocks subprocess.run(capture_output=True) forever waiting for EOF.
        start_proc = subprocess.run(
            [str(pg_ctl), "-D", str(data_dir), "-l", str(log_file), "-o", opts, "-w", "start"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            timeout=60,
            check=False,
        )
        if start_proc.returncode != 0:
            log_tail = log_file.read_text(encoding="utf-8", errors="replace") if log_file.is_file() else ""
            raise RuntimeError(f"pg_ctl start failed ({start_proc.returncode}):\n{log_tail}")

        admin_url = f"postgresql://lx@127.0.0.1:{port}/postgres"
        self._admin_url = admin_url
        _run_psql(self._psql, admin_url, "CREATE DATABASE ledgerguard;")
        self.database_url = f"postgresql://lx@127.0.0.1:{port}/ledgerguard"
        return self.database_url

    @contextmanager
    def fresh_database(self) -> Iterator[str]:
        """Yield a fresh isolated database on the active cluster and drop it on exit."""
        if self._psql is None or self._admin_url is None:
            yield self.database_url
            return
        db_name = f"lg_{uuid.uuid4().hex[:12]}"
        _run_psql(self._psql, self._admin_url, f"CREATE DATABASE {db_name};")
        try:
            yield _replace_db_name(self._admin_url, db_name)
        finally:
            try:
                _run_psql(
                    self._psql,
                    self._admin_url,
                    f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{db_name}' AND pid <> pg_backend_pid();",
                )
                _run_psql(self._psql, self._admin_url, f"DROP DATABASE IF EXISTS {db_name};")
            except Exception:
                pass

    def __exit__(self, _exc_type, _exc, _tb) -> None:
        if self._isolated_db and self.base_url and self._psql is not None:
            try:
                _run_psql(
                    self._psql,
                    self.base_url,
                    f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{self._isolated_db}' AND pid <> pg_backend_pid();",
                )
                _run_psql(self._psql, self.base_url, f"DROP DATABASE IF EXISTS {self._isolated_db};")
            except Exception:
                pass
        if self._cluster_dir is not None and self._pg_ctl is not None:
            data_dir = self._cluster_dir / "data"
            if data_dir.is_dir():
                subprocess.run(
                    [str(self._pg_ctl), "-D", str(data_dir), "-m", "immediate", "stop"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                    timeout=30,
                    check=False,
                )
            shutil.rmtree(self._cluster_dir, ignore_errors=True)

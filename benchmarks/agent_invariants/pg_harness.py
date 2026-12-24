"""Ephemeral PostgreSQL 16 cluster/database manager for isolated benchmark trials."""

from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import urllib.parse
import uuid
from typing import Iterator, Optional

PG_MAJOR_VERSION = 16


def find_pg_bin(tool: str, *, search_path: str | None = None) -> Optional[Path]:
    found = shutil.which(tool, path=search_path)
    if search_path is not None and found and not Path(found).is_absolute():
        found = None
    if found:
        cand = Path(found)
        if cand.is_file():
            return cand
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


def _verify_pg16_binary(bin_path: Path) -> None:
    proc = subprocess.run(
        [str(bin_path), "--version"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"failed to probe PostgreSQL version from {bin_path}: {proc.stderr or proc.stdout}")
    m = re.search(r"\b(\d+)(?:\.\d+)?\b", proc.stdout.strip())
    if not m or int(m.group(1)) != PG_MAJOR_VERSION:
        raise RuntimeError(
            f"PostgreSQL {PG_MAJOR_VERSION} is required, found `{proc.stdout.strip()}` at {bin_path}"
        )


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _run_psql(psql_bin: Path, url: str, sql: str) -> str:
    proc = subprocess.run(
        [str(psql_bin), "-X", "-At", "-v", "ON_ERROR_STOP=1", "-d", url, "-c", sql],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"psql failed ({proc.returncode}): {proc.stderr or proc.stdout}")
    return proc.stdout.strip()


def _verify_server_pg16(psql_bin: Path, url: str) -> None:
    out = _run_psql(psql_bin, url, "SELECT current_setting('server_version_num')::int / 10000;")
    try:
        major = int(out.splitlines()[-1].strip())
    except Exception as exc:
        raise RuntimeError(f"could not determine PostgreSQL major version: {out!r}") from exc
    if major != PG_MAJOR_VERSION:
        raise RuntimeError(f"PostgreSQL server must be major version {PG_MAJOR_VERSION}, got {major}")


def _replace_db_name(url: str, db_name: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, f"/{db_name}", parsed.query, parsed.fragment))


class EphemeralPostgres:
    """Provides an isolated PostgreSQL 16 database URL and cleans up automatically."""

    def __init__(self, base_url: Optional[str] = None, *, secure: bool = False,
                 search_path: str | None = None) -> None:
        if secure and base_url:
            raise ValueError("Restricted trials require a private PostgreSQL cluster")
        self.secure = secure
        self.base_url = None if secure else (
            base_url if base_url is not None else os.environ.get("LX_DATABASE_URL")
        )
        self.database_url: str = ""
        self._admin_url: Optional[str] = None
        self._isolated_db: Optional[str] = None
        self._cluster_dir: Optional[Path] = None
        self._pg_ctl: Optional[Path] = None
        self._search_path = search_path
        self._psql: Optional[Path] = find_pg_bin("psql", search_path=search_path)

    def _cleanup_cluster(self) -> None:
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
        if self._cluster_dir is not None:
            shutil.rmtree(self._cluster_dir, ignore_errors=True)
            self._cluster_dir = None

    def __enter__(self) -> str:
        if self._psql is None:
            raise RuntimeError("PostgreSQL 16 `psql` binary is required for database isolation")
        _verify_pg16_binary(self._psql)

        if self.base_url:
            _verify_server_pg16(self._psql, self.base_url)
            self._admin_url = self.base_url
            db_name = f"lg_{uuid.uuid4().hex[:12]}"
            _run_psql(self._psql, self.base_url, f"CREATE DATABASE {db_name};")
            self._isolated_db = db_name
            self.database_url = _replace_db_name(self.base_url, db_name)
            return self.database_url

        initdb = find_pg_bin("initdb", search_path=self._search_path)
        pg_ctl = find_pg_bin("pg_ctl", search_path=self._search_path)
        postgres_bin = find_pg_bin("postgres", search_path=self._search_path)
        if initdb is None or pg_ctl is None or postgres_bin is None:
            raise RuntimeError(
                "PostgreSQL 16 binaries (postgres, initdb, pg_ctl, psql) are required when LX_DATABASE_URL is unset"
            )
        _verify_pg16_binary(postgres_bin)
        _verify_pg16_binary(initdb)

        self._pg_ctl = pg_ctl
        self._cluster_dir = Path(tempfile.mkdtemp(prefix="skylang_pg16_"))
        data_dir = self._cluster_dir / "data"
        log_file = self._cluster_dir / "postgres.log"
        port = _pick_free_port()

        try:
            auth_options = ["-A", "trust"]
            admin_credentials = "lx"
            if self.secure:
                password_file = self._cluster_dir / "init-password"
                password = secrets.token_hex(32)
                password_file.write_text(password + "\n", encoding="ascii")
                auth_options = ["-A", "scram-sha-256", "--pwfile", str(password_file)]
                admin_credentials = f"lx:{password}"
            init_proc = subprocess.run(
                [str(initdb), "-D", str(data_dir), "-U", "lx", *auth_options, "--encoding=UTF8", "--no-locale"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            if self.secure:
                password_file.unlink()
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

            admin_url = f"postgresql://{admin_credentials}@127.0.0.1:{port}/postgres"
            _verify_server_pg16(self._psql, admin_url)
            self._admin_url = admin_url
            if self.secure:
                _run_psql(self._psql, admin_url, "REVOKE CONNECT ON DATABASE postgres, template1 FROM PUBLIC;")
                self.database_url = admin_url
            else:
                _run_psql(self._psql, admin_url, "CREATE DATABASE ledgerguard;")
                self.database_url = f"postgresql://lx@127.0.0.1:{port}/ledgerguard"
            return self.database_url
        except Exception:
            self._cleanup_cluster()
            raise

    @contextmanager
    def fresh_database(self) -> Iterator[str]:
        """Yield a fresh isolated database on the active cluster and drop it on exit."""
        if self._psql is None or self._admin_url is None:
            raise RuntimeError("EphemeralPostgres must be entered with valid `psql` before creating fresh databases")
        db_name = f"lg_{uuid.uuid4().hex[:12]}"
        owner = ""
        if self.secure:
            password = secrets.token_hex(32)
            _run_psql(self._psql, self._admin_url, f"CREATE ROLE {db_name} LOGIN PASSWORD '{password}';")
            owner = f" OWNER {db_name}"
        db_url = _replace_db_name(self._admin_url, db_name)
        try:
            _run_psql(self._psql, self._admin_url, f"CREATE DATABASE {db_name}{owner};")
            if self.secure:
                _run_psql(self._psql, self._admin_url, f"REVOKE CONNECT ON DATABASE {db_name} FROM PUBLIC;")
                server = urllib.parse.urlsplit(db_url).netloc.rsplit("@", 1)[-1]
                db_url = f"postgresql://{db_name}:{password}@{server}/{db_name}"
            yield db_url
        finally:
            try:
                _run_psql(
                    self._psql,
                    self._admin_url,
                    f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{db_name}' AND pid <> pg_backend_pid();",
                )
                _run_psql(self._psql, self._admin_url, f"DROP DATABASE IF EXISTS {db_name};")
                if self.secure:
                    _run_psql(self._psql, self._admin_url, f"DROP ROLE IF EXISTS {db_name};")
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
        self._cleanup_cluster()

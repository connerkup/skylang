"""Sound content-addressed Z3 proof cache for Loom transitions and Forge kernels."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import fields as dc_fields, is_dataclass
from decimal import Decimal
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import threading
from typing import Any, Dict, List, Optional, Tuple

import z3

CACHE_FORMAT_VERSION = "v0.2.3"
_MISSING = object()


@lru_cache(maxsize=1)
def _verifier_source_digest() -> str:
    """Digest core verifier and checker sources so code edits invalidate disk cache entries."""
    here = Path(__file__).resolve().parent
    targets = (
        here / "smt.py",
        here / "symbolic.py",
        here.parents[1] / "kernel_e3" / "certificate.py",
    )
    h = hashlib.sha256()
    for p in targets:
        h.update(p.name.encode("utf-8"))
        try:
            h.update(p.read_bytes())
        except OSError:
            h.update(b"<missing>")
    return h.hexdigest()


def _canonicalize(obj: Any) -> Any:
    if obj is None or isinstance(obj, (str, bool, int)):
        return obj
    if isinstance(obj, Decimal):
        return {"__decimal__": format(obj, "f")}
    if isinstance(obj, (list, tuple)):
        return [_canonicalize(item) for item in obj]
    if isinstance(obj, set):
        return sorted(_canonicalize(item) for item in obj)
    if isinstance(obj, dict):
        return {str(k): _canonicalize(v) for k, v in sorted(obj.items(), key=lambda kv: str(kv[0]))}
    if is_dataclass(obj) and not isinstance(obj, type):
        out: Dict[str, Any] = {"__type__": type(obj).__name__}
        for f in dc_fields(obj):
            if not f.compare:
                continue
            out[f.name] = _canonicalize(getattr(obj, f.name))
        # ForgeJointDecl stores resolved_z_module with compare=False; hash it explicitly so
        # any edit to a linked .z file invalidates cached Loom obligations.
        if hasattr(obj, "resolved_z_module"):
            out["__resolved_z_module__"] = _canonicalize(getattr(obj, "resolved_z_module"))
        return out
    return str(obj)


def canonical_hash(payload: Any) -> str:
    encoded = json.dumps(_canonicalize(payload), sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


def compute_system_context_digest(system: Any) -> str:
    return canonical_hash(
        {
            "version": CACHE_FORMAT_VERSION,
            "verifier": _verifier_source_digest(),
            "z3": z3.get_version_string(),
            "system": system.name,
            "refines": getattr(system, "refines", None),
            "dof_spec": getattr(system, "dof_spec", None),
            "entities": system.entities,
            "records": getattr(system, "records", []),
            "principals": getattr(system, "principals", []),
            "policies": getattr(system, "policies", []),
            "relations": getattr(system, "relations", []),
            "refinements": getattr(system, "refinements", []),
            "defs": getattr(system, "defs", []),
            "adts": getattr(system, "adts", []),
            "abstract_contracts": getattr(system, "abstract_contracts", []),
            "forge_joints": getattr(system, "forge_joints", []),
            "seams": getattr(system, "seams", []),
            "workflows": getattr(system, "workflows", []),
            "collapses": getattr(system, "collapses", []),
            "fabric_decls": [
                (
                    fd,
                    getattr(getattr(fd, "resolved_meta", None), "source_sha256", ""),
                )
                for fd in getattr(system, "fabric_decls", [])
            ],
        }
    )


def compute_transition_key(system_digest: str, transition: Any) -> str:
    return canonical_hash(
        {
            "ctx": system_digest,
            "contract": transition.contract,
            "params": transition.params,
            "param_type_args": getattr(transition, "param_type_args", {}),
            "operations": transition.operations,
            "guarantees": transition.guarantees,
            "guarantee_scope": getattr(transition, "guarantee_scope", "contract"),
            "idempotency_param": getattr(transition, "idempotency_param", None),
            "modifiers": getattr(transition, "modifiers", []),
            "ensures_exprs": getattr(transition, "ensures_exprs", []),
            "is_query": getattr(transition, "is_query", False),
            "return_type": getattr(transition, "return_type", ""),
        }
    )


def compute_forge_key(z_module: Any, sigs: List[Any]) -> str:
    return canonical_hash(
        {
            "version": CACHE_FORMAT_VERSION,
            "verifier": _verifier_source_digest(),
            "z3": z3.get_version_string(),
            "z_module": z_module,
            "sigs": sigs,
        }
    )


def default_cache_dir() -> Path:
    explicit = os.environ.get("SKYLANG_CACHE_DIR")
    if explicit:
        return Path(explicit)
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        return base / "skylang" / "proof_cache"
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg) if xdg else (Path.home() / ".cache")
    return base / "skylang" / "proof_cache"


def default_cache_path() -> Path:
    return default_cache_dir()


def _ensure_private_cache_dir(cache_dir: Path) -> Optional[Path]:
    """Create and validate a private per-user cache directory; return None if unsafe."""
    try:
        cache_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError:
        if os.name == "nt" or os.environ.get("SKYLANG_CACHE_DIR"):
            return None
        cache_dir = Path(tempfile.gettempdir()) / f"skylang-cache-{os.getuid()}"
        try:
            cache_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        except OSError:
            return None
    if os.name != "nt":
        try:
            st = os.lstat(cache_dir)
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
                return None
            if st.st_uid != os.getuid():
                return None
            if (st.st_mode & 0o077) != 0:
                os.chmod(cache_dir, 0o700)
        except OSError:
            return None
    return cache_dir


class ProofCache:
    """Bounded LRU proof cache backed by O(1) per-key content-addressed JSON files."""

    def __init__(self, max_entries: int = 2048, *, persistent: bool = False):
        self.max_entries = max_entries
        self.persistent = persistent
        self._lock = threading.RLock()
        self._store: OrderedDict[str, List[Dict[str, Any]]] = OrderedDict()
        self._witnesses: OrderedDict[str, Optional[Tuple[Dict[str, Any], List[str]]]] = OrderedDict()

    def _entry_path(self, kind: str, key: str) -> Optional[Path]:
        if not self.persistent:
            return None
        cdir = _ensure_private_cache_dir(default_cache_dir())
        if cdir is None:
            return None
        return cdir / f"skylang_proof_cache_{CACHE_FORMAT_VERSION}_{kind}_{key}.json"

    def _write_once(self, path: Path, payload: Dict[str, Any]) -> None:
        if path.exists():
            return
        try:
            fd, tmp_name = tempfile.mkstemp(prefix=".skylang_cache_", suffix=".tmp", dir=str(path.parent))
            try:
                if os.name != "nt":
                    try:
                        os.chmod(tmp_name, 0o600)
                    except OSError:
                        pass
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(payload, handle, separators=(",", ":"))
                os.replace(tmp_name, path)
            except Exception:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
        except OSError:
            pass

    def _read_json(self, path: Path) -> Optional[Dict[str, Any]]:
        if not path.is_file():
            return None
        try:
            if os.name != "nt":
                st = os.lstat(path)
                if stat.S_ISLNK(st.st_mode) or st.st_uid != os.getuid():
                    return None
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None
        if not isinstance(raw, dict):
            return None
        if raw.get("version") != CACHE_FORMAT_VERSION or raw.get("z3") != z3.get_version_string():
            return None
        return raw

    @staticmethod
    def _clone_obligations(entry: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return [
            {
                "contract": o["contract"],
                "entity": o["entity"],
                "invariant": o["invariant"],
                "formula": o["formula"],
                "status": o["status"],
                "counterexample": dict(o.get("counterexample", {})),
            }
            for o in entry
        ]

    def get(self, key: str) -> Optional[List[Dict[str, Any]]]:
        with self._lock:
            entry = self._store.get(key)
            if entry is not None:
                self._store.move_to_end(key)
                return self._clone_obligations(entry)
            path = self._entry_path("ob", key)
            if path is not None:
                raw = self._read_json(path)
                obs = raw.get("obligations") if raw is not None else None
                if isinstance(obs, list):
                    self._store[key] = obs
                    self._store.move_to_end(key)
                    while len(self._store) > self.max_entries:
                        self._store.popitem(last=False)
                    return self._clone_obligations(obs)
            return None

    def put(self, key: str, obligations: List[Any]) -> None:
        serialized = [
            {
                "contract": o.contract,
                "entity": o.entity,
                "invariant": o.invariant,
                "formula": o.formula,
                "status": o.status,
                "counterexample": dict(o.counterexample),
            }
            for o in obligations
        ]
        with self._lock:
            self._store[key] = serialized
            self._store.move_to_end(key)
            while len(self._store) > self.max_entries:
                self._store.popitem(last=False)
            path = self._entry_path("ob", key)
            if path is not None:
                self._write_once(
                    path,
                    {
                        "version": CACHE_FORMAT_VERSION,
                        "z3": z3.get_version_string(),
                        "obligations": serialized,
                    },
                )

    def get_witness(self, key: str) -> Any:
        with self._lock:
            if key in self._witnesses:
                self._witnesses.move_to_end(key)
                val = self._witnesses[key]
                return None if val is None else (dict(val[0]), list(val[1]))
            path = self._entry_path("wt", key)
            if path is not None:
                raw = self._read_json(path)
                if raw is not None and "witness" in raw:
                    w = raw["witness"]
                    parsed: Optional[Tuple[Dict[str, Any], List[str]]]
                    if w is None:
                        parsed = None
                    elif isinstance(w, list) and len(w) == 2 and isinstance(w[0], dict) and isinstance(w[1], list):
                        parsed = (w[0], [str(x) for x in w[1]])
                    else:
                        return _MISSING
                    self._witnesses[key] = parsed
                    self._witnesses.move_to_end(key)
                    while len(self._witnesses) > self.max_entries:
                        self._witnesses.popitem(last=False)
                    return None if parsed is None else (dict(parsed[0]), list(parsed[1]))
            return _MISSING

    def put_witness(self, key: str, value: Optional[Tuple[Dict[str, Any], List[str]]]) -> None:
        with self._lock:
            stored = None if value is None else (dict(value[0]), list(value[1]))
            self._witnesses[key] = stored
            self._witnesses.move_to_end(key)
            while len(self._witnesses) > self.max_entries:
                self._witnesses.popitem(last=False)
            path = self._entry_path("wt", key)
            if path is not None:
                self._write_once(
                    path,
                    {
                        "version": CACHE_FORMAT_VERSION,
                        "z3": z3.get_version_string(),
                        "witness": None if stored is None else [stored[0], stored[1]],
                    },
                )

    def clear(self) -> None:
        with self._lock:
            self._store.clear()
            self._witnesses.clear()
            if self.persistent:
                cdir = default_cache_dir()
                if cdir.is_dir():
                    for f in cdir.glob("skylang_proof_cache_*.json"):
                        try:
                            f.unlink(missing_ok=True)
                        except OSError:
                            pass

    def __len__(self) -> int:
        with self._lock:
            return len(self._store)


DEFAULT_PROOF_CACHE = ProofCache(persistent=True)


def clear_proof_cache() -> None:
    DEFAULT_PROOF_CACHE.clear()

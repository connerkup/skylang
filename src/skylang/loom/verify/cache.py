"""Sound content-addressed Z3 proof cache for Loom transitions and Forge kernels."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import fields as dc_fields, is_dataclass
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
from typing import Any, Dict, List, Optional, Tuple

import z3

CACHE_FORMAT_VERSION = "v0.2.2"
_MISSING = object()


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
            "operations": transition.operations,
            "guarantees": transition.guarantees,
            "is_query": getattr(transition, "is_query", False),
            "return_type": getattr(transition, "return_type", ""),
        }
    )


def compute_forge_key(z_module: Any, sigs: List[Any]) -> str:
    return canonical_hash(
        {
            "version": CACHE_FORMAT_VERSION,
            "z3": z3.get_version_string(),
            "z_module": z_module,
            "sigs": sigs,
        }
    )


def default_cache_path() -> Path:
    base = Path(os.environ.get("SKYLANG_CACHE_DIR") or tempfile.gettempdir())
    return base / f"skylang_proof_cache_{CACHE_FORMAT_VERSION}.json"


class ProofCache:
    """Bounded LRU proof cache mapping canonical AST hashes to Z3 obligations and witnesses."""

    def __init__(self, max_entries: int = 2048, *, persistent: bool = False):
        self.max_entries = max_entries
        self.persistent = persistent
        self._lock = threading.RLock()
        self._store: OrderedDict[str, List[Dict[str, Any]]] = OrderedDict()
        self._witnesses: OrderedDict[str, Optional[Tuple[Dict[str, Any], List[str]]]] = OrderedDict()
        self._loaded_path: Optional[Path] = None

    def _active_path(self) -> Optional[Path]:
        return default_cache_path() if self.persistent else None

    def _ensure_loaded(self) -> None:
        path = self._active_path()
        if path is None or self._loaded_path == path:
            return
        self._loaded_path = path
        self._store.clear()
        self._witnesses.clear()
        if not path.is_file():
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(raw, dict) or raw.get("version") != CACHE_FORMAT_VERSION:
            return
        if raw.get("z3") != z3.get_version_string():
            return
        obs = raw.get("obligations")
        if isinstance(obs, dict):
            for k, v in obs.items():
                if isinstance(k, str) and isinstance(v, list):
                    self._store[k] = v
        wits = raw.get("witnesses")
        if isinstance(wits, dict):
            for k, v in wits.items():
                if not isinstance(k, str):
                    continue
                if v is None:
                    self._witnesses[k] = None
                elif isinstance(v, list) and len(v) == 2 and isinstance(v[0], dict) and isinstance(v[1], list):
                    self._witnesses[k] = (v[0], [str(x) for x in v[1]])
        while len(self._store) > self.max_entries:
            self._store.popitem(last=False)
        while len(self._witnesses) > self.max_entries:
            self._witnesses.popitem(last=False)

    def _flush(self) -> None:
        path = self._active_path()
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "version": CACHE_FORMAT_VERSION,
                "z3": z3.get_version_string(),
                "obligations": dict(self._store),
                "witnesses": {
                    k: (None if v is None else [v[0], v[1]])
                    for k, v in self._witnesses.items()
                },
            }
            fd, tmp_name = tempfile.mkstemp(prefix=".skylang_cache_", suffix=".tmp", dir=str(path.parent))
            try:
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

    def get(self, key: str) -> Optional[List[Dict[str, Any]]]:
        with self._lock:
            self._ensure_loaded()
            entry = self._store.get(key)
            if entry is None:
                return None
            self._store.move_to_end(key)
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
            self._ensure_loaded()
            self._store[key] = serialized
            self._store.move_to_end(key)
            while len(self._store) > self.max_entries:
                self._store.popitem(last=False)
            self._flush()

    def get_witness(self, key: str) -> Any:
        with self._lock:
            self._ensure_loaded()
            if key not in self._witnesses:
                return _MISSING
            self._witnesses.move_to_end(key)
            val = self._witnesses[key]
            if val is None:
                return None
            return (dict(val[0]), list(val[1]))

    def put_witness(self, key: str, value: Optional[Tuple[Dict[str, Any], List[str]]]) -> None:
        with self._lock:
            self._ensure_loaded()
            self._witnesses[key] = None if value is None else (dict(value[0]), list(value[1]))
            self._witnesses.move_to_end(key)
            while len(self._witnesses) > self.max_entries:
                self._witnesses.popitem(last=False)
            self._flush()

    def clear(self) -> None:
        with self._lock:
            self._store.clear()
            self._witnesses.clear()
            self._loaded_path = None
            path = self._active_path()
            if path is not None:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass

    def __len__(self) -> int:
        with self._lock:
            self._ensure_loaded()
            return len(self._store)


DEFAULT_PROOF_CACHE = ProofCache(persistent=True)


def clear_proof_cache() -> None:
    DEFAULT_PROOF_CACHE.clear()

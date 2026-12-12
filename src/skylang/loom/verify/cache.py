"""Sound content-addressed Z3 proof cache for Loom transitions and Forge kernels."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import fields as dc_fields, is_dataclass
from decimal import Decimal
import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import z3

CACHE_FORMAT_VERSION = "v0.2.1"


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


class ProofCache:
    """Bounded LRU proof cache mapping canonical AST hashes to Z3 obligations."""

    def __init__(self, max_entries: int = 2048):
        self.max_entries = max_entries
        self._store: OrderedDict[str, List[Dict[str, Any]]] = OrderedDict()

    def get(self, key: str) -> Optional[List[Dict[str, Any]]]:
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
        self._store[key] = serialized
        self._store.move_to_end(key)
        while len(self._store) > self.max_entries:
            self._store.popitem(last=False)

    def clear(self) -> None:
        self._store.clear()

    def __len__(self) -> int:
        return len(self._store)


DEFAULT_PROOF_CACHE = ProofCache()


def clear_proof_cache() -> None:
    DEFAULT_PROOF_CACHE.clear()

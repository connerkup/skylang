"""AST Node Definitions for Language Z (The Forge)."""

from __future__ import annotations
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Dict, List, Optional, Union


@dataclass
class ZType:
    name: str
    is_pointer: bool = False
    is_mut_pointer: bool = False
    is_array: bool = False
    array_size: int = 0
    element_type: Optional[ZType] = None


@dataclass
class ZStructField:
    name: str
    type_ref: ZType
    is_public: bool = True


@dataclass
class ZStructDecl:
    name: str
    fields: List[ZStructField] = field(default_factory=list)
    align: Optional[int] = None
    is_packed: bool = False


@dataclass
class ZRegisterDecl:
    name: str
    type_ref: ZType
    mmio_addr: Optional[int] = None
    reg_name: Optional[str] = None


@dataclass
class ZParam:
    name: str
    type_ref: ZType


@dataclass
class ZFnDecl:
    name: str
    params: List[ZParam] = field(default_factory=list)
    return_type: Optional[ZType] = None
    body: List[Any] = field(default_factory=list)
    is_public: bool = True
    is_forge: bool = False
    is_unbounded: bool = False
    fuel: int = 100_000
    requires: List[Any] = field(default_factory=list)
    ensures: List[Any] = field(default_factory=list)


@dataclass
class ZConstDecl:
    name: str
    type_ref: ZType
    value: Any
    is_forge: bool = False


@dataclass
class ZLetStmt:
    binding: str
    value: Any
    type_ref: Optional[ZType] = None
    is_mutable: bool = False
    is_linear: bool = False


@dataclass
class ZAssignStmt:
    target: Any
    op: str
    value: Any
    is_deref: bool = False


@dataclass
class ZIfStmt:
    condition: Any
    then_body: List[Any] = field(default_factory=list)
    else_body: List[Any] = field(default_factory=list)


@dataclass
class ZWhileStmt:
    condition: Any
    body: List[Any] = field(default_factory=list)
    invariants: List[Any] = field(default_factory=list)
    decreases: Optional[Any] = None


@dataclass
class ZForStmt:
    var_name: str
    start_expr: Any
    end_expr: Any
    body: List[Any] = field(default_factory=list)
    invariants: List[Any] = field(default_factory=list)
    decreases: Optional[Any] = None


@dataclass
class ZBreakStmt:
    pass


@dataclass
class ZContinueStmt:
    pass


@dataclass
class ZIndexExpr:
    target: Any
    index: Any


@dataclass
class ZRegionStmt:
    name: str
    body: List[Any] = field(default_factory=list)


@dataclass
class ZUnsafeStmt:
    body: List[Any] = field(default_factory=list)


@dataclass
class ZReturnStmt:
    value: Optional[Any] = None


@dataclass
class ZAsmStmt:
    instruction: str


@dataclass
class ZDerefExpr:
    expr: Any


@dataclass
class ZCastExpr:
    target_type: ZType
    expr: Any


@dataclass
class ZUnaryExpr:
    op: str
    operand: Any


@dataclass
class ZModule:
    name: str
    items: List[Any] = field(default_factory=list)

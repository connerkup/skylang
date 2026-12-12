"""Heuristic structural hints for IDE guidance.

These findings are **not** the semantic Degree of Freedom measure defined in
``docs/LOGICAL_WORLDS_AND_DOF_V0.1.md``. Compilation does not halt solely
because structural hints are present; emitters may still choose a deterministic
realization when capability and proof gates pass.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List

from skylang.loom.ast.nodes import Program, System, View


DEFAULT_H_MAX = 8


@dataclass
class DoFFinding:
    module: str
    kind: str
    detail: str
    dof: int = 1


@dataclass
class DoFReport:
    findings: List[DoFFinding] = field(default_factory=list)
    h_max: int = DEFAULT_H_MAX

    @property
    def H(self) -> int:
        return sum(f.dof for f in self.findings)

    @property
    def band(self) -> str:
        if self.H == 0:
            return "deterministic_lock"
        if self.H <= self.h_max:
            return "guided_exploration"
        return "compilation_halt"

    def as_dict(self) -> Dict[str, object]:
        return {
            "H": self.H,
            "H_max": self.h_max,
            "band": self.band,
            "role": "structural_hints",
            "findings": [
                {
                    "module": f.module,
                    "kind": f.kind,
                    "detail": f.detail,
                    "dof": f.dof,
                }
                for f in self.findings
            ],
        }


def _view_dof(view: View, system: System) -> List[DoFFinding]:
    out: List[DoFFinding] = []
    if not view.layout:
        out.append(
            DoFFinding(view.name, "unassigned_layout", "view layout not specified")
        )
    if system.surfaces and not view.style:
        out.append(
            DoFFinding(
                view.name,
                "unbound_surface_style",
                "system declares surfaces but view has no style: handle",
            )
        )
    for action in view.actions:
        if "label" not in action.props:
            out.append(
                DoFFinding(
                    view.name,
                    "unassigned_style",
                    f"action {action.name} missing label",
                )
            )
        if "onTap" not in action.props:
            out.append(
                DoFFinding(
                    view.name,
                    "unconstrained_path",
                    f"action {action.name} missing onTap",
                )
            )
    return out


def analyze_system(system: System, h_max: int = DEFAULT_H_MAX) -> DoFReport:
    report = DoFReport(h_max=h_max)
    if not system.entities:
        report.findings.append(
            DoFFinding(system.name, "ambiguous_module", "no entities declared")
        )
    for entity in system.entities:
        for field in entity.fields:
            if field.type_name == "Enum" and not field.type_args:
                report.findings.append(
                    DoFFinding(
                        entity.name,
                        "ambiguous_type",
                        f"enum field {field.name} has no variants",
                    )
                )
        # Entity without invariants is allowed but contributes mild DoF when
        # mutable numeric fields exist.
        numeric = [f for f in entity.fields if f.type_name in {"Int", "Quantity", "Currency"}]
        if numeric and not entity.invariants:
            report.findings.append(
                DoFFinding(
                    entity.name,
                    "unconstrained_state",
                    "numeric fields without invariants",
                )
            )
    for contract in system.contracts:
        if not contract.body:
            report.findings.append(
                DoFFinding(contract.name, "unconstrained_path", "empty onExecute")
            )
        if "Atomic" not in contract.guarantees and "@unsafe" not in contract.modifiers:
            # Missing transactionality is a DoF / safety ambiguity.
            report.findings.append(
                DoFFinding(
                    contract.name,
                    "unconstrained_path",
                    "missing Atomic guarantee",
                )
            )
    for surface in system.surfaces:
        if not surface.path:
            report.findings.append(
                DoFFinding(surface.name, "unbound_surface", "surface missing path")
            )
    for view in system.views:
        report.findings.extend(_view_dof(view, system))
        if not any(c.name == view.binds for c in system.contracts):
            report.findings.append(
                DoFFinding(
                    view.name,
                    "ambiguous_binding",
                    f"binds unknown contract {view.binds}",
                )
            )
    return report


def analyze_program(program: Program, h_max: int = DEFAULT_H_MAX) -> DoFReport:
    merged = DoFReport(h_max=h_max)
    for system in program.systems:
        part = analyze_system(system, h_max=h_max)
        merged.findings.extend(part.findings)
    return merged

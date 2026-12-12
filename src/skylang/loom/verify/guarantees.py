from __future__ import annotations

from dataclasses import dataclass, field
from typing import List

from skylang.loom.ast.nodes import Program
from skylang.loom.ir.transition import TransitionProgram
from skylang.loom.semantics.capabilities import ENFORCEMENT, execution_guarantees


@dataclass(frozen=True)
class GuaranteeDiagnostic:
    code: str
    contract: str
    message: str

    def as_dict(self) -> dict:
        return {
            "code": self.code,
            "contract": self.contract,
            "message": self.message,
        }


@dataclass
class GuaranteeReport:
    diagnostics: List[GuaranteeDiagnostic] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.diagnostics

    def as_dict(self) -> dict:
        execution = {
            name: {
                "enforcement": cap.enforcement,
                "enforcement_note": ENFORCEMENT[cap.enforcement],
                "status": cap.status,
                "meaning": cap.meaning,
            }
            for name, cap in execution_guarantees().items()
        }
        return {
            "passed": self.passed,
            # Categories keep Z3 proof claims from being confused with
            # emission/runtime capabilities that share the word "guarantee".
            "claim_categories": {
                "proof": {
                    "enforcement": "proof",
                    "enforcement_note": ENFORCEMENT["proof"],
                    "includes": [
                        "entity invariants (Z3 unsat on negation)",
                        "arithmetic overflow / division side conditions (Z3)",
                        "totality by grammar construction (no loop forms today)",
                        "proof transfer via the mechanistic numeric tower",
                    ],
                    "not_listed_under_guarantee_keyword": True,
                },
                "execution": execution,
                "runtime_notes": {
                    "broker_delivery": (
                        "outbox dispatch is at-least-once; consumers must "
                        "deduplicate by eventId — a dispatcher fact, not a "
                        "contract guarantee: name"
                    )
                },
            },
            # Flat copy of execution meanings for older readers of the report.
            "semantics": {
                name: payload["meaning"] for name, payload in execution.items()
            },
            "diagnostics": [item.as_dict() for item in self.diagnostics],
        }


def verify_guarantees(
    program: Program, transitions: TransitionProgram
) -> GuaranteeReport:
    report = GuaranteeReport()
    systems = {system.name: system for system in program.systems}
    supported = set(execution_guarantees())

    for transition in transitions.transitions:
        system = systems[transition.system]
        stores = {store.name: store for store in system.stores}
        streams = {stream.name: stream for stream in system.streams}

        for guarantee in transition.guarantees:
            if guarantee not in supported:
                report.diagnostics.append(
                    GuaranteeDiagnostic(
                        "LXG001",
                        transition.contract,
                        f"unknown guarantee {guarantee!r}",
                    )
                )
        for modifier in transition.modifiers:
            if modifier.startswith("@target") and modifier != "@target(TypeScript)":
                report.diagnostics.append(
                    GuaranteeDiagnostic(
                        "LXG002",
                        transition.contract,
                        f"unsupported target capability {modifier}",
                    )
                )
            if modifier == "@override" and {
                "Atomic",
                "ExactlyOnce",
            }.intersection(transition.guarantees):
                report.diagnostics.append(
                    GuaranteeDiagnostic(
                        "LXG003",
                        transition.contract,
                        "override has no proven Atomic/ExactlyOnce capability",
                    )
                )

        strong = {"Atomic", "ExactlyOnce"}.intersection(transition.guarantees)
        if transition.writes or transition.creates or transition.emits:
            if "Atomic" not in transition.guarantees:
                report.diagnostics.append(
                    GuaranteeDiagnostic(
                        "LXG004",
                        transition.contract,
                        "stateful transition requires the Atomic guarantee",
                    )
                )
        if "ExactlyOnce" in transition.guarantees:
            key = transition.idempotency_param
            if not key:
                report.diagnostics.append(
                    GuaranteeDiagnostic(
                        "LXG005",
                        transition.contract,
                        "ExactlyOnce requires explicit idempotency metadata",
                    )
                )
            elif transition.params.get(key) != "UUID":
                report.diagnostics.append(
                    GuaranteeDiagnostic(
                        "LXG006",
                        transition.contract,
                        "idempotency key must name a UUID contract parameter",
                    )
                )
            if "Atomic" not in transition.guarantees:
                report.diagnostics.append(
                    GuaranteeDiagnostic(
                        "LXG007",
                        transition.contract,
                        "ExactlyOnce requires Atomic durable storage semantics",
                    )
                )
        elif transition.emits:
            report.diagnostics.append(
                GuaranteeDiagnostic(
                    "LXG010",
                    transition.contract,
                    "current durable outbox emitter requires ExactlyOnce and an explicit UUID key",
                )
            )

        if strong:
            used_stores = {
                access.resource
                for access in transition.reads
                if access.resource
            }
            # Writes/creates are persisted by explicit save operations. Conservatively
            # require every declared store used by the transition to be PostgreSQL-like.
            for operation in transition.operations:
                resource = getattr(operation, "store", "")
                if resource:
                    used_stores.add(resource)
            for name in used_stores:
                store = stores.get(name)
                if store is None or store.kind != "Relational":
                    report.diagnostics.append(
                        GuaranteeDiagnostic(
                            "LXG008",
                            transition.contract,
                            f"store {name!r} cannot provide PostgreSQL transaction capability",
                        )
                    )
            for access in transition.emits:
                stream = streams.get(access.resource)
                if stream is None or stream.kind != "EventQueue":
                    report.diagnostics.append(
                        GuaranteeDiagnostic(
                            "LXG009",
                            transition.contract,
                            f"stream {access.resource!r} cannot be lowered to durable outbox intent",
                        )
                    )
    return report

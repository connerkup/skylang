"""Named observation-profile registry for logical-world comparison.

Only the contract domain is executable in the v0.1 kernel. Profiles that
request other domains are registered (they are architectural seams), but any
diff or merge under them is **non-adjudicable** — never a silent empty
success.
"""

from __future__ import annotations

from typing import Dict, FrozenSet, List

from skylang.loom.worlds.model import (
    AdjudicationFailure,
    ObservationProfile,
    WorldDomain,
)


# Domains the current kernel can actually project observations for.
EXECUTABLE_DOMAINS: FrozenSet[WorldDomain] = frozenset({WorldDomain.CONTRACT})


BASELINE_SAFETY = ObservationProfile(
    name="baseline_safety",
    domains=[WorldDomain.CONTRACT],
    include_baseline_safety=True,
    notes=(
        "Compiler safety baseline: invariant preservation, accept/reject class, "
        "durable state delta, event identity/payload, and declared guarantee scope. "
        "Target formatting and instruction order are unobservable."
    ),
)


CONTRACT_BASELINE = ObservationProfile(
    name="contract_baseline",
    domains=[WorldDomain.CONTRACT],
    include_baseline_safety=True,
    notes="Contract-transition observations under the safety baseline",
)


WHOLE_SYSTEM = ObservationProfile(
    name="whole_system",
    domains=[
        WorldDomain.CONTRACT,
        WorldDomain.VIEW,
        WorldDomain.INFRASTRUCTURE,
        WorldDomain.SURFACE,
        WorldDomain.EMISSION,
    ],
    include_baseline_safety=True,
    notes=(
        "Architectural whole-system profile. Domains beyond contract are seams; "
        "requesting them makes results non-adjudicable in the current kernel."
    ),
)


_PROFILES: Dict[str, ObservationProfile] = {
    BASELINE_SAFETY.name: BASELINE_SAFETY,
    CONTRACT_BASELINE.name: CONTRACT_BASELINE,
    WHOLE_SYSTEM.name: WHOLE_SYSTEM,
}


def register_profile(profile: ObservationProfile) -> None:
    if profile.name in _PROFILES:
        raise ValueError(f"observation profile {profile.name!r} already registered")
    if not profile.domains:
        raise ValueError(f"observation profile {profile.name!r} declares no domains")
    _PROFILES[profile.name] = profile


def list_profiles() -> List[str]:
    return sorted(_PROFILES)


def profile_named(name: str) -> ObservationProfile:
    try:
        return _PROFILES[name]
    except KeyError as exc:
        known = ", ".join(sorted(_PROFILES))
        raise KeyError(f"unknown observation profile {name!r}; known: {known}") from exc


def profile_seam_failures(profile: ObservationProfile) -> List[AdjudicationFailure]:
    """Adjudication failures for every requested domain the kernel cannot run."""
    return [
        AdjudicationFailure(
            code="LXW005",
            message=(
                f"observation domain {domain.value!r} is a seam in the v0.1 "
                f"kernel; results under profile {profile.name!r} are "
                f"non-adjudicable"
            ),
        )
        for domain in profile.domains
        if domain not in EXECUTABLE_DOMAINS
    ]

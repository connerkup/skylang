"""Persistent Python fabric worker for Helios Clearing Control Plane."""

from __future__ import annotations


def score_margin(balance: int, notional: int) -> int:
    if notional <= 0:
        return 100
    ratio = (balance * 100) // notional
    return max(0, min(100, ratio))

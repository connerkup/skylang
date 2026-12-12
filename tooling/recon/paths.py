#!/usr/bin/env python3
"""Shared paths and constants for the liftability recon harness."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RECON_DIR = Path(__file__).resolve().parent
MANIFEST_PATH = RECON_DIR / "manifest.jsonl"
CACHE_DIR = Path.home() / ".cache" / "lx-recon"
CLONES_DIR = CACHE_DIR / "clones"
CANDIDATES_PATH = CACHE_DIR / "candidates.jsonl"
REPORT_PATH = ROOT / "recon" / "report.json"
GROUND_TRUTH_PATH = RECON_DIR / "ground_truth.jsonl"

# Six statement forms from language_x.lark — the vocabulary ceiling.
LX_STATEMENT_FORMS = (
    "lookup_stmt",
    "ensure_stmt",
    "assign_stmt",
    "construct_stmt",
    "save_stmt",
    "emit_stmt",
)

# Blocking construct taxonomy. Names are stable report keys.
BLOCKING_CLASSES = (
    "branching_divergent",  # if/else with divergent durable effects
    "iteration",  # for/while over collections
    "set_query",  # filter/where returning multiple rows
    "aggregate_join",  # aggregate, annotate, join, group_by
    "external_io",  # HTTP, email, queue, filesystem, network
    "exception_control",  # try/except/raise as control flow (not just reject)
    "optional_null",  # Optional/None/?./nullish coalescing that gates effects
    "time",  # now(), timezone, datetime arithmetic
    "locking",  # select_for_update, FOR UPDATE, row locks
    "async_concurrency",  # await, Promise.all, gather inside txn
    "raw_sql",  # execute(raw), text(), cursor.execute
    "bulk_ops",  # bulk_create, update_many, insertMany
    "string_manip",  # format/concat that feeds durable state
    "other",  # residual unsupported shape
)

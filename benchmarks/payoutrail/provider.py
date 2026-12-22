"""Local provider with a durable journal independent of the application's database."""

import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from time import sleep


def init(path: Path) -> None:
    with closing(sqlite3.connect(path)) as db:
        db.execute("""
            CREATE TABLE calls (
                key TEXT PRIMARY KEY, payout_id TEXT NOT NULL, amount INTEGER NOT NULL,
                mode INTEGER NOT NULL, attempts INTEGER NOT NULL, charges INTEGER NOT NULL
            )
        """)


def attempt(key: str, payout_id: str, amount: int, mode: int) -> bool:
    with closing(sqlite3.connect(os.environ["PAYOUTRAIL_LEDGER"])) as db, db:
        db.execute("BEGIN IMMEDIATE")
        prior = db.execute(
            "SELECT payout_id, amount, mode, attempts, charges FROM calls WHERE key = ?", (key,)
        ).fetchone()
        if prior and prior[:3] != (payout_id, amount, mode):
            raise ValueError("Provider key reused for different terms")
        count = prior[3] + 1 if prior else 1
        transient = mode == 1 and count == 1
        charged = int(mode != 2 and not transient)
        db.execute("""
            INSERT INTO calls VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (key) DO UPDATE SET attempts = excluded.attempts,
                charges = max(calls.charges, excluded.charges)
        """, (key, payout_id, amount, mode, count, charged))
    if transient:
        raise RuntimeError("Injected transient provider failure")
    if mode == 3 and count == 1:
        # The provider commits the charge before the caller times out.
        sleep(3)
    return bool(charged)


def calls(path: Path, payout_id: str) -> list[tuple[int, int, int]]:
    with closing(sqlite3.connect(path)) as db:
        return db.execute(
            "SELECT amount, attempts, charges FROM calls WHERE payout_id = ? ORDER BY key",
            (payout_id,),
        ).fetchall()


if __name__ == "__main__":
    key, payout_id, amount, mode = sys.argv[1:]
    print("true" if attempt(key, payout_id, int(amount), int(mode)) else "false")

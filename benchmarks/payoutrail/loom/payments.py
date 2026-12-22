import os

from benchmarks.payoutrail.provider import attempt


def charge(payoutId: str, amount: int, mode: int) -> bool:
    return attempt(os.environ["SKYLANG_IDEMPOTENCY_KEY"], payoutId, amount, mode)

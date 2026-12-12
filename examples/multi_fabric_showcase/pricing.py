def apply_discount(amount: int, pct: int) -> int:
    return amount - (amount * pct) // 100

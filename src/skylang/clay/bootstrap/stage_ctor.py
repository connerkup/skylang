"""Stage nested Y0 IR constructor strings into shallow clay let-chains."""

from __future__ import annotations

from typing import List, Tuple


class CtorParseError(ValueError):
    pass


def parse_ctor(ctor: str):
    """Parse a Y0 IR constructor string into a nested ``(name, args)`` / ``int`` tree."""
    expr, i = _parse(ctor, 0)
    if i != len(ctor):
        raise CtorParseError(f"trailing junk at {i}: {ctor[i:i+20]!r}")
    return expr


def stage_ctor_to_lets(ctor: str, result_name: str = "p") -> str:
    """Return clay statements that bind ``result_name`` to ``ctor`` via shallow lets.

    Temp names are recycled after each parent constructor is built: child locals
    are dead once their pointers live in the new heap cell. That keeps unique
    bindings (and host FP slots) at O(tree depth) instead of O(nodes), which is
    required for full-heap self-apply under signed 16-bit frame offsets.
    """
    expr, i = _parse(ctor, 0)
    if i != len(ctor):
        raise CtorParseError(f"trailing junk at {i}: {ctor[i:i+20]!r}")
    lets: List[str] = []
    counter = [0]
    free: List[str] = []

    def alloc_temp() -> str:
        if free:
            return free.pop()
        var = f"t{counter[0]}"
        counter[0] += 1
        return var

    def emit(node) -> str:
        if isinstance(node, int):
            return str(node)
        name, args = node
        staged_args = [emit(a) for a in args]
        var = alloc_temp()
        if staged_args:
            lets.append(f"let {var} = {name}({', '.join(staged_args)})")
        else:
            lets.append(f"let {var} = {name}()")
        # Child temps are only needed while evaluating this ctor's args.
        for a in staged_args:
            if isinstance(a, str) and a.startswith("t") and a[1:].isdigit():
                free.append(a)
        return var

    root = emit(expr)
    lets.append(f"let {result_name} = {root}")
    return "\n  ".join(lets)


def _parse(s: str, i: int):
    i = _skip(s, i)
    if i >= len(s):
        raise CtorParseError("unexpected EOF")
    if s[i].isdigit() or (s[i] == "-" and i + 1 < len(s) and s[i + 1].isdigit()):
        j = i + 1 if s[i] == "-" else i
        while j < len(s) and s[j].isdigit():
            j += 1
        return int(s[i:j]), j
    if not s[i].isalpha() and s[i] != "_":
        raise CtorParseError(f"expected name at {i}: {s[i:i+20]!r}")
    j = i
    while j < len(s) and (s[j].isalnum() or s[j] == "_"):
        j += 1
    name = s[i:j]
    j = _skip(s, j)
    if j >= len(s) or s[j] != "(":
        raise CtorParseError(f"expected '(' after {name} at {j}")
    j += 1
    args = []
    j = _skip(s, j)
    if j < len(s) and s[j] == ")":
        return (name, args), j + 1
    while True:
        arg, j = _parse(s, j)
        args.append(arg)
        j = _skip(s, j)
        if j >= len(s):
            raise CtorParseError("unclosed '('")
        if s[j] == ")":
            return (name, args), j + 1
        if s[j] != ",":
            raise CtorParseError(f"expected ',' or ')' at {j}: {s[j:j+20]!r}")
        j += 1


def _skip(s: str, i: int) -> int:
    while i < len(s) and s[i].isspace():
        i += 1
    return i

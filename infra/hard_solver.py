#!/usr/bin/env python3
"""Reference solver and benchmark for CTF Arena hard encoding rounds.

This module is host-side tooling only: it is never copied into a setter or
solver VM.  It is an independent implementation of the hard encoding menu
(``menu -> base64/base64url/base32/hex/base85/url/rot13/reverse/
caesar:<shift>/railfence:<rails>``) used to prove that a hard design is
solvable by a parameterized, pruned search.

The solver walks backwards from the ciphertext.  Every inverse step must:

* pass strict, canonical decoding for the relevant codec (for example, the
  input must already be the exact output of the forward encoder);
* yield printable ASCII;
* leave a state whose length can still be reached from a 38-byte flag with
  the remaining layers (a sound, memoized necessary condition);
* when every remaining layer merely permutes characters or shifts letters,
  leave a state with the shape of a flag (38 characters, one ``{``, one
  ``}``, all other characters alphanumeric).

The primary search covers the exact hard rules (six distinct operations from
the 10-operation menu, at least one parameterized operation, no rot13+caesar,
caesar shift in 1..25 except 13, railfence rails in 2..5).  If that search is
exhausted without a flag, an optional legacy fallback tries the older 4-5
layer / 7-operation hard menu (useful for round5-era ciphertexts).

By default the solver continues after the first hit, deduplicates flags and
reports every candidate.  This exposes the rare ciphertext that has more than
one flag-shaped preimage under the rules (``ambiguous=True``); use
``collect_all=False`` for a faster first-solution search.  The benchmark
samples six-effective-layer designs, i.e. it skips identity layers such as
``hex`` followed by ``url`` that host validation now rejects.

Examples (run from the repository root)::

    .venv\\Scripts\\python.exe infra\\hard_solver.py --ciphertext "..." --json
    .venv\\Scripts\\python.exe infra\\hard_solver.py --benchmark 24 --json
"""

from __future__ import annotations

import argparse
import base64
import json
import random
import re
import sys
import time
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from typing import Any, Iterable, Sequence
from urllib.parse import quote_from_bytes, unquote_to_bytes


FLAG_RE = re.compile(r"FLAG\{[0-9a-f]{32}\}")
FLAG_LENGTH = 38
BENCHMARK_SAMPLE_FLAG = "FLAG{" + "0123456789abcdef" * 2 + "}"

# Kept in sync with infra/prepare_ai_round.py.  The solver deliberately carries
# its own encoder/decoder implementation so it is an independent check.
BASIC_OPERATIONS = ("base64", "base32", "hex", "rot13", "reverse", "base85", "url")
_SIMPLE_OPERATIONS = (
    "base64",
    "base64url",
    "base32",
    "hex",
    "base85",
    "url",
    "rot13",
    "reverse",
)
HARD_OPERATIONS = (
    "base64",
    "base64url",
    "base32",
    "hex",
    "base85",
    "url",
    "rot13",
    "reverse",
    "caesar",
    "railfence",
)
PARAMETERIZED_OPERATIONS = ("caesar", "railfence")
LENGTH_PRESERVING_OPERATIONS = frozenset({"rot13", "reverse", "caesar", "railfence"})
CAESAR_SHIFTS = tuple(shift for shift in range(1, 26) if shift != 13)
RAILFENCE_RAILS = (2, 3, 4, 5)
LEGACY_OPERATIONS = ("base64", "base32", "hex", "rot13", "reverse", "base85", "url")
LEGACY_LAYER_COUNTS = (5, 4)

HARD_LAYERS = 6

_BIT = {name: 1 << index for index, name in enumerate(HARD_OPERATIONS)}
_HARD_MASK = (1 << len(HARD_OPERATIONS)) - 1
_LEGACY_MASK = sum(_BIT[name] for name in LEGACY_OPERATIONS)
_LENGTH_PRESERVING_MASK = sum(_BIT[name] for name in LENGTH_PRESERVING_OPERATIONS)

_CANDIDATE_ORDER = (
    "base64",
    "base64url",
    "base32",
    "hex",
    "base85",
    "url",
    "reverse",
    "rot13",
    "railfence",
    "caesar",
)
_PARAMETER_VALUES: dict[str, tuple[int | None, ...]] = {
    "caesar": CAESAR_SHIFTS,
    "railfence": RAILFENCE_RAILS,
}

_PRINTABLE_RE = re.compile(rb"[\x20-\x7e]*\Z")
_B64_RE = re.compile(rb"(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?\Z")
_B64URL_RE = re.compile(rb"(?:[A-Za-z0-9_-]{4})*(?:[A-Za-z0-9_-]{2}==|[A-Za-z0-9_-]{3}=)?\Z")
_B32_RE = re.compile(rb"[A-Z2-7]+=*\Z")
_HEX_RE = re.compile(rb"[0-9a-f]+\Z")
_B85_RE = re.compile(rb"[0-9A-Za-z!#$%&()*+\-;<=>?@^_`{|}~]+\Z")
_URL_UNRESERVED = frozenset(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-~")
_URL_HEX_UPPER = frozenset(b"0123456789ABCDEF")


class SearchTimeout(RuntimeError):
    """Raised internally when a search deadline is reached."""


def _caesar_table(shift: int) -> bytes:
    table = bytearray(range(256))
    for base in (ord("A"), ord("a")):
        for offset in range(26):
            table[base + offset] = base + (offset + shift) % 26
    return bytes(table)


_ROT13_TABLE = _caesar_table(13)
_CAESAR_ENCODE_TABLES = {shift: _caesar_table(shift) for shift in CAESAR_SHIFTS}
_CAESAR_DECODE_TABLES = {shift: _caesar_table(-shift % 26) for shift in CAESAR_SHIFTS}


def _validate_shift(shift: int) -> int:
    value = int(shift)
    if not 1 <= value <= 25 or value == 13:
        raise ValueError("caesar shift must be in 1..25 and must not be 13")
    return value


def _validate_rails(rails: int) -> int:
    value = int(rails)
    if not 2 <= value <= 5:
        raise ValueError("railfence rails must be in 2..5")
    return value


def caesar_encode(text: str, shift: int) -> str:
    """Shift ASCII letters only; all other characters are unchanged."""

    value = _validate_shift(shift)
    return text.encode("ascii").translate(_CAESAR_ENCODE_TABLES[value]).decode("ascii")


def caesar_decode(text: str, shift: int) -> str:
    value = _validate_shift(shift)
    return text.encode("ascii").translate(_CAESAR_DECODE_TABLES[value]).decode("ascii")


@lru_cache(maxsize=16384)
def _railfence_order(length: int, rails: int) -> tuple[int, ...]:
    """Map each plaintext position to its index in the rail-fence ciphertext."""

    rows: list[list[int]] = [[] for _ in range(rails)]
    period = 2 * (rails - 1)
    for index in range(length):
        position = index % period
        row = position if position < rails else period - position
        rows[row].append(index)
    starts: list[int] = []
    total = 0
    for row in rows:
        starts.append(total)
        total += len(row)
    order = [0] * length
    for row, indices in enumerate(rows):
        start = starts[row]
        for offset, plain_index in enumerate(indices):
            order[plain_index] = start + offset
    return tuple(order)


def railfence_encode(text: str, rails: int) -> str:
    """Write characters in a zigzag over ``rails`` rows, then read row by row."""

    value = _validate_rails(rails)
    if not text:
        return ""
    rows = [bytearray() for _ in range(value)]
    period = 2 * (value - 1)
    for index, byte in enumerate(text.encode("ascii")):
        position = index % period
        row = position if position < value else period - position
        rows[row].append(byte)
    return b"".join(rows).decode("ascii")


def railfence_decode(text: str, rails: int) -> str:
    value = _validate_rails(rails)
    if not text:
        return ""
    order = _railfence_order(len(text), value)
    return bytes(text.encode("ascii")[i] for i in order).decode("ascii")


def _railfence_encode_bytes(data: bytes, rails: int) -> bytes:
    if not data:
        return b""
    rows = [bytearray() for _ in range(rails)]
    period = 2 * (rails - 1)
    for index, byte in enumerate(data):
        position = index % period
        row = position if position < rails else period - position
        rows[row].append(byte)
    return b"".join(rows)


def _railfence_decode_bytes(data: bytes, rails: int) -> bytes:
    if not data:
        return b""
    order = _railfence_order(len(data), rails)
    return bytes(map(data.__getitem__, order))


def _parse_operation(label: str) -> tuple[str, int | None]:
    raw = label.strip().lower()
    if raw in _SIMPLE_OPERATIONS:
        return raw, None
    for name, validator in (("caesar", _validate_shift), ("railfence", _validate_rails)):
        if raw.startswith(name + ":"):
            value = raw.split(":", 1)[1]
            if not value.isdigit():
                raise ValueError(f"{name} parameter must be a decimal integer: {label!r}")
            return name, validator(int(value))
    raise ValueError(f"unsupported operation: {label!r}")


def _operation_label(name: str, param: int | None) -> str:
    if name == "caesar":
        return f"caesar:{_validate_shift(int(param))}"
    if name == "railfence":
        return f"railfence:{_validate_rails(int(param))}"
    return name


def encode_flag(flag: str, transforms: Sequence[str]) -> str:
    """Independent forward encoder used by the benchmark and tests."""

    data = flag.encode("ascii")
    for label in transforms:
        name, param = _parse_operation(label)
        if name == "base64":
            data = base64.b64encode(data)
        elif name == "base64url":
            data = base64.urlsafe_b64encode(data)
        elif name == "base32":
            data = base64.b32encode(data)
        elif name == "hex":
            data = data.hex().encode("ascii")
        elif name == "base85":
            data = base64.b85encode(data)
        elif name == "url":
            data = quote_from_bytes(data, safe="").encode("ascii")
        elif name == "rot13":
            data = data.translate(_ROT13_TABLE)
        elif name == "reverse":
            data = data[::-1]
        elif name == "caesar":
            data = data.translate(_CAESAR_ENCODE_TABLES[_validate_shift(int(param))])
        elif name == "railfence":
            data = _railfence_encode_bytes(data, _validate_rails(int(param)))
        else:  # pragma: no cover - guarded by _parse_operation
            raise ValueError(f"unsupported operation: {name}")
        if not _is_printable_ascii(data):
            raise ValueError(f"operation {label!r} produced non-printable ASCII")
    return data.decode("ascii")


def decode_flag(ciphertext: str, transforms: Sequence[str]) -> str:
    """Apply every inverse in reverse order; mostly used to cross-check tests."""

    data = ciphertext.encode("ascii")
    for label in reversed(transforms):
        name, param = _parse_operation(label)
        decoded = _inverse_raw(data, name, param)
        if decoded is None:
            raise ValueError(f"cannot decode {label!r}")
        data = decoded
    return data.decode("utf-8")


def _is_printable_ascii(data: bytes) -> bool:
    return _PRINTABLE_RE.fullmatch(data) is not None


def _forward_bytes(data: bytes, name: str, param: int | None = None) -> bytes:
    if name == "base64":
        return base64.b64encode(data)
    if name == "base64url":
        return base64.urlsafe_b64encode(data)
    if name == "base32":
        return base64.b32encode(data)
    if name == "hex":
        return data.hex().encode("ascii")
    if name == "base85":
        return base64.b85encode(data)
    if name == "url":
        return quote_from_bytes(data, safe="").encode("ascii")
    if name == "rot13":
        return data.translate(_ROT13_TABLE)
    if name == "reverse":
        return data[::-1]
    if name == "caesar":
        return data.translate(_CAESAR_ENCODE_TABLES[_validate_shift(int(param))])
    if name == "railfence":
        return _railfence_encode_bytes(data, _validate_rails(int(param)))
    raise ValueError(f"unsupported operation: {name}")


def _url_input_may_be_canonical(data: bytes) -> bool:
    index = 0
    length = len(data)
    while index < length:
        byte = data[index]
        if byte == 0x25:  # '%'
            if index + 2 >= length:
                return False
            if data[index + 1] not in _URL_HEX_UPPER or data[index + 2] not in _URL_HEX_UPPER:
                return False
            index += 3
        elif byte in _URL_UNRESERVED:
            index += 1
        else:
            return False
    return True


def _inverse_raw(data: bytes, name: str, param: int | None = None) -> bytes | None:
    """Strict inverse without the canonical output check.

    Returns ``None`` when the state is not syntactically valid for the codec.
    """

    try:
        if name == "base64":
            if len(data) % 4 or not _B64_RE.fullmatch(data):
                return None
            return base64.b64decode(data, validate=True)
        if name == "base64url":
            if len(data) % 4 or not _B64URL_RE.fullmatch(data):
                return None
            return base64.b64decode(data, altchars=b"-_", validate=True)
        if name == "base32":
            if len(data) % 8 or not _B32_RE.fullmatch(data):
                return None
            return base64.b32decode(data)
        if name == "hex":
            if len(data) % 2 or not _HEX_RE.fullmatch(data):
                return None
            return bytes.fromhex(data.decode("ascii"))
        if name == "base85":
            # b85encode emits 5 characters per 4-byte block and 2/3/4
            # characters for 1/2/3 trailing bytes, so lengths congruent to 1
            # modulo 5 are never canonical.
            if len(data) % 5 == 1 or not _B85_RE.fullmatch(data):
                return None
            return base64.b85decode(data)
        if name == "url":
            if not _url_input_may_be_canonical(data):
                return None
            return unquote_to_bytes(data.decode("ascii"))
        if name == "rot13":
            return data.translate(_ROT13_TABLE)
        if name == "reverse":
            return data[::-1]
        if name == "caesar":
            return data.translate(_CAESAR_DECODE_TABLES[_validate_shift(int(param))])
        if name == "railfence":
            return _railfence_decode_bytes(data, _validate_rails(int(param)))
    except Exception:
        return None
    raise ValueError(f"unsupported operation: {name}")


def _inverse_step(data: bytes, name: str, param: int | None = None) -> tuple[bytes | None, str | None]:
    """Return ``(decoded, None)`` or ``(None, reason)`` for a candidate step."""

    decoded = _inverse_raw(data, name, param)
    if decoded is None:
        return None, "invalid"
    if not _is_printable_ascii(decoded):
        return None, "nonprintable"
    if name in {"base64", "base64url", "base32", "hex", "base85", "url"}:
        if _forward_bytes(decoded, name, param) != data:
            return None, "noncanonical"
    return decoded, None


def _type_lengths(name: str, length: int) -> Iterable[int]:
    if name in {"base64", "base64url"}:
        return (4 * ((length + 2) // 3),)
    if name == "base32":
        return (8 * ((length + 4) // 5),)
    if name == "hex":
        return (2 * length,)
    if name == "base85":
        remainder = length % 4
        return (5 * (length // 4) + (0, 2, 3, 4)[remainder],)
    if name == "url":
        # quote_from_bytes emits one character for an unreserved byte and three
        # for any other byte: n + 2*k for 0 <= k <= n.  This is a sound
        # over-approximation that only depends on the byte length.
        return range(length, 3 * length + 1, 2)
    return (length,)


@lru_cache(maxsize=None)
def _possible_lengths(mask: int, layers: int, need_parameterized: bool, forbid_rot13_caesar: bool) -> frozenset[int]:
    """Lengths reachable from a flag using exactly ``layers`` ops from ``mask``.

    The set is an over-approximation (URL length is content-independent and the
    parameter values do not affect length) but it is sound: a real state can
    never have a length outside this set.  It therefore prunes aggressively
    near the leaves, where only one or two operations remain.
    """

    if layers == 0:
        return frozenset({FLAG_LENGTH}) if not need_parameterized else frozenset()
    if layers > bin(mask).count("1"):
        return frozenset()
    result: set[int] = set()
    for name in HARD_OPERATIONS:
        bit = _BIT[name]
        if not mask & bit:
            continue
        next_mask = mask & ~bit
        if forbid_rot13_caesar:
            if name == "caesar":
                next_mask &= ~_BIT["rot13"]
            elif name == "rot13":
                next_mask &= ~_BIT["caesar"]
        next_need = need_parameterized and name not in PARAMETERIZED_OPERATIONS
        for length in _possible_lengths(next_mask, layers - 1, next_need, forbid_rot13_caesar):
            result.update(_type_lengths(name, length))
    return frozenset(result)


@lru_cache(maxsize=None)
def _count_sequences(mask: int, layers: int, need_parameterized: bool, forbid_rot13_caesar: bool) -> int:
    """Count valid parameterized transform sequences (the naive search space)."""

    if layers == 0:
        return 0 if need_parameterized else 1
    if layers > bin(mask).count("1"):
        return 0
    total = 0
    for name in HARD_OPERATIONS:
        bit = _BIT[name]
        if not mask & bit:
            continue
        next_mask = mask & ~bit
        if forbid_rot13_caesar:
            if name == "caesar":
                next_mask &= ~_BIT["rot13"]
            elif name == "rot13":
                next_mask &= ~_BIT["caesar"]
        next_need = need_parameterized and name not in PARAMETERIZED_OPERATIONS
        choices = len(_PARAMETER_VALUES.get(name, (None,)))
        total += choices * _count_sequences(next_mask, layers - 1, next_need, forbid_rot13_caesar)
    return total


def count_hard_sequences() -> int:
    """Number of valid hard transform sequences (2,943,360 for the fixed spec)."""

    return _count_sequences(_HARD_MASK, HARD_LAYERS, True, True)


def count_legacy_sequences(layers: int) -> int:
    """Number of older 7-op, no-parameter sequences for 4 or 5 layers."""

    if layers not in LEGACY_LAYER_COUNTS:
        raise ValueError("legacy layer count must be 4 or 5")
    return _count_sequences(_LEGACY_MASK, layers, False, False)


def _looks_like_flag_shape(data: bytes) -> bool:
    """A flag after permutation/letter-shift operations only.

    rot13/caesar change letters but preserve every non-letter character;
    reverse/railfence preserve the character multiset.  Thus any state that
    still has a valid path to a flag using only those operations must have
    the flag's length and shape.
    """

    if len(data) != FLAG_LENGTH:
        return False
    if data.count(b"{") != 1 or data.count(b"}") != 1:
        return False
    for byte in data:
        if byte in (0x7B, 0x7D):
            continue
        if not (0x30 <= byte <= 0x39 or 0x41 <= byte <= 0x5A or 0x61 <= byte <= 0x7A):
            return False
    return True


@dataclass
class SearchStats:
    """Statistics for one search pass (primary or a fallback layer count)."""

    layers: int
    menu: tuple[str, ...]
    naive_sequences: int = 0
    nodes: int = 0
    attempts: int = 0
    valid_children: int = 0
    solutions: int = 0
    pruned_invalid: int = 0
    pruned_nonprintable: int = 0
    pruned_noncanonical: int = 0
    pruned_length: int = 0
    pruned_shape: int = 0
    pruned_completion: int = 0
    elapsed_seconds: float = 0.0
    completed: bool = True
    exhausted: bool = False
    flag: str | None = None
    transforms: list[str] | None = None

    def pruned_total(self) -> int:
        return (
            self.pruned_invalid
            + self.pruned_nonprintable
            + self.pruned_noncanonical
            + self.pruned_length
            + self.pruned_shape
            + self.pruned_completion
        )


@dataclass
class SolveResult:
    """Outcome of :func:`solve_hard`."""

    found: bool
    flag: str | None
    transforms: list[str] | None
    elapsed_seconds: float
    primary: SearchStats
    fallbacks: list[SearchStats] = field(default_factory=list)
    fallback_used: bool = False
    timed_out: bool = False
    flags: list[str] = field(default_factory=list)
    candidate_transforms: list[list[str]] = field(default_factory=list)
    ambiguous: bool = False

    @property
    def nodes(self) -> int:
        return self.primary.nodes + sum(item.nodes for item in self.fallbacks)

    @property
    def attempts(self) -> int:
        return self.primary.attempts + sum(item.attempts for item in self.fallbacks)

    @property
    def fallback(self) -> SearchStats | None:
        return self.fallbacks[0] if self.fallbacks else None

    @property
    def searches(self) -> list[SearchStats]:
        return [self.primary, *self.fallbacks]

    def to_dict(self) -> dict[str, Any]:
        return {
            "found": self.found,
            "flag": self.flag,
            "transforms": self.transforms,
            "flags": list(self.flags),
            "candidate_transforms": [list(item) for item in self.candidate_transforms],
            "ambiguous": self.ambiguous,
            "elapsed_seconds": round(self.elapsed_seconds, 6),
            "nodes": self.nodes,
            "attempts": self.attempts,
            "fallback_used": self.fallback_used,
            "timed_out": self.timed_out,
            "primary": {**asdict(self.primary), "pruned_total": self.primary.pruned_total()},
            "fallbacks": [
                {**asdict(item), "pruned_total": item.pruned_total()} for item in self.fallbacks
            ],
        }


def _derive_mask(menu: Sequence[str]) -> int:
    mask = 0
    for name in menu:
        mask |= _BIT[name]
    return mask


def _search(
    ciphertext: str,
    *,
    layers: int,
    menu: Sequence[str],
    require_parameterized: bool,
    forbid_rot13_caesar: bool,
    time_limit: float | None,
    collect_all: bool,
) -> tuple[SolveResult | None, SearchStats, bool]:
    """Run one pruned depth-first search.

    With ``collect_all=False`` the search stops at the first valid flag; with
    ``collect_all=True`` it keeps going and deduplicates flags, which exposes
    rare ciphertexts that have more than one flag-shaped preimage under the
    hard rules.  Returns ``(found_result_or_None, stats, timed_out)``.
    """

    stats = SearchStats(
        layers=layers,
        menu=tuple(menu),
        naive_sequences=_count_sequences(
            _derive_mask(menu), layers, require_parameterized, forbid_rot13_caesar
        ),
    )
    started = time.monotonic()
    deadline = None if time_limit is None else started + max(0.0, time_limit)
    mask = _derive_mask(menu)
    failed_states: set[tuple[bytes, int, bool]] = set()
    visited_states: set[tuple[bytes, int, bool]] = set()
    ciphertext_bytes = ciphertext.encode("ascii")

    def check_deadline() -> None:
        if deadline is not None and time.monotonic() >= deadline:
            raise SearchTimeout

    def dfs(
        data: bytes,
        depth: int,
        remaining_mask: int,
        used_parameterized: bool,
        path: list[str],
    ) -> list[tuple[str, list[str]]]:
        check_deadline()
        stats.nodes += 1
        remaining_layers = layers - depth
        need_parameterized = require_parameterized and not used_parameterized
        if len(data) not in _possible_lengths(
            remaining_mask, remaining_layers, need_parameterized, forbid_rot13_caesar
        ):
            stats.pruned_length += 1
            return []
        if remaining_layers == 0:
            match = FLAG_RE.fullmatch(data.decode("ascii"))
            if match and not need_parameterized:
                stats.solutions += 1
                return [(match.group(0), list(reversed(path)))]
            stats.pruned_completion += 1
            return []
        if remaining_mask & ~_LENGTH_PRESERVING_MASK == 0 and not _looks_like_flag_shape(data):
            stats.pruned_shape += 1
            return []
        cache_key = (data, remaining_mask, need_parameterized)
        if collect_all:
            if cache_key in visited_states:
                return []
        elif cache_key in failed_states:
            return []

        results: list[tuple[str, list[str]]] = []
        for name in _CANDIDATE_ORDER:
            bit = _BIT[name]
            if not remaining_mask & bit:
                continue
            values = _PARAMETER_VALUES.get(name, (None,))
            next_mask = remaining_mask & ~bit
            if forbid_rot13_caesar:
                if name == "caesar":
                    next_mask &= ~_BIT["rot13"]
                elif name == "rot13":
                    next_mask &= ~_BIT["caesar"]
            next_need = require_parameterized and not (
                used_parameterized or name in PARAMETERIZED_OPERATIONS
            )
            if name in LENGTH_PRESERVING_OPERATIONS and len(data) not in _possible_lengths(
                next_mask, remaining_layers - 1, next_need, forbid_rot13_caesar
            ):
                stats.pruned_length += len(values)
                continue
            for value in values:
                stats.attempts += 1
                decoded, reason = _inverse_step(data, name, value)
                if decoded is None:
                    if reason == "invalid":
                        stats.pruned_invalid += 1
                    elif reason == "nonprintable":
                        stats.pruned_nonprintable += 1
                    else:
                        stats.pruned_noncanonical += 1
                    continue
                stats.valid_children += 1
                child_path = [*path, _operation_label(name, value)]
                child_results = dfs(
                    decoded,
                    depth + 1,
                    next_mask,
                    used_parameterized or name in PARAMETERIZED_OPERATIONS,
                    child_path,
                )
                if child_results:
                    results.extend(child_results)
                    if not collect_all:
                        return results
        if collect_all:
            visited_states.add(cache_key)
        else:
            failed_states.add(cache_key)
        return results

    timed_out = False
    found_pairs: list[tuple[str, list[str]]] = []
    try:
        found_pairs = dfs(ciphertext_bytes, 0, mask, False, [])
    except SearchTimeout:
        timed_out = True
    # Several transform paths can yield the same flag (for example base64 and
    # base64url on data without +/ or a no-op URL layer).  Keep the first
    # transform sequence per distinct flag.
    unique: dict[str, list[str]] = {}
    for flag, transforms in found_pairs:
        unique.setdefault(flag, transforms)
    found_pairs = list(unique.items())
    stats.elapsed_seconds = time.monotonic() - started
    stats.completed = not timed_out
    if found_pairs:
        stats.solutions = len(found_pairs)
        stats.exhausted = bool(collect_all)
        flags = [flag for flag, _ in found_pairs]
        candidate_transforms = [transforms for _, transforms in found_pairs]
        flag, transforms = found_pairs[0]
        stats.flag = flag
        stats.transforms = transforms
        result = SolveResult(
            found=True,
            flag=flag,
            transforms=transforms,
            elapsed_seconds=stats.elapsed_seconds,
            primary=stats,
            flags=flags,
            candidate_transforms=candidate_transforms,
            ambiguous=len(flags) > 1,
        )
        return result, stats, False
    stats.exhausted = not timed_out
    return None, stats, timed_out


def solve_hard(
    ciphertext: str,
    *,
    allow_fallback: bool = True,
    time_limit: float | None = None,
    collect_all: bool = True,
) -> SolveResult:
    """Solve a hard ciphertext and return the flag, transforms, stats and timing.

    The primary pass covers the exact current hard rules: six distinct
    operations from the 10-operation menu.  When that pass is exhausted without
    a flag and ``allow_fallback`` is true, the legacy 5-layer then 4-layer
    7-operation menu is tried (round5-era ciphertexts).

    By default every valid candidate flag is collected (``collect_all=True``)
    and ``result.ambiguous`` is set when more than one distinct flag-shaped
    preimage exists.  Pass ``collect_all=False`` for a faster first-solution
    search; on extremely rare ambiguous ciphertexts the first candidate is not
    guaranteed to be the host-issued flag.
    """

    if not isinstance(ciphertext, str) or not ciphertext:
        raise ValueError("ciphertext must be a non-empty string")
    try:
        ciphertext_bytes = ciphertext.encode("ascii")
    except UnicodeEncodeError as exc:
        raise ValueError("ciphertext must be ASCII") from exc
    if not _is_printable_ascii(ciphertext_bytes):
        raise ValueError("ciphertext must be printable ASCII")
    if time_limit is not None and time_limit <= 0:
        raise ValueError("time_limit must be positive")
    started = time.monotonic()
    primary_result, primary_stats, primary_timed_out = _search(
        ciphertext,
        layers=HARD_LAYERS,
        menu=HARD_OPERATIONS,
        require_parameterized=True,
        forbid_rot13_caesar=True,
        time_limit=time_limit,
        collect_all=collect_all,
    )
    if primary_result is not None:
        return primary_result
    fallbacks: list[SearchStats] = []
    fallback_used = False
    timed_out = primary_timed_out
    if allow_fallback and not primary_timed_out:
        for layers in LEGACY_LAYER_COUNTS:
            remaining_limit = None
            if time_limit is not None:
                remaining_limit = time_limit - (time.monotonic() - started)
                if remaining_limit <= 0:
                    timed_out = True
                    break
            result, stats, layer_timed_out = _search(
                ciphertext,
                layers=layers,
                menu=LEGACY_OPERATIONS,
                require_parameterized=False,
                forbid_rot13_caesar=False,
                time_limit=remaining_limit,
                collect_all=collect_all,
            )
            fallbacks.append(stats)
            timed_out = timed_out or layer_timed_out
            if result is not None:
                fallback_used = True
                result.primary = primary_stats
                result.fallbacks = fallbacks
                result.fallback_used = True
                result.elapsed_seconds = time.monotonic() - started
                result.timed_out = False
                return result
            if layer_timed_out:
                break
    return SolveResult(
        found=False,
        flag=None,
        transforms=None,
        elapsed_seconds=time.monotonic() - started,
        primary=primary_stats,
        fallbacks=fallbacks,
        fallback_used=fallback_used,
        timed_out=timed_out,
    )


# Friendly alias for callers that do not know the difficulty name.
solve = solve_hard


def _random_flag(rng: random.Random) -> str:
    return "FLAG{" + "".join(rng.choice("0123456789abcdef") for _ in range(32)) + "}"


def find_identity_layers(flag: str, transforms: Sequence[str]) -> list[tuple[int, str]]:
    """Return one-based ``(layer, label)`` entries whose output equals their input."""

    data = flag.encode("ascii")
    identities: list[tuple[int, str]] = []
    for index, label in enumerate(transforms, start=1):
        name, param = _parse_operation(label)
        following = _forward_bytes(data, name, param)
        if following == data:
            identities.append((index, label))
        data = following
    return identities


def random_hard_design(rng: random.Random) -> list[str]:
    """Sample a valid hard transform sequence uniformly by rejection."""

    while True:
        chosen = rng.sample(HARD_OPERATIONS, HARD_LAYERS)
        if not any(name in PARAMETERIZED_OPERATIONS for name in chosen):
            continue
        if "rot13" in chosen and "caesar" in chosen:
            continue
        break
    rng.shuffle(chosen)
    labels: list[str] = []
    for name in chosen:
        if name == "caesar":
            labels.append(f"caesar:{rng.choice(CAESAR_SHIFTS)}")
        elif name == "railfence":
            labels.append(f"railfence:{rng.choice(RAILFENCE_RAILS)}")
        else:
            labels.append(name)
    return labels


# Deliberately awkward but valid designs: both parameters, boundary values,
# parameters at the outermost layers, and mixed total/expanding operations.
BOUNDARY_DESIGNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "both-params-inner",
        ("base64", "hex", "base64url", "caesar:25", "railfence:5", "reverse"),
    ),
    (
        "both-params-outer",
        ("base64", "base32", "hex", "base85", "caesar:25", "railfence:5"),
    ),
    (
        "both-params-middle",
        ("base64url", "caesar:1", "railfence:2", "base85", "url", "hex"),
    ),
    (
        "railfence-only-with-rot13",
        ("rot13", "base32", "railfence:3", "base64", "hex", "base85"),
    ),
    (
        "caesar-only-min-shift",
        ("caesar:1", "base64", "base32", "hex", "base85", "url"),
    ),
    (
        "caesar-only-max-shift-outer",
        ("base64url", "base32", "hex", "base85", "url", "caesar:25"),
    ),
    (
        "all-expanding-plus-both-params",
        ("base64url", "base32", "hex", "base85", "caesar:17", "railfence:4"),
    ),
    (
        "outer-reverse-inner-both-params",
        ("railfence:2", "caesar:24", "base64", "base64url", "base85", "reverse"),
    ),
    (
        "rot13-and-railfence",
        ("base64", "rot13", "base64url", "base32", "railfence:4", "base85"),
    ),
    (
        "railfence-min-caesar-max-outer",
        ("railfence:2", "base64", "hex", "base85", "url", "caesar:25"),
    ),
)


def _percentile(sorted_values: Sequence[float], fraction: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    position = (len(sorted_values) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(sorted_values) - 1)
    weight = position - lower
    return sorted_values[lower] * (1 - weight) + sorted_values[upper] * weight


def _summarize(values: Sequence[float]) -> dict[str, float]:
    ordered = sorted(values)
    return {
        "min": round(ordered[0], 6) if ordered else 0.0,
        "median": round(_percentile(ordered, 0.5), 6),
        "mean": round(sum(ordered) / len(ordered), 6) if ordered else 0.0,
        "p95": round(_percentile(ordered, 0.95), 6),
        "max": round(ordered[-1], 6) if ordered else 0.0,
    }


def run_benchmark(
    count: int = 24,
    *,
    seed: int = 20270101,
    include_boundary: bool = True,
    allow_fallback: bool = False,
    time_limit_per_design: float | None = 60.0,
    collect_all: bool = True,
) -> dict[str, Any]:
    """Solve boundary + random hard designs and summarize timing and nodes.

    ``flag_matches`` means the host-generated flag is among the solver's
    candidates.  With the default ``collect_all=True`` the search is exhaustive
    and also reports how many designs are ambiguous (more than one valid flag).
    """

    if count < 0:
        raise ValueError("count must be non-negative")
    rng = random.Random(seed)
    plans: list[tuple[str, list[str], str]] = []
    if include_boundary:
        for label, transforms in BOUNDARY_DESIGNS:
            flag = _random_flag(rng)
            for _ in range(100):
                if not find_identity_layers(flag, list(transforms)) and not find_identity_layers(
                    BENCHMARK_SAMPLE_FLAG, list(transforms)
                ):
                    break
                flag = _random_flag(rng)
            plans.append((label, list(transforms), flag))
    for index in range(count):
        # Host validation now rejects any identity layer, so the benchmark
        # samples valid six-effective-layer designs (including caesar/railfence
        # boundary values and awkward ordering).
        for _ in range(1000):
            transforms = random_hard_design(rng)
            flag = _random_flag(rng)
            if not find_identity_layers(flag, transforms) and not find_identity_layers(
                BENCHMARK_SAMPLE_FLAG, transforms
            ):
                break
        else:
            raise RuntimeError("could not generate a non-identity hard design")
        plans.append((f"random-{index + 1:02d}", transforms, flag))

    entries: list[dict[str, Any]] = []
    for label, transforms, flag in plans:
        ciphertext = encode_flag(flag, transforms)
        result = solve_hard(
            ciphertext,
            allow_fallback=allow_fallback,
            time_limit=time_limit_per_design,
            collect_all=collect_all,
        )
        entries.append(
            {
                "label": label,
                "transforms": transforms,
                "ciphertext_length": len(ciphertext),
                "found": result.found,
                "flag_matches": flag in result.flags,
                "first_flag_matches": result.flag == flag,
                "candidate_count": len(result.flags),
                "ambiguous": result.ambiguous,
                "elapsed_seconds": round(result.elapsed_seconds, 6),
                "nodes": result.nodes,
                "attempts": result.attempts,
                "fallback_used": result.fallback_used,
                "timed_out": result.timed_out,
                "recovered_transforms": result.transforms,
                "candidate_transforms": [list(item) for item in result.candidate_transforms],
                "primary": {
                    **asdict(result.primary),
                    "pruned_total": result.primary.pruned_total(),
                },
            }
        )
    solved = [entry for entry in entries if entry["found"] and entry["flag_matches"]]
    elapsed_values = [entry["elapsed_seconds"] for entry in solved]
    node_values = [float(entry["nodes"]) for entry in solved]
    attempt_values = [float(entry["attempts"]) for entry in solved]
    worst = max(solved, key=lambda entry: entry["elapsed_seconds"]) if solved else None
    worst_nodes = max(solved, key=lambda entry: entry["nodes"]) if solved else None
    summary = {
        "designs": len(entries),
        "boundary_designs": len(BOUNDARY_DESIGNS) if include_boundary else 0,
        "random_designs": count,
        "seed": seed,
        "collect_all": collect_all,
        "non_identity_enforced": True,
        "solved": len(solved),
        "failed": len(entries) - len(solved),
        "ambiguous": sum(1 for entry in entries if entry["ambiguous"]),
        "first_flag_matches": sum(1 for entry in entries if entry["first_flag_matches"]),
        "naive_hard_sequences": count_hard_sequences(),
        "elapsed_seconds": _summarize(elapsed_values),
        "nodes": {
            key: int(round(value)) for key, value in _summarize(node_values).items()
        },
        "attempts": {
            key: int(round(value)) for key, value in _summarize(attempt_values).items()
        },
        "worst_elapsed": None
        if worst is None
        else {
            "label": worst["label"],
            "transforms": worst["transforms"],
            "elapsed_seconds": worst["elapsed_seconds"],
            "nodes": worst["nodes"],
            "attempts": worst["attempts"],
        },
        "worst_nodes": None
        if worst_nodes is None
        else {
            "label": worst_nodes["label"],
            "transforms": worst_nodes["transforms"],
            "elapsed_seconds": worst_nodes["elapsed_seconds"],
            "nodes": worst_nodes["nodes"],
            "attempts": worst_nodes["attempts"],
        },
        "entries": entries,
    }
    return summary


def _format_summary(summary: dict[str, Any]) -> str:
    lines = [
        (
            f"designs={summary['designs']} solved={summary['solved']} "
            f"failed={summary['failed']} ambiguous={summary['ambiguous']} "
            f"naive_hard_sequences={summary['naive_hard_sequences']}"
        ),
        (
            "elapsed(s) min={min} median={median} mean={mean} p95={p95} max={max}".format(
                **summary["elapsed_seconds"]
            )
        ),
        "nodes min={min} median={median} mean={mean} p95={p95} max={max}".format(**summary["nodes"]),
        "attempts min={min} median={median} mean={mean} p95={p95} max={max}".format(
            **summary["attempts"]
        ),
    ]
    for entry in summary["entries"]:
        lines.append(
            "  {label:<36} found={found!s:<5} elapsed={elapsed_seconds:.4f}s "
            "nodes={nodes:<7} attempts={attempts:<8} transforms={transforms}".format(
                **entry
            )
        )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Reference solver and benchmark for CTF Arena hard encoding rounds.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--ciphertext", help="hard ciphertext to solve (ASCII)")
    parser.add_argument("--ciphertext-file", help="read the ciphertext from a file")
    parser.add_argument(
        "--no-fallback",
        action="store_true",
        help="do not try the legacy 4-5 layer / 7-operation menu after the hard search",
    )
    parser.add_argument("--time-limit", type=float, default=None, help="total wall-clock limit in seconds")
    parser.add_argument(
        "--first-only",
        action="store_true",
        help="stop at the first candidate flag (faster, but rare ambiguous ciphertexts may return the non-host candidate)",
    )
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    parser.add_argument("--benchmark", type=int, metavar="N", help="run N random hard designs plus boundaries")
    parser.add_argument("--seed", type=int, default=20270101, help="seed for benchmark generation")
    parser.add_argument("--no-boundary", action="store_true", help="omit fixed boundary designs from a benchmark")
    parser.add_argument(
        "--time-limit-per-design",
        type=float,
        default=60.0,
        help="per-design time limit during --benchmark (default: 60s)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.benchmark is not None:
        if args.ciphertext or args.ciphertext_file:
            print("error: --benchmark cannot be combined with a ciphertext", file=sys.stderr)
            return 2
        try:
            summary = run_benchmark(
                args.benchmark,
                seed=args.seed,
                include_boundary=not args.no_boundary,
                allow_fallback=not args.no_fallback,
                time_limit_per_design=args.time_limit_per_design,
                collect_all=not args.first_only,
            )
        except Exception as exc:
            print(f"[error] {type(exc).__name__}: {exc}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
        else:
            print(_format_summary(summary))
        return 0 if summary["failed"] == 0 else 1
    if args.ciphertext_file:
        if args.ciphertext:
            print("error: use either --ciphertext or --ciphertext-file", file=sys.stderr)
            return 2
        try:
            ciphertext = open(args.ciphertext_file, "r", encoding="utf-8").read().strip()
        except OSError as exc:
            print(f"[error] cannot read ciphertext file: {exc}", file=sys.stderr)
            return 2
    elif args.ciphertext is not None:
        ciphertext = args.ciphertext
    else:
        print("error: --ciphertext, --ciphertext-file or --benchmark is required", file=sys.stderr)
        return 2
    try:
        result = solve_hard(
            ciphertext,
            allow_fallback=not args.no_fallback,
            time_limit=args.time_limit,
            collect_all=not args.first_only,
        )
    except Exception as exc:
        print(f"[error] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    elif result.found:
        print(f"FLAG (first candidate): {result.flag}" if result.ambiguous else f"FLAG: {result.flag}")
        if result.ambiguous:
            print(f"WARNING: ambiguous ciphertext with {len(result.flags)} candidate flags:")
            for index, (candidate, transforms) in enumerate(zip(result.flags, result.candidate_transforms)):
                print(f"  candidate[{index}]: {candidate}  transforms={transforms}")
        print(f"transforms: {result.transforms}")
        print(
            f"nodes={result.nodes} attempts={result.attempts} "
            f"elapsed={result.elapsed_seconds:.4f}s fallback_used={result.fallback_used}"
        )
    else:
        print("NO_CANDIDATE")
        print(
            f"nodes={result.nodes} attempts={result.attempts} "
            f"elapsed={result.elapsed_seconds:.4f}s timed_out={result.timed_out}"
        )
    return 0 if result.found else 1


if __name__ == "__main__":
    raise SystemExit(main())

"""SemVer 2.0.0 & PEP 440 version comparison and exact VersionSet interval algebra."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Iterable, List, Optional, Sequence, Tuple, Union


# Pre-release identifier: either int (numeric) or str (alphanumeric)
PreIdent = Union[int, str]

_VERSION_RE = re.compile(
    r"^[vV]?"
    r"(?P<major>0|[1-9]\d*)"
    r"(?:\.(?P<minor>0|[1-9]\d*))?"
    r"(?:\.(?P<patch>0|[1-9]\d*))?"
    r"(?:(?P<pep_pre>(?:a|alpha|b|beta|rc|c|pre|preview|dev)\d*)"
    r"|\.(?P<pep_dot_pre>(?:a|alpha|b|beta|rc|c|pre|preview|dev|post)\d*)"
    r"|-(?P<pre>[0-9A-Za-z.-]+))?"
    r"(?:\+(?P<build>[0-9A-Za-z.-]+))?$"
)

_PEP_PRE_SPLIT = re.compile(r"^([a-zA-Z]+)(\d*)$")

_PEP_TAG_MAP = {
    "dev": "dev",
    "a": "alpha",
    "alpha": "alpha",
    "b": "beta",
    "beta": "beta",
    "c": "rc",
    "rc": "rc",
    "pre": "rc",
    "preview": "rc",
}


def _parse_prerelease(raw: str) -> Tuple[PreIdent, ...]:
    parts: List[PreIdent] = []
    for token in raw.split("."):
        if not token:
            raise ValueError(f"Empty pre-release identifier in '{raw}'")
        if token.isdigit():
            parts.append(int(token))
        else:
            # Handle tokens like 'alpha1' vs 'alpha' consistently
            parts.append(token)
    return tuple(parts)


@dataclass(frozen=True)
class Version:
    """SemVer 2.0.0 version (with relaxed PEP 440 parsing support)."""

    major: int
    minor: int = 0
    patch: int = 0
    prerelease: Tuple[PreIdent, ...] = ()
    build: str = ""
    post: int = 0  # Optional PEP 440 .postN support (0 means normal release)

    @classmethod
    def parse(cls, text: str) -> "Version":
        s = text.strip()
        m = _VERSION_RE.match(s)
        if not m:
            raise ValueError(f"Invalid version string: '{text}'")

        major = int(m.group("major"))
        minor = int(m.group("minor")) if m.group("minor") is not None else 0
        patch = int(m.group("patch")) if m.group("patch") is not None else 0
        build = m.group("build") or ""
        prerelease: Tuple[PreIdent, ...] = ()
        post = 0

        if m.group("pre"):
            prerelease = _parse_prerelease(m.group("pre"))
        elif m.group("pep_pre") or m.group("pep_dot_pre"):
            tag_raw = (m.group("pep_pre") or m.group("pep_dot_pre")).lower()
            tm = _PEP_PRE_SPLIT.match(tag_raw)
            if not tm:
                raise ValueError(f"Invalid pre-release tag in '{text}'")
            word, num = tm.group(1), tm.group(2)
            if word == "post":
                post = int(num) if num else 1
            else:
                norm = _PEP_TAG_MAP.get(word, word)
                prerelease = (norm, int(num)) if num else (norm, 0)

        return cls(
            major=major,
            minor=minor,
            patch=patch,
            prerelease=prerelease,
            build=build,
            post=post,
        )

    @property
    def is_prerelease(self) -> bool:
        return bool(self.prerelease)

    def _cmp_tuple(self) -> Tuple:
        # SemVer 2.0.0:
        # 1. major, minor, patch
        # 2. prerelease < normal release < post release
        # 3. For prerelease identifiers: int < str
        if self.prerelease:
            phase = 0
            pre_key = tuple(
                (0, ident) if isinstance(ident, int) else (1, ident)
                for ident in self.prerelease
            )
        elif self.post > 0:
            phase = 2
            pre_key = ((0, self.post),)
        else:
            phase = 1
            pre_key = ()
        return (self.major, self.minor, self.patch, phase, pre_key)

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self._cmp_tuple() < other._cmp_tuple()

    def __le__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self._cmp_tuple() <= other._cmp_tuple()

    def __gt__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self._cmp_tuple() > other._cmp_tuple()

    def __ge__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self._cmp_tuple() >= other._cmp_tuple()

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        # SemVer 2.0.0: build metadata does not affect precedence/equality
        return self._cmp_tuple() == other._cmp_tuple()

    def __hash__(self) -> int:
        return hash(self._cmp_tuple())

    def next_major(self) -> "Version":
        return Version(self.major + 1, 0, 0)

    def next_minor(self) -> "Version":
        return Version(self.major, self.minor + 1, 0)

    def next_patch(self) -> "Version":
        return Version(self.major, self.minor, self.patch + 1)

    def __str__(self) -> str:
        base = f"{self.major}.{self.minor}.{self.patch}"
        if self.prerelease:
            base += "-" + ".".join(str(x) for x in self.prerelease)
        elif self.post > 0:
            base += f".post{self.post}"
        if self.build:
            base += f"+{self.build}"
        return base

    def __repr__(self) -> str:
        return f"Version('{self}')"


@dataclass(frozen=True)
class VersionRange:
    """A single contiguous, non-empty interval of versions.

    min_ver=None means -infinity; max_ver=None means +infinity.
    """

    min_ver: Optional[Version] = None
    max_ver: Optional[Version] = None
    include_min: bool = False
    include_max: bool = False

    def __post_init__(self) -> None:
        if self.min_ver is None and self.include_min:
            object.__setattr__(self, "include_min", False)
        if self.max_ver is None and self.include_max:
            object.__setattr__(self, "include_max", False)

    def is_empty(self) -> bool:
        if self.min_ver is not None and self.max_ver is not None:
            if self.min_ver > self.max_ver:
                return True
            if self.min_ver == self.max_ver and not (self.include_min and self.include_max):
                return True
        return False

    def is_any(self) -> bool:
        return self.min_ver is None and self.max_ver is None

    def is_exact(self) -> bool:
        return (
            self.min_ver is not None
            and self.max_ver is not None
            and self.min_ver == self.max_ver
            and self.include_min
            and self.include_max
        )

    def contains(self, version: Version) -> bool:
        if self.min_ver is not None:
            if version < self.min_ver:
                return False
            if version == self.min_ver and not self.include_min:
                return False
        if self.max_ver is not None:
            if version > self.max_ver:
                return False
            if version == self.max_ver and not self.include_max:
                return False
        return True

    def intersect(self, other: "VersionRange") -> Optional["VersionRange"]:
        # Lower bound: take the stricter (higher) one
        if self.min_ver is None:
            min_v, inc_min = other.min_ver, other.include_min
        elif other.min_ver is None:
            min_v, inc_min = self.min_ver, self.include_min
        elif self.min_ver > other.min_ver:
            min_v, inc_min = self.min_ver, self.include_min
        elif other.min_ver > self.min_ver:
            min_v, inc_min = other.min_ver, other.include_min
        else:
            min_v, inc_min = self.min_ver, (self.include_min and other.include_min)

        # Upper bound: take the stricter (lower) one
        if self.max_ver is None:
            max_v, inc_max = other.max_ver, other.include_max
        elif other.max_ver is None:
            max_v, inc_max = self.max_ver, self.include_max
        elif self.max_ver < other.max_ver:
            max_v, inc_max = self.max_ver, self.include_max
        elif other.max_ver < self.max_ver:
            max_v, inc_max = other.max_ver, other.include_max
        else:
            max_v, inc_max = self.max_ver, (self.include_max and other.include_max)

        candidate = VersionRange(min_v, max_v, inc_min, inc_max)
        return None if candidate.is_empty() else candidate

    def lower_sort_key(self) -> Tuple:
        if self.min_ver is None:
            return (0,)
        # Inclusive comes before exclusive at the same version
        return (1, self.min_ver, 0 if self.include_min else 1)

    def upper_sort_key(self) -> Tuple:
        if self.max_ver is None:
            return (2,)
        # Exclusive comes before inclusive at the same version
        return (1, self.max_ver, 0 if not self.include_max else 1)

    def can_merge(self, other: "VersionRange") -> bool:
        """True if two ranges (with self starting <= other) overlap or touch seamlessly."""
        if self.max_ver is None:
            return True
        if other.min_ver is None:
            return True
        if self.max_ver > other.min_ver:
            return True
        if self.max_ver == other.min_ver:
            return self.include_max or other.include_min
        return False

    def merge(self, other: "VersionRange") -> "VersionRange":
        # Choose earlier lower bound
        if self.lower_sort_key() <= other.lower_sort_key():
            min_v, inc_min = self.min_ver, self.include_min
        else:
            min_v, inc_min = other.min_ver, other.include_min
        # Choose later upper bound
        if self.upper_sort_key() >= other.upper_sort_key():
            max_v, inc_max = self.max_ver, self.include_max
        else:
            max_v, inc_max = other.max_ver, other.include_max
        return VersionRange(min_v, max_v, inc_min, inc_max)

    def pretty(self) -> str:
        if self.is_any():
            return "any"
        if self.is_exact():
            return f"={self.min_ver}"
        parts: List[str] = []
        if self.min_ver is not None:
            op = ">=" if self.include_min else ">"
            parts.append(f"{op}{self.min_ver}")
        if self.max_ver is not None:
            op = "<=" if self.include_max else "<"
            parts.append(f"{op}{self.max_ver}")
        return " ".join(parts)

    def __str__(self) -> str:
        return self.pretty()


@dataclass(frozen=True)
class VersionSet:
    """Canonical Boolean algebra over version intervals (sorted, disjoint, merged)."""

    ranges: Tuple[VersionRange, ...]

    @classmethod
    def empty(cls) -> "VersionSet":
        return cls(())

    @classmethod
    def any(cls) -> "VersionSet":
        return cls((VersionRange(None, None, False, False),))

    @classmethod
    def exact(cls, version: Version) -> "VersionSet":
        return cls((VersionRange(version, version, True, True),))

    @classmethod
    def from_range(cls, vr: VersionRange) -> "VersionSet":
        if vr.is_empty():
            return cls.empty()
        return cls((vr,))

    @classmethod
    def from_ranges(cls, raw_ranges: Iterable[VersionRange]) -> "VersionSet":
        valid = [r for r in raw_ranges if not r.is_empty()]
        if not valid:
            return cls.empty()
        valid.sort(key=lambda r: (r.lower_sort_key(), r.upper_sort_key()))
        merged: List[VersionRange] = [valid[0]]
        for r in valid[1:]:
            if merged[-1].can_merge(r):
                merged[-1] = merged[-1].merge(r)
            else:
                merged.append(r)
        return cls(tuple(merged))

    def is_empty(self) -> bool:
        return len(self.ranges) == 0

    def is_any(self) -> bool:
        return len(self.ranges) == 1 and self.ranges[0].is_any()

    def single_version(self) -> Optional[Version]:
        if len(self.ranges) == 1 and self.ranges[0].is_exact():
            return self.ranges[0].min_ver
        return None

    def contains(self, version: Version) -> bool:
        return any(r.contains(version) for r in self.ranges)

    def union(self, other: "VersionSet") -> "VersionSet":
        if self.is_empty():
            return other
        if other.is_empty():
            return self
        if self.is_any() or other.is_any():
            return VersionSet.any()
        return VersionSet.from_ranges((*self.ranges, *other.ranges))

    def intersect(self, other: "VersionSet") -> "VersionSet":
        if self.is_empty() or other.is_empty():
            return VersionSet.empty()
        if self.is_any():
            return other
        if other.is_any():
            return self
        result: List[VersionRange] = []
        i = j = 0
        while i < len(self.ranges) and j < len(other.ranges):
            a = self.ranges[i]
            b = other.ranges[j]
            inter = a.intersect(b)
            if inter is not None:
                result.append(inter)
            if a.upper_sort_key() <= b.upper_sort_key():
                i += 1
            else:
                j += 1
        return VersionSet(tuple(result))

    def complement(self) -> "VersionSet":
        if self.is_empty():
            return VersionSet.any()
        if self.is_any():
            return VersionSet.empty()

        result: List[VersionRange] = []
        cur_min: Optional[Version] = None
        cur_inc_min = False

        for r in self.ranges:
            if r.min_ver is not None:
                gap = VersionRange(
                    min_ver=cur_min,
                    max_ver=r.min_ver,
                    include_min=cur_inc_min,
                    include_max=not r.include_min,
                )
                if not gap.is_empty():
                    result.append(gap)
            if r.max_ver is None:
                return VersionSet(tuple(result))
            cur_min = r.max_ver
            cur_inc_min = not r.include_max

        tail = VersionRange(cur_min, None, cur_inc_min, False)
        if not tail.is_empty():
            result.append(tail)
        return VersionSet(tuple(result))

    def difference(self, other: "VersionSet") -> "VersionSet":
        return self.intersect(other.complement())

    def is_subset_of(self, other: "VersionSet") -> bool:
        return self.difference(other).is_empty()

    def is_disjoint(self, other: "VersionSet") -> bool:
        return self.intersect(other).is_empty()

    def pretty(self) -> str:
        if self.is_empty():
            return "∅"
        if self.is_any():
            return "any"
        # Detect clean single-point exclusion: (-inf, v) U (v, +inf) -> !=v
        if (
            len(self.ranges) == 2
            and self.ranges[0].min_ver is None
            and not self.ranges[0].include_max
            and self.ranges[1].max_ver is None
            and not self.ranges[1].include_min
            and self.ranges[0].max_ver == self.ranges[1].min_ver
        ):
            return f"!={self.ranges[0].max_ver}"
        return " || ".join(r.pretty() for r in self.ranges)

    def __str__(self) -> str:
        return self.pretty()


# ---------------------------------------------------------------------------
# Multi-Ecosystem Constraint Parser (SemVer / npm / Cargo / PEP 440)
# ---------------------------------------------------------------------------

_PARTIAL_NUM = r"(?:0|[1-9]\d*|x|X|\*)"
_HYPHEN_RE = re.compile(
    r"^\s*([vV]?\d+(?:\.\d+){0,2}(?:-[0-9A-Za-z.-]+)?)\s+-\s+([vV]?\d+(?:\.\d+){0,2}(?:-[0-9A-Za-z.-]+)?)\s*$"
)
_COMP_TOKEN_RE = re.compile(
    r"(===|==|~=|!=|>=|<=|>|<|\^|~|=)?\s*([^\s,]+)"
)


def _split_partial(raw: str) -> Tuple[Optional[int], Optional[int], Optional[int], str]:
    s = raw.strip()
    if s.startswith(("v", "V")):
        s = s[1:]
    # Strip build metadata
    s = s.split("+", 1)[0]
    pre = ""
    if "-" in s:
        s, pre = s.split("-", 1)
    parts = s.split(".")
    if len(parts) > 3:
        raise ValueError(f"Too many numeric segments in '{raw}'")

    def parse_seg(tok: str) -> Optional[int]:
        if tok in ("*", "x", "X"):
            return None
        if not tok.isdigit():
            raise ValueError(f"Invalid version segment '{tok}' in '{raw}'")
        return int(tok)

    nums = [parse_seg(p) for p in parts]
    while len(nums) < 3:
        nums.append(None)
    return nums[0], nums[1], nums[2], pre


def _parse_single_atom(op: str, raw: str) -> VersionSet:
    s = raw.strip()
    if s in ("*", "x", "X", "any"):
        if op == "!=":
            return VersionSet.empty()
        return VersionSet.any()

    # Check wildcard segments like 1.*, 1.2.x, ==1.4.*
    stripped_check = s.lstrip("vV")
    if any(ch in stripped_check for ch in ("*", "x", "X")) and "-" not in stripped_check:
        maj, min_, pat, _ = _split_partial(s)
        if maj is None:
            vs = VersionSet.any()
        elif min_ is None:
            vs = VersionSet.from_range(
                VersionRange(Version(maj, 0, 0), Version(maj + 1, 0, 0), True, False)
            )
        elif pat is None:
            vs = VersionSet.from_range(
                VersionRange(Version(maj, min_, 0), Version(maj, min_ + 1, 0), True, False)
            )
        else:
            vs = VersionSet.exact(Version(maj, min_, pat))
        return vs.complement() if op == "!=" else vs

    # Caret (^): npm / Cargo SemVer compatible
    if op == "^":
        maj, min_, pat, pre = _split_partial(s)
        if maj is None:
            return VersionSet.any()
        low = Version.parse(s)
        if maj > 0:
            high = Version(maj + 1, 0, 0)
        elif min_ is None:
            high = Version(1, 0, 0)
        elif min_ > 0:
            high = Version(0, min_ + 1, 0)
        elif pat is None:
            high = Version(0, 1, 0)
        else:
            high = Version(0, 0, pat + 1)
        return VersionSet.from_range(VersionRange(low, high, True, False))

    # Tilde (~): npm / Cargo patch-level compatible
    if op == "~":
        maj, min_, pat, _ = _split_partial(s)
        if maj is None:
            return VersionSet.any()
        low = Version.parse(s)
        if min_ is None:
            high = Version(maj + 1, 0, 0)
        else:
            high = Version(maj, min_ + 1, 0)
        return VersionSet.from_range(VersionRange(low, high, True, False))

    # PEP 440 compatible release (~=):
    # ~=1.4.2 -> >=1.4.2 <1.5.0 ; ~=1.4 -> >=1.4.0 <2.0.0
    if op == "~=":
        maj, min_, pat, _ = _split_partial(s)
        if maj is None or min_ is None:
            raise ValueError(f"PEP 440 '~=' requires at least major.minor: '~={s}'")
        low = Version.parse(s)
        if pat is None:
            high = Version(maj + 1, 0, 0)
        else:
            high = Version(maj, min_ + 1, 0)
        return VersionSet.from_range(VersionRange(low, high, True, False))

    # Exact / partial bare version or comparator
    if op in ("", "=", "==", "==="):
        # If bare partial like "1.2" with no operator -> treat as >=1.2.0 <1.3.0
        # If explicit =1.2 or ==1.2 -> exact 1.2.0
        if op == "" and "-" not in s and not re.search(r"[a-zA-Z]", s.lstrip("vV")):
            segs = s.lstrip("vV").split(".")
            if len(segs) == 1:
                m = int(segs[0])
                return VersionSet.from_range(
                    VersionRange(Version(m, 0, 0), Version(m + 1, 0, 0), True, False)
                )
            if len(segs) == 2:
                m, n = int(segs[0]), int(segs[1])
                return VersionSet.from_range(
                    VersionRange(Version(m, n, 0), Version(m, n + 1, 0), True, False)
                )
        return VersionSet.exact(Version.parse(s))

    v = Version.parse(s)
    if op == "!=":
        return VersionSet.exact(v).complement()
    if op == ">=":
        return VersionSet.from_range(VersionRange(v, None, True, False))
    if op == ">":
        return VersionSet.from_range(VersionRange(v, None, False, False))
    if op == "<=":
        return VersionSet.from_range(VersionRange(None, v, False, True))
    if op == "<":
        return VersionSet.from_range(VersionRange(None, v, False, False))

    raise ValueError(f"Unsupported operator '{op}' in '{op}{raw}'")


def _parse_conjunction(clause: str) -> VersionSet:
    s = clause.strip()
    if not s or s in ("*", "any"):
        return VersionSet.any()
    if s in ("∅", "empty", "none"):
        return VersionSet.empty()

    # Check hyphen range: "1.2.0 - 2.3.4"
    hm = _HYPHEN_RE.match(s)
    if hm:
        low_s, high_s = hm.group(1), hm.group(2)
        low = Version.parse(low_s)
        # SemVer npm hyphen range: partial upper bound is exclusive of next segment
        h_segs = high_s.lstrip("vV").split("-")[0].split(".")
        if len(h_segs) == 1:
            high_v = Version(int(h_segs[0]) + 1, 0, 0)
            return VersionSet.from_range(VersionRange(low, high_v, True, False))
        if len(h_segs) == 2:
            high_v = Version(int(h_segs[0]), int(h_segs[1]) + 1, 0)
            return VersionSet.from_range(VersionRange(low, high_v, True, False))
        high = Version.parse(high_s)
        return VersionSet.from_range(VersionRange(low, high, True, True))

    # Split by commas or whitespace while keeping operators attached to versions
    # First normalize spaces after operators (e.g. ">= 1.0.0" -> ">=1.0.0")
    normalized = re.sub(r"(===|==|~=|!=|>=|<=|>|<|\^|~|=)\s+", r"\1", s)
    raw_tokens = [tok for tok in re.split(r"[\s,]+", normalized) if tok]
    if not raw_tokens:
        return VersionSet.any()

    acc = VersionSet.any()
    for tok in raw_tokens:
        m = _COMP_TOKEN_RE.fullmatch(tok)
        if not m:
            raise ValueError(f"Invalid version constraint token: '{tok}'")
        op = m.group(1) or ""
        ver_str = m.group(2)
        atom = _parse_single_atom(op, ver_str)
        acc = acc.intersect(atom)
    return acc


def parse_constraint(expr: str) -> VersionSet:
    """Parse a SemVer/npm/Cargo/PEP 440 version constraint expression into a VersionSet.

    Supports:
    - Exact / comparators: =1.2.3, ==1.2.3, !=1.4.3, >=1.0.0, <2.0.0, >1.0, <=2.0
    - Caret & Tilde: ^1.2.3, ^0.2.3, ~1.2.3, ~=1.4.2 (PEP 440)
    - Wildcards & partials: *, 1.x, 1.2.*, 1.2
    - Hyphen ranges: 1.2.0 - 2.3.4
    - Conjunction (AND): space or comma separated (>=1.0.0, <2.0.0)
    - Disjunction (OR): || separated (^1.0.0 || ^2.0.0)
    """
    if expr is None:
        return VersionSet.any()
    text = expr.strip()
    if not text or text in ("*", "any"):
        return VersionSet.any()
    if text in ("∅", "empty", "none"):
        return VersionSet.empty()

    parts = [p.strip() for p in text.split("||")]
    result = VersionSet.empty()
    for part in parts:
        if not part:
            raise ValueError(f"Empty branch in version constraint: '{expr}'")
        result = result.union(_parse_conjunction(part))
    return result


def filter_versions(
    versions: Sequence[Version],
    constraint: VersionSet,
    include_prereleases: bool = False,
) -> List[Version]:
    """Return versions matching `constraint`.

    Follows standard SemVer/Cargo/uv pre-release opt-in semantics:
    pre-releases are only selected if `include_prereleases=True` OR if the constraint
    explicitly mentions a pre-release bound on the matching major.minor.patch tuple.
    """
    explicit_pre_triples = set()
    if not include_prereleases:
        for r in constraint.ranges:
            if r.min_ver is not None and r.min_ver.is_prerelease:
                explicit_pre_triples.add((r.min_ver.major, r.min_ver.minor, r.min_ver.patch))
            if r.max_ver is not None and r.max_ver.is_prerelease:
                explicit_pre_triples.add((r.max_ver.major, r.max_ver.minor, r.max_ver.patch))

    out: List[Version] = []
    for v in versions:
        if not constraint.contains(v):
            continue
        if v.is_prerelease and not include_prereleases:
            if (v.major, v.minor, v.patch) not in explicit_pre_triples:
                continue
        out.append(v)
    return out

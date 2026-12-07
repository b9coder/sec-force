"""Version comparison and NVD affected-range checks.

Versions are compared token by token (numbers numerically, letters alphabetically), which handles the schemes of the
products in the inventory: `5.3.17`, `1.0.1f` (OpenSSL letter releases), `8.5p1` (OpenSSH portable), `6.9.3-9`
(ImageMagick patch levels). A shorter version that is a prefix of a longer one sorts first (`1.0.1` < `1.0.1f`).
"""
from __future__ import annotations

import re
from typing import Any

_TOKEN = re.compile(r"\d+|[a-z]+")


def _key(v: str) -> list[tuple[int, int, str]]:
    return [(1, int(t), "") if t.isdigit() else (0, 0, t) for t in _TOKEN.findall(str(v).lower())]


def compare(a: str, b: str) -> int:
    ka, kb = _key(a), _key(b)
    for x, y in zip(ka, kb):
        if x != y:
            return -1 if x < y else 1
    return (len(ka) > len(kb)) - (len(ka) < len(kb))


def cpe_parts(criteria: str) -> dict[str, str]:
    """`cpe:2.3:a:vendor:product:version:update:...` -> vendor, product and the version with its update (`8.5` + `p1`)."""
    p = criteria.split(":")
    if len(p) < 7:
        return {"vendor": "", "product": "", "version": "*"}
    version, update = p[5], p[6]
    if version not in ("*", "-") and update not in ("*", "-", ""):
        version = f"{version}{update}" if update[:1].isalpha() and not update.startswith(("beta", "rc", "alpha", "m")) else f"{version}-{update}"
    return {"vendor": p[3], "product": p[4], "version": version}


def in_range(version: str, match: dict[str, Any]) -> bool:
    """Is `version` affected by one NVD cpeMatch (exact version, or a start/end range on a `*` version)?"""
    exact = cpe_parts(match.get("criteria", ""))["version"] if match.get("criteria") else match.get("exact_version")
    has_range = any(match.get(k) for k in ("versionStartIncluding", "versionStartExcluding", "versionEndIncluding", "versionEndExcluding"))
    if exact not in (None, "*", "-", "") and not has_range:
        return compare(version, exact) == 0
    if not has_range:
        return exact == "*"  # every version of the product
    if match.get("versionStartIncluding") and compare(version, match["versionStartIncluding"]) < 0:
        return False
    if match.get("versionStartExcluding") and compare(version, match["versionStartExcluding"]) <= 0:
        return False
    if match.get("versionEndIncluding") and compare(version, match["versionEndIncluding"]) > 0:
        return False
    if match.get("versionEndExcluding") and compare(version, match["versionEndExcluding"]) >= 0:
        return False
    return True


def describe(match: dict[str, Any]) -> str:
    """A cpeMatch as readable text: `>= 2.0.1, < 2.3.1` or `= 1.0.1f`."""
    parts = []
    for k, op in (("versionStartIncluding", ">="), ("versionStartExcluding", ">"), ("versionEndIncluding", "<="), ("versionEndExcluding", "<")):
        if match.get(k):
            parts.append(f"{op} {match[k]}")
    if parts:
        return ", ".join(parts)
    v = match.get("exact_version") or cpe_parts(match.get("criteria", ""))["version"]
    return "all versions" if v in ("*", None, "") else f"= {v}"

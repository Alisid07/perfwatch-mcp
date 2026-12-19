"""Grouping errors in test logs and matching them to known issues."""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

LEVEL_RE = re.compile(r"\b(FATAL|ERROR|WARN(?:ING)?)\b")

# Parts of a message that change between occurrences of the same problem.
# Replacing them turns many lines into one "signature".
_NORMALISERS = [
    (re.compile(r"0x[0-9a-fA-F]+"), "<hex>"),
    (re.compile(r"(?:[A-Za-z]:)?[\\/][\w.\-\\/]+"), "<path>"),
    (re.compile(r"\b\d+(?:\.\d+)?\b"), "<n>"),
    (re.compile(r"\s+"), " "),
]
_TIMESTAMP_RE = re.compile(r"^\s*\[?\d{4}-\d{2}-\d{2}[T ][\d:.,]+\]?\s*")


def signature(message: str) -> str:
    """Normalise a log message so repeats of the same problem look identical."""
    text = _TIMESTAMP_RE.sub("", message)
    for pattern, repl in _NORMALISERS:
        text = pattern.sub(repl, text)
    return text.strip()


def load_known_issues(path: Path) -> list[dict]:
    """Known issues file: a JSON list of {id, title, pattern, status}."""
    issues = json.loads(path.read_text(encoding="utf-8"))
    for issue in issues:
        issue["_re"] = re.compile(issue["pattern"], re.IGNORECASE)
    return issues


def analyze_log(text: str, known_issues: list[dict] | None = None, top: int = 10) -> dict:
    """Group ERROR/FATAL/WARN lines by signature and link each group to a known issue."""
    counts: Counter[tuple[str, str]] = Counter()
    first_line: dict[tuple[str, str], int] = {}
    example: dict[tuple[str, str], str] = {}
    for line_no, line in enumerate(text.splitlines(), start=1):
        m = LEVEL_RE.search(line)
        if not m:
            continue
        level = "WARN" if m.group(1).startswith("WARN") else m.group(1)
        key = (level, signature(line[m.end() :]))
        counts[key] += 1
        first_line.setdefault(key, line_no)
        example.setdefault(key, line.strip())

    severity_rank = {"FATAL": 0, "ERROR": 1, "WARN": 2}
    groups = []
    for (level, sig), n in sorted(counts.items(), key=lambda kv: (severity_rank[kv[0][0]], -kv[1])):
        match = None
        for issue in known_issues or []:
            if issue["_re"].search(example[(level, sig)]):
                match = {"id": issue["id"], "title": issue["title"], "status": issue.get("status", "open")}
                break
        groups.append(
            {
                "level": level,
                "signature": sig,
                "count": n,
                "first_line": first_line[(level, sig)],
                "example": example[(level, sig)],
                "known_issue": match,
            }
        )
    unknown = [g for g in groups if g["known_issue"] is None and g["level"] in ("FATAL", "ERROR")]
    return {
        "totals": {lvl: sum(g["count"] for g in groups if g["level"] == lvl) for lvl in ("FATAL", "ERROR", "WARN")},
        "groups": groups[:top],
        "new_errors": [g["signature"] for g in unknown],
    }

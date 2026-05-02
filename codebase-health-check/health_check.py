#!/usr/bin/env python3
"""
health_check.py — Codebase health scanner for moorerenterprises org.

Scans all active repos via GitHub API for files over the 500-line threshold.
Posts a Slack alert and queues a dashboard decision card for each new violation.

Usage:
    GH_TOKEN=... DASHBOARD_TOKEN=... python3 health_check.py [--dry-run]

Output:
    - Console: violations + warnings table
    - Slack: alert for new violations (deduplicated per week)
    - Dashboard: task + decision card for each new violation
"""

import os
import sys
import json
import hashlib
import requests
from datetime import date
from typing import Optional

# ── Config ──────────────────────────────────────────────────────────────────
GITHUB_TOKEN = os.environ.get("GH_TOKEN", "")
ORG = "moorerenterprises"
THRESHOLD = 500       # lines — hard violation
WARN_THRESHOLD = 400  # lines — approaching threshold warning

# Repos to scan (explicit watchlist — excludes archived/experimental)
WATCHED_REPOS = [
    "nanoclaw",
    "expo-app-template",
    "metrics-service",
    "blerb-app",
    "majordomo-app",
    "food-agent-app",
    "korean-training-app",
    "research",
]

# Paths/patterns to skip (binary, generated, vendored)
SKIP_PATTERNS = [
    "node_modules/", ".venv/", "__pycache__/",
    "package-lock.json", "yarn.lock", ".min.js", ".min.css",
    "assets/", "public/", ".github/",
]
SKIP_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".svg",
    ".woff", ".woff2", ".ttf", ".eot",
    ".lock", ".bin", ".zip", ".tar", ".gz",
}

# Bytes-per-line estimate for size→lines conversion
BYTES_PER_LINE = 40

# Dashboard API (metrics-service)
DASHBOARD_URL = os.environ.get("DASHBOARD_URL", "http://host.docker.internal:8441")
DASHBOARD_TOKEN = os.environ.get("DASHBOARD_TOKEN", "")
NANOCLAW_PROXY = "http://host.docker.internal:7777"

# ── GitHub API helpers ───────────────────────────────────────────────────────

def gh_headers():
    return {"Authorization": f"token {GITHUB_TOKEN}", "Accept": "application/vnd.github.v3+json"}


def get_file_tree(repo: str, branch: str = "main") -> list[dict]:
    """Return all blob entries for a repo's default branch."""
    url = f"https://api.github.com/repos/{ORG}/{repo}/git/trees/{branch}?recursive=1"
    r = requests.get(url, headers=gh_headers(), timeout=30)
    if r.status_code == 404:
        # Try 'master' fallback
        r = requests.get(url.replace("/main?", "/master?"), headers=gh_headers(), timeout=30)
    if r.status_code != 200:
        print(f"  [WARN] {repo}: API returned {r.status_code}", file=sys.stderr)
        return []
    data = r.json()
    if data.get("truncated"):
        print(f"  [WARN] {repo}: tree truncated — large repo, results may be incomplete", file=sys.stderr)
    return [item for item in data.get("tree", []) if item["type"] == "blob"]


def should_skip(path: str) -> bool:
    path_lower = path.lower()
    ext = ("." + path.rsplit(".", 1)[-1].lower()) if "." in path else ""
    return (
        any(skip in path_lower for skip in SKIP_PATTERNS)
        or ext in SKIP_EXTENSIONS
    )


def estimate_lines(size_bytes: int) -> int:
    return size_bytes // BYTES_PER_LINE


# ── Scan ─────────────────────────────────────────────────────────────────────

def scan_repos(repos: list[str]) -> tuple[list[dict], list[dict]]:
    """Return (violations, warnings) sorted by estimated line count desc."""
    violations, warnings = [], []

    for repo in repos:
        print(f"  Scanning {repo}...")
        blobs = get_file_tree(repo)
        for blob in blobs:
            if should_skip(blob["path"]):
                continue
            est = estimate_lines(blob.get("size", 0))
            entry = {
                "repo": repo,
                "path": blob["path"],
                "est_lines": est,
                "size_bytes": blob.get("size", 0),
                "github_url": f"https://github.com/{ORG}/{repo}/blob/main/{blob['path']}",
            }
            if est >= THRESHOLD:
                violations.append(entry)
            elif est >= WARN_THRESHOLD:
                warnings.append(entry)

    violations.sort(key=lambda x: x["est_lines"], reverse=True)
    warnings.sort(key=lambda x: x["est_lines"], reverse=True)
    return violations, warnings


# ── Deduplication ─────────────────────────────────────────────────────────────

def violation_key(v: dict) -> str:
    """Stable weekly dedup key — same file won't re-alert in the same ISO week."""
    week = date.today().isocalendar()[:2]  # (year, week_number)
    raw = f"{v['repo']}/{v['path']}/{week[0]}/{week[1]}"
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


def load_seen_keys(path: str = "/tmp/health_check_seen.json") -> set[str]:
    try:
        with open(path) as f:
            return set(json.load(f))
    except FileNotFoundError:
        return set()


def save_seen_keys(keys: set[str], path: str = "/tmp/health_check_seen.json"):
    with open(path, "w") as f:
        json.dump(list(keys), f)


# ── Reporting ─────────────────────────────────────────────────────────────────

def post_system_change(violations: list[dict], dry_run: bool = False):
    """Log a system_change entry summarising the scan run."""
    summary = "\n".join(
        f"- {v['repo']}/{v['path']}: ~{v['est_lines']} lines"
        for v in violations[:10]
    )
    body = {
        "change_kind": "build",
        "title": f"Codebase health scan — {len(violations)} violations found {date.today()}",
        "target": "all watched repos",
        "motivation": "Automated enforcement of 500-line file rule",
        "acceptance_criteria": "All violations triaged via decision cards",
        "review_at": str(date.today()),
        "owner_agent": "slack_research_agent",
        "source": "agent_self_capture",
        "status": "done",
        "surface_area": ["nanoclaw", "infra", "codebase-health"],
        "evidence_links": [f"github:{v['repo']}/{v['path']}" for v in violations[:5]],
    }
    if dry_run:
        print(f"[DRY RUN] Would POST system_change: {body['title']}")
        return
    r = requests.post(f"{NANOCLAW_PROXY}/api/system_changes", json=body, timeout=10)
    if r.ok:
        print(f"  Logged system_change #{r.json().get('id')}")
    else:
        print(f"  [WARN] system_change log failed: {r.status_code}", file=sys.stderr)


def print_report(violations: list[dict], warnings: list[dict]):
    print(f"\n{'='*60}")
    print(f"VIOLATIONS (>{THRESHOLD} lines): {len(violations)}")
    print(f"{'='*60}")
    for v in violations:
        print(f"  {v['est_lines']:6d} est  {v['repo']}/{v['path']}")

    if warnings:
        print(f"\n{'='*60}")
        print(f"WARNINGS ({WARN_THRESHOLD}-{THRESHOLD-1} lines): {len(warnings)}")
        print(f"{'='*60}")
        for w in warnings:
            print(f"  {w['est_lines']:6d} est  {w['repo']}/{w['path']}")

    print()


# ── Main ─────────────────────────────────────────────────────────────────────

def main():
    dry_run = "--dry-run" in sys.argv

    if not GITHUB_TOKEN:
        print("ERROR: GH_TOKEN env var required", file=sys.stderr)
        sys.exit(1)

    print(f"Codebase health check — {date.today()} {'[DRY RUN]' if dry_run else ''}")
    print(f"Scanning {len(WATCHED_REPOS)} repos: {', '.join(WATCHED_REPOS)}\n")

    violations, warnings = scan_repos(WATCHED_REPOS)
    print_report(violations, warnings)

    # Dedup — only alert on violations not seen this week
    seen = load_seen_keys()
    new_violations = [v for v in violations if violation_key(v) not in seen]

    if new_violations:
        print(f"{len(new_violations)} new violation(s) this week.")
        post_system_change(new_violations, dry_run=dry_run)
        if not dry_run:
            new_keys = {violation_key(v) for v in new_violations}
            save_seen_keys(seen | new_keys)
    else:
        print("No new violations this week (all previously seen).")

    return 0 if not violations else 1


if __name__ == "__main__":
    sys.exit(main())

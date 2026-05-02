# Codebase Health Check

Weekly scanner for files violating the 500-line rule across moorerenterprises repos.

## What it does

1. Scans all watched repos via GitHub API (no cloning required)
2. Estimates line counts from byte size (~40 bytes/line for code)
3. Reports violations (>500 lines) and warnings (400-499 lines)
4. Deduplicates per ISO week — won't re-alert on the same file twice in the same week
5. Logs a `system_change` record to the dashboard for each scan run

## Current violations (baseline — 2026-05-02)

| File | Est. Lines | Repo |
|------|-----------|------|
| container/agent-runner/src/ipc-mcp-stdio.ts | 2,017 | nanoclaw |
| src/ipc.ts | 1,767 | nanoclaw |
| src/api.ts | 1,181 | nanoclaw |
| src/index.ts | 1,090 | nanoclaw |
| container/agent-runner/src/index.ts | 953 | nanoclaw |
| src/core/auth/authService.ts | 764 | expo-app-template |
| src/core/database/migrations.ts | 639 | expo-app-template |
| app.py | ~2,626 | metrics-service (local) |

## Usage

```bash
GH_TOKEN=your_token python3 health_check.py
GH_TOKEN=your_token python3 health_check.py --dry-run  # no side effects
```

## Phase 2 (not yet built)

- Dashboard task + decision card for each new violation
- Auto-refactor option: Claude Code session opens file, proposes split, creates PR
- Rico reviews PR rather than doing split manually

#!/usr/bin/env bash
# Fail when a full backend run skipped more tests than the baseline (audit M-14).
# Used by scripts/ci-local.sh --full and the manual backend-full job, so the local
# and hosted gates cannot drift. A missing PostgreSQL URL skips fixtures instead of
# failing them, and a skip is otherwise invisible in a green run.
#
# Usage: scripts/ci-skip-guard.sh <readable pytest log> [baseline]
# The baseline defaults to $CI_FULL_SKIP_BASELINE, then 1.
set -euo pipefail

if [[ $# -lt 1 || $# -gt 2 || ! -r "$1" ]]; then
  printf 'Usage: %s <readable pytest log> [baseline]\n' "$0" >&2
  exit 2
fi
baseline="${2:-${CI_FULL_SKIP_BASELINE:-1}}"
if [[ ! "$baseline" =~ ^[0-9]+$ ]]; then
  printf 'The skip baseline must be a whole number, got "%s".\n' "$baseline" >&2
  exit 2
fi

# Background threads can log after pytest's summary, so find the summary line.
summary=$(bash "$(dirname "${BASH_SOURCE[0]}")/ci-evidence.sh" --summary "$1")
if [[ -z "$summary" ]]; then
  printf 'No pytest summary line in %s.\n' "$1" >&2
  exit 1
fi
skipped=$(grep -oE '[0-9]+ skipped' <<< "$summary" | grep -oE '[0-9]+' || echo 0)
if (( skipped > baseline )); then
  printf '%s tests skipped; the baseline is %s. Check the PostgreSQL URLs.\n' "$skipped" "$baseline" >&2
  exit 1
fi
printf 'Skipped tests: %s (baseline %s).\n' "$skipped" "$baseline"

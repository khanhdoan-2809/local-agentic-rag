#!/usr/bin/env bash
# Prints "true" if a change between two commits can affect the Docker images,
# "false" if it cannot (only docs, tests, monitoring, ...).
#
#   bash .github/scripts/docker-changed.sh <base-sha> <head-sha>
#
# When unsure, it prints "true": a build that wasn't needed costs a minute,
# a skipped build that was needed hides a broken image. Unsure means no base
# commit: a manual run, a new branch or tag (base is all zeros), or a force
# push (base is no longer in the history).
set -euo pipefail

base="${1:-}"
head="${2:-HEAD}"

# Files that go into an image or decide how it is built. README.md is copied
# into the api image too, but editing it cannot break the build, so it is
# left out: README edits are the most common change.
pattern='^(Dockerfile|\.dockerignore|pyproject\.toml|uv\.lock|src/|ui/|\.github/workflows/ci\.yml|\.github/scripts/docker-changed\.sh)'

if [[ -z "$base" || "$base" =~ ^0+$ ]] || ! git cat-file -e "${base}^{commit}" 2>/dev/null; then
  echo "No base commit to compare with: build the images." >&2
  echo true
  exit 0
fi

changed=$(git diff --name-only "$base" "$head")
echo "Changed files:" >&2
echo "$changed" >&2

if grep -qE "$pattern" <<< "$changed"; then
  echo true
else
  echo false
fi

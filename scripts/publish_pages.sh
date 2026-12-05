#!/usr/bin/env bash
# Publish a static, read-only build of the dashboard to GitHub Pages (gh-pages branch).
# The UI falls back to fixtures/sample_snapshot.json when /api is absent, so we ship the latest real snapshot there.
# Agent console, approvals and paper intake need the Python server (see README "Phone access").
set -euo pipefail
cd "$(dirname "$0")/.."
[ -f out/snapshot.json ] || uv run python -m engine.pipeline
dist=$(mktemp -d)
cp -r web/. "$dist/"
cp out/snapshot.json "$dist/fixtures/sample_snapshot.json"
# counter page: ship the live demo state when a local server is running, else keep the committed fixture
curl -sf -m 5 http://localhost:8000/api/counter/state -o "$dist/fixtures/counter_state.json.new" \
  && mv "$dist/fixtures/counter_state.json.new" "$dist/fixtures/counter_state.json" || rm -f "$dist/fixtures/counter_state.json.new"
touch "$dist/.nojekyll"
git -C "$dist" init -q -b gh-pages
git -C "$dist" add -A
git -C "$dist" commit -qm "Static dashboard build"
git -C "$dist" push -qf "$(git remote get-url origin)" gh-pages
repo=$(gh repo view --json nameWithOwner -q .nameWithOwner)
gh api -X POST "repos/$repo/pages" -f "source[branch]=gh-pages" -f "source[path]=/" >/dev/null 2>&1 || true
echo "Pages: https://${repo%%/*}.github.io/${repo#*/}/  (first deploy takes ~1 min)"
rm -rf "$dist"

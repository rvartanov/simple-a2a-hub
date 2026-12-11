#!/bin/sh
# Nightly read-only Git copy of the handbook (ADR 0002). Placeholders stay;
# values never leave the hub. Commits only when something changed, then
# pushes if the repository has a remote. Idempotent; safe to run again.
#   HUB_DB    the hub database (read)
#   HB_GIT    a Git working tree that holds only this copy
set -eu
: "${HUB_DB:?}" "${HB_GIT:?}"
HUB=${HUB_BIN:-hub}
WORK=$(mktemp -d "${TMPDIR:-/tmp}/hb-git.XXXXXX")
trap 'rm -rf "$WORK"' EXIT
"$HUB" --db "$HUB_DB" handbook-export --no-values "$WORK/out" >/dev/null
# Replace the tree's files with the fresh copy, keeping .git.
find "$HB_GIT" -mindepth 1 -maxdepth 1 ! -name .git -exec rm -rf {} +
cp -R "$WORK/out/." "$HB_GIT/"
cd "$HB_GIT"
git add -A
if git diff --cached --quiet; then
    exit 0
fi
git -c user.name="hub export" -c user.email=hub-export@users.noreply.github.com \
    commit -q -m "Handbook as of $(date -u +%Y-%m-%dT%H:%MZ)"
if git remote | grep -q .; then
    git push -q
fi

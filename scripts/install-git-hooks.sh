#!/usr/bin/env bash
# Install the version-bump pre-commit hook by chaining onto whatever hook is
# already active, and the attribution check (.githooks/commit-msg and
# .githooks/pre-push). Safe to run more than once.
#
# Respects core.hooksPath, so an existing hook keeps running and ours is
# appended inside marker lines. Re-running replaces only the block between the
# markers. When core.hooksPath is a folder the repository tracks (beads keeps
# its hooks in .beads/hooks), nothing in it is edited: the hooks move to a
# folder of this clone's own inside the git directory, each one a wrapper that
# runs the tracked hook of its name, and pre-commit then bumps the version.
# Re-run it after the tracked folder gains a hook. On Windows, run it from Git
# Bash.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

HOOKS_PATH="$(git config --get core.hooksPath || true)"
if [ -z "$HOOKS_PATH" ]; then
  HOOKS_PATH="$(git rev-parse --git-common-dir)/hooks"
fi
case "$HOOKS_PATH" in
  /*|?:*) ;;
  *) HOOKS_PATH="$ROOT/$HOOKS_PATH" ;;
esac
mkdir -p "$HOOKS_PATH"

# The tracked folder this clone's hooks wrap: found now, or remembered from an earlier run
# (core.hooksPath then names this clone's own folder).
TRACKED="$(git config --get solidseas.trackedhooks || true)"
if [ -z "$TRACKED" ] && [ -n "$(git ls-files -- "$HOOKS_PATH" 2>/dev/null)" ]; then
  TRACKED="${HOOKS_PATH#"$ROOT"/}"
fi
if [ -n "$TRACKED" ]; then
  HOOKS_PATH="$(cd "$(git rev-parse --git-common-dir)" && pwd)/solidseas-hooks"
  mkdir -p "$HOOKS_PATH"
  for tracked_hook in "$ROOT/$TRACKED"/*; do
    [ -f "$tracked_hook" ] || continue
    name="$(basename "$tracked_hook")"
    case "$name" in
      pre-commit|commit-msg|pre-push) continue ;;  # written below, with this repository's checks
    esac
    printf '%s\n' '#!/usr/bin/env sh' \
      "# Written by scripts/install-git-hooks.sh: runs the tracked hook $TRACKED/$name." \
      "exec \"\$(git rev-parse --show-toplevel)/$TRACKED/$name\" \"\$@\"" >"$HOOKS_PATH/$name"
    chmod +x "$HOOKS_PATH/$name"
  done
  printf '%s\n' '#!/usr/bin/env sh' \
    "# Written by scripts/install-git-hooks.sh: runs the tracked hook $TRACKED/pre-commit," \
    "# then the block the installer keeps below." \
    "tracked=\"\$(git rev-parse --show-toplevel)/$TRACKED/pre-commit\"" \
    "if [ -x \"\$tracked\" ]; then \"\$tracked\" \"\$@\" || exit \$?; fi" >"$HOOKS_PATH/pre-commit"
  git config solidseas.trackedhooks "$TRACKED"
  git config core.hooksPath "$HOOKS_PATH"
  echo "core.hooksPath now $HOOKS_PATH (wrapping the tracked $TRACKED)"
fi

HOOK="$HOOKS_PATH/pre-commit"
BEGIN="# --- BEGIN SOLIDSEAS VERSION BUMP ---"
END="# --- END SOLIDSEAS VERSION BUMP ---"

BLOCK="$(cat <<EOF
$BEGIN
# Added by scripts/install-git-hooks.sh. Runs the repository's version bump
# after any hook logic above it. Re-run the installer to refresh this block.
if [ -f "\$(git rev-parse --show-toplevel)/scripts/git-hooks/pre-commit-version" ]; then
  bash "\$(git rev-parse --show-toplevel)/scripts/git-hooks/pre-commit-version" || exit \$?
fi
$END
EOF
)"

if [ ! -f "$HOOK" ]; then
  printf '#!/usr/bin/env bash\n\n%s\n' "$BLOCK" >"$HOOK"
  chmod +x "$HOOK"
  echo "installed $HOOK"
else
  TMP="$(mktemp)"
  awk -v begin="$BEGIN" -v end="$END" '
    $0 == begin { skip = 1; next }
    $0 == end { skip = 0; next }
    !skip { print }
  ' "$HOOK" >"$TMP"
  printf '\n%s\n' "$BLOCK" >>"$TMP"
  mv "$TMP" "$HOOK"
  chmod +x "$HOOK"
  echo "updated $HOOK"
fi

# The attribution check: commit-msg and pre-push run the tracked hooks in .githooks, which call
# scripts/attribution-check.sh, and then the tracked hook of the same name when there is one.
# A hook this installer wrote (or none) is written again; one that already runs the check is
# kept; any other is left alone, with the line to add printed.
ABEGIN="# --- BEGIN SOLIDSEAS ATTRIBUTION CHECK ---"
AEND="# --- END SOLIDSEAS ATTRIBUTION CHECK ---"
for name in commit-msg pre-push; do
  hook="$HOOKS_PATH/$name"
  if [ -f "$hook" ] && grep -qF "$ABEGIN" "$hook"; then
    echo "kept $hook (it already runs the attribution check)"
    continue
  fi
  if [ -f "$hook" ] && ! { [ "$(wc -l <"$hook")" -le 3 ] \
      && grep -q '^# Written by scripts/install-git-hooks.sh: runs the tracked hook' "$hook"; }; then
    echo "left $hook alone: it is not one this installer wrote. Add to it:" >&2
    if [ "$name" = pre-push ]; then
      echo "  sh \"\$(git rev-parse --show-toplevel)/.githooks/pre-push\" \"\$@\"   (it reads the hook's stdin)" >&2
    else
      echo "  sh \"\$(git rev-parse --show-toplevel)/.githooks/commit-msg\" \"\$1\" || exit 1" >&2
    fi
    continue
  fi
  {
    echo '#!/usr/bin/env sh'
    echo "# Written by scripts/install-git-hooks.sh: runs the attribution check, then any tracked $name."
    echo 'top="$(git rev-parse --show-toplevel)"'
    if [ "$name" = pre-push ]; then
      echo 'lines=$(cat)'
      echo "$ABEGIN"
      echo 'if [ -f "$top/.githooks/pre-push" ]; then'
      echo '  printf '"'"'%s\n'"'"' "$lines" | sh "$top/.githooks/pre-push" "$@" || exit $?'
      echo 'fi'
      echo "$AEND"
      if [ -n "$TRACKED" ]; then
        echo "tracked=\"\$top/$TRACKED/pre-push\""
        echo 'if [ -x "$tracked" ]; then printf '"'"'%s\n'"'"' "$lines" | "$tracked" "$@" || exit $?; fi'
      fi
    else
      echo "$ABEGIN"
      echo 'if [ -f "$top/.githooks/commit-msg" ]; then sh "$top/.githooks/commit-msg" "$1" || exit 1; fi'
      echo "$AEND"
      if [ -n "$TRACKED" ]; then
        echo "tracked=\"\$top/$TRACKED/commit-msg\""
        echo 'if [ -x "$tracked" ]; then "$tracked" "$@" || exit $?; fi'
      fi
    fi
  } >"$hook"
  chmod +x "$hook"
  echo "installed $hook"
done

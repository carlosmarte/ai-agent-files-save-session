#!/usr/bin/env bash
# Install / refresh symlinks at ~/.claude/skills/<name> -> this repo's skills/.
# Idempotent. Safe to re-run.

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &>/dev/null && pwd)"
SKILLS_DIR="$SCRIPT_DIR/skills"
TARGET_DIR="$HOME/.claude/skills"

mkdir -p "$TARGET_DIR"

skills=(
    "agent-save-session"
    "agent-session-mermaid"
    "agent-session-diffmem"
)

for skill in "${skills[@]}"; do
    src="$SKILLS_DIR/$skill"
    dst="$TARGET_DIR/$skill"
    if [ ! -d "$src" ]; then
        echo "skip: missing source $src" >&2
        continue
    fi
    if [ -e "$dst" ] || [ -L "$dst" ]; then
        if [ -L "$dst" ] && [ "$(readlink "$dst")" = "$src" ]; then
            echo "ok:   $dst -> $src (already linked)"
            continue
        fi
        echo "warn: $dst already exists and is not the expected symlink; leaving in place" >&2
        continue
    fi
    ln -s "$src" "$dst"
    echo "link: $dst -> $src"
done

# ensure scripts are executable
find "$SKILLS_DIR" -type f -name "*.py" -exec chmod +x {} +

echo
echo "Done. Skills linked under $TARGET_DIR:"
ls -l "$TARGET_DIR" | grep agent-

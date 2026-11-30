#!/bin/bash
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

link() {
    local src="$1" dest="$2" what="$3"
    if [[ -e "$dest" && ! -L "$dest" ]]; then
        echo "skipped $what: $dest is a real file or folder, not a link. Move it away and rerun." >&2
        return
    fi
    ln -sfn "$src" "$dest"
    echo "linked $what"
}

mkdir -p "$HOME/.claude/skills" "$HOME/.claude/agents"
for skill in "$DIR"/skills/*/; do
    name="$(basename "$skill")"
    link "${skill%/}" "$HOME/.claude/skills/$name" "$name"
    for agent in "$skill"agents/*.md; do
        [[ -f "$agent" ]] || continue
        link "$agent" "$HOME/.claude/agents/$(basename "$agent")" "agent $(basename "$agent" .md)"
    done
done

#!/usr/bin/env bash
set -euo pipefail
script_dir="$(cd "$(dirname "$0")" && pwd)"
if [[ $# -ne 2 ]]; then
    printf 'Usage: %s UPSTREAM_CHECKOUT STAGING_DIRECTORY\n' "$0" >&2
    exit 1
fi
git_dir="$(cd "$1" && pwd)/.git"
mkdir -p "$2"
stage="$(cd "$2" && pwd)"
while read -r marker version revision; do
    paths=(RT-MOMS/app RT-MOMS/tests)
    if [[ $version == v3 ]]; then
        paths+=(RT-MOMS/board)
    fi
    mkdir -p "$stage/$version"
    git --git-dir="$git_dir" --work-tree="$stage/$version" restore --source="$revision" --worktree -- "${paths[@]}"
done < "$script_dir/revisions.txt"
cp "$script_dir/revisions.txt" "$stage/"

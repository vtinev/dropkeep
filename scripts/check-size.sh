#!/usr/bin/env sh
# Source files stay under LIMIT lines so an agent can read a whole file
# without filling its context. Files already over it are listed in
# scripts/oversized.txt with their size: they may shrink, never grow.
set -eu
cd "$(dirname "$0")/.."
LIMIT=600
list=scripts/oversized.txt
files=$(mktemp)
trap 'rm -f "$files"' EXIT
git ls-files -co --exclude-standard '*.py' '*.ts' '*.tsx' |
  grep -v -e '/fixtures/' -e '/migrations/versions/' > "$files"
fail=0
while IFS= read -r file; do
  [ -f "$file" ] || continue
  lines=$(wc -l < "$file" | tr -d ' ')
  allowed=$(awk -v f="$file" '$2 == f { print $1 }' "$list")
  if [ -z "$allowed" ]; then
    if [ "$lines" -gt "$LIMIT" ]; then
      echo "size: $file has $lines lines (limit $LIMIT). Split it by responsibility."
      fail=1
    fi
  elif [ "$lines" -gt "$allowed" ]; then
    echo "size: $file grew to $lines lines (listed at $allowed). Move code out instead."
    fail=1
  elif [ "$lines" -le "$LIMIT" ]; then
    echo "size: $file is down to $lines lines. Delete its line from $list."
    fail=1
  elif [ "$lines" -lt "$allowed" ]; then
    echo "size: $file shrank to $lines lines. Lower its number in $list to $lines."
    fail=1
  fi
done < "$files"
[ "$fail" = 0 ] || exit 1
echo "size: ok"

#!/bin/sh
# Count a macro's length the way the in-game macro editor counts it.
#
# The editor (Blizzard_MacroUI.xml on the forever branch of the Gethe/wow-ui-source datamine)
# is an EditBox with letters="255" and countInvisibleLetters="true", and its counter shows
# GetNumLetters(). So the limit is 255 letters (characters), and each newline between lines
# counts as one. Here a letter is one UTF-8 code point. A byte cap for non-ASCII text is
# unverified, so a macro over 255 bytes but within 255 letters gets CHECK, not OK.
#
# Usage: macro_len.sh FILE...   (one macro per file; CR is ignored, and so is one final newline)
# Prints "<file>: <letters>/255 letters, <bytes> bytes: OK|CHECK|OVER" per file.
# Exit: 0 all OK; 1 any OVER or CHECK; 2 a file is missing or unreadable.
# Plain POSIX sh: Git Bash, Linux, macOS.

LC_ALL=C
export LC_ALL
LIMIT=255
status=0

[ "$#" -ge 1 ] || { echo "usage: macro_len.sh FILE..." >&2; exit 2; }

for f in "$@"; do
  if [ ! -f "$f" ] || [ ! -r "$f" ]; then
    echo "$f: error: no readable file" >&2
    status=2
    continue
  fi
  # One final newline is the file's, not the macro's; any blank lines before it count.
  final=0
  if [ -s "$f" ] && [ "$(tail -c 1 "$f" | tr -d '\r' | wc -l | tr -d ' ')" -eq 1 ]; then final=1; fi
  bytes=$(( $(tr -d '\r' < "$f" | wc -c) - final ))
  # UTF-8 continuation bytes are 0x80-0xBF; every other byte starts a code point.
  letters=$(( $(tr -d '\r\200-\277' < "$f" | wc -c) - final ))
  if [ "$letters" -gt "$LIMIT" ]; then
    verdict=OVER
  elif [ "$bytes" -gt "$LIMIT" ]; then
    verdict=CHECK
  else
    verdict=OK
  fi
  if [ "$verdict" != OK ] && [ "$status" -eq 0 ]; then status=1; fi
  printf '%s: %s/%s letters, %s bytes: %s\n' "$f" "$letters" "$LIMIT" "$bytes" "$verdict"
done
exit "$status"

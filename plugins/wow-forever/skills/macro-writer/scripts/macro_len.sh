#!/bin/sh
# Count a macro's length the way the in-game macro editor counts it.
#
# The editor (Blizzard_MacroUI.xml, same on the Forever and retail UI source) is an
# EditBox with letters="255" and countInvisibleLetters="true", and its counter shows
# GetNumLetters(). So the limit is 255 letters (characters), not bytes, and every
# newline between lines counts as one. Here a letter is one UTF-8 code point.
#
# Usage: macro_len.sh [file ...]    (no file: read one macro from stdin)
# Prints "<letters>/255 letters, <bytes> bytes: OK|OVER" per macro.
# Exits 1 when any macro is over 255 letters. Plain POSIX sh: Git Bash, Linux, macOS.

LC_ALL=C
export LC_ALL
LIMIT=255
status=0

count() {
  # Drop CR (Windows line ends), then trailing newlines (command substitution strips them).
  text=$(tr -d '\r')
  bytes=$(printf '%s' "$text" | wc -c | tr -d ' ')
  # UTF-8 continuation bytes are 0x80-0xBF; every other byte starts a code point.
  letters=$(printf '%s' "$text" | tr -d '\200-\277' | wc -c | tr -d ' ')
  verdict=OK
  if [ "$letters" -gt "$LIMIT" ]; then verdict=OVER; status=1; fi
  printf '%s%s/%s letters, %s bytes: %s\n' "$1" "$letters" "$LIMIT" "$bytes" "$verdict"
}

if [ "$#" -eq 0 ]; then
  count ""
else
  for f in "$@"; do
    count "$f: " < "$f"
  done
fi
exit "$status"

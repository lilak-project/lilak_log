#!/usr/bin/env bash
# runboard task (kind bash): one run's raw data, pulled from the DAQ's server by rsync. RUN = the run's number.
#
#   $RAW_FROM/cobo0/run_0480.dat.18-12-26_10h01m19s[.1 .2 …]  ->  $RAW_TO/cobo0/…        (each of $RAW_DIRS)
#
# It only reads there (the key may be an rrsync -ro one: nothing but rsync is asked of that server), at
# most RAW_BWLIMIT in all: one copy at a time, whatever runboard starts. A file being copied is in
# .part/ and takes its name when it is whole. At the end the list there (names, sizes, times) is read again:
# not the same as at the start -> the run is still being written; a file missing or shorter here -> it did not all come.
# Only when neither, $RAW_TO/copied/run_0480.txt is written, the list of the files: the task's `output`.
#
# A run the DAQ wrote straight into $RAW_TO (a NAS both see) has nothing to be copied: its files here are
# looked at twice, RAW_SETTLE apart, and listed as they are.
#
# Settings: ~/.config/runboard/pull_run.conf (or PULL_RUN_CONF), as pull_run.conf.example beside this.
set -euo pipefail
export LC_ALL=C
fail() { echo "pull_run: $1" >&2; exit "${2:-1}"; }

CONF=${PULL_RUN_CONF:-$HOME/.config/runboard/pull_run.conf}
[ -f "$CONF" ] || fail "no settings: $CONF"
RAW_FROM= RAW_TO= RAW_BWLIMIT= RAW_SSH=ssh RAW_DIRS="cobo0 cobo1 cobo2 cobo3 cobo4 cobo5 mutant" RAW_SETTLE=20
# shellcheck disable=SC1090
. "$CONF"
[ -n "$RAW_FROM" ] && [ -n "$RAW_TO" ] || fail "RAW_FROM and RAW_TO are not set in $CONF"
[[ "$RAW_BWLIMIT" =~ ^[1-9][0-9]*$ ]] || fail "RAW_BWLIMIT (kB/s) is not set in $CONF"
[[ "${RUN:-}" =~ ^[0-9]+$ ]] || fail "RUN is not a number"
[ -z "${RUN_LIVE:-}" ] || fail "run $RUN is still being taken: copy it when it has ended" 3

name=run_$(printf %04d "$((10#$RUN))")
done_file=$RAW_TO/copied/$name.txt
export RSYNC_RSH="$RAW_SSH -o BatchMode=yes -o ConnectTimeout=15"
only=()
for d in $RAW_DIRS; do only+=(--include="/$d/" --include="/$d/$name.dat*"); done
only+=(--exclude='*')
# "size date time name" of the run's files under a folder, as rsync lists them (so the same way on both sides)
list() { rsync -rt --list-only "${only[@]}" "$1/" | awk '$1 ~ /^-/ { gsub(",", "", $2); print $2, $3, $4, $5 }' | sort; }
sizes() { awk '{ print $1, $4 }' | sort; }

mkdir -p "$RAW_TO/copied"
if command -v flock >/dev/null; then
  exec 9>"$RAW_TO/copied/.lock"
  flock -n 9 || { echo "another copy is going: waiting for it"; flock 9; }
fi

before=$(list "$RAW_FROM") || fail "cannot read the list at $RAW_FROM"
if [ -z "$before" ]; then
  here=$(list "$RAW_TO")
  [ -n "$here" ] || fail "no files of $name at $RAW_FROM"
  rm -f "$done_file"
  echo "not at $RAW_FROM, but here already: written here by the DAQ"
  for d in $RAW_DIRS; do [[ "$here" == *" $d/"* ]] || echo "note: nothing of this run in $d/ here"; done
  sleep "$RAW_SETTLE"
  [ "$here" = "$(list "$RAW_TO")" ] || fail "the files here still change (the run goes on?): not done" 3
  echo "$here" > "$done_file.tmp"
  mv "$done_file.tmp" "$done_file"
  echo "done: $done_file"
  exit 0
fi
rm -f "$done_file"
t0=$SECONDS
echo "$before" | awk '{ n++; s += $1 } END { printf "%d files, %.2f GB\n", n, s / 1e9 }'
for d in $RAW_DIRS; do [[ "$before" == *" $d/"* ]] || echo "note: nothing of this run in $d/ there"; done

rsync -rt --partial-dir=.part --bwlimit="$RAW_BWLIMIT" --no-inc-recursive --info=progress2 "${only[@]}" "$RAW_FROM/" "$RAW_TO/"
echo

left=$((RAW_SETTLE - (SECONDS - t0)))             # a run being written has grown by then
[ "$left" -le 0 ] || sleep "$left"
after=$(list "$RAW_FROM") || fail "cannot read the list at $RAW_FROM again"
[ "$before" = "$after" ] || fail "the files changed there while they were copied (the run goes on?): not done" 3
missing=$(comm -23 <(echo "$after" | sizes) <(list "$RAW_TO" | sizes))
[ -z "$missing" ] || fail "not whole here:
$missing" 4
echo "$after" > "$done_file.tmp"
mv "$done_file.tmp" "$done_file"
echo "done: $done_file"

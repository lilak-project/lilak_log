"""jobrun/pull_run.sh: the mark of a whole copy is written only when every file is here as it is there, and not
for a run being taken. The rsync is the system's on two local folders, behind a shim that can spoil the copy."""
import os, subprocess, tempfile
from pathlib import Path

SH = Path(__file__).resolve().parents[1] / "jobrun" / "pull_run.sh"
d = Path(tempfile.mkdtemp())
src, dst, bin_ = d / "from", d / "to", d / "bin"
bin_.mkdir()
real = "/usr/bin/rsync"
(bin_ / "rsync").write_text(f"""#!/usr/bin/env bash
echo "$*" >> {d}/calls
args=(); copy=1
for a in "$@"; do case "$a" in --list-only) copy=; args+=("$a");; --info=*|--no-inc-recursive) ;; *) args+=("$a");; esac; done
PATH=/usr/bin:/bin {real} "${{args[@]}}" || exit $?   # not this shim again, as its own other end
[ -n "$copy" ] || exit 0
printf '        1,000  50%%   10.00MB/s    0:00:01\\r        2,000 100%%   10.00MB/s    0:00:02 (xfr#1, to-chk=0/9)'
case "${{SPOIL:-}}" in
  short) printf x > {dst}/cobo3/run_0480.dat.a;;
  gone)  rm {dst}/mutant/run_0480.dat.a;;
  grow)  printf more >> {src}/cobo1/run_0480.dat.a.1;;
  split) printf new > {src}/cobo1/run_0480.dat.a.2;;
  err)   exit 23;;
esac
""")
(bin_ / "rsync").chmod(0o755)
DIRS = [f"cobo{n}" for n in range(6)] + ["mutant"]
for x in DIRS:
    (src / x).mkdir(parents=True)
    for f in ("run_0480.dat.a", "run_0480.dat.a.1", "run_0481.dat.a", ".run_0480.dat.a.scope_index"):
        (src / x / f).write_text(f"{x} {f}\n" * 50)
conf = d / "pull.conf"
conf.write_text(f"RAW_FROM={src}\nRAW_TO={dst}\nRAW_BWLIMIT=50000\nRAW_SETTLE=0\n")
mark = dst / "copied" / "run_0480.txt"


def go(run="480", conf=conf, **env):
    r = subprocess.run(["bash", str(SH)], capture_output=True, text=True, timeout=60,
                       env={**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "PULL_RUN_CONF": str(conf), "RUN": run, "RUN_LIVE": "", **env})
    return r.returncode, r.stdout + r.stderr


# spoiled in any way: no mark, and it says so
for how, code in (("short", 4), ("gone", 4), ("grow", 3), ("split", 3), ("err", 23)):
    rc, out = go(SPOIL=how)
    assert rc == code and not mark.exists(), (how, rc, out)
# being taken: nothing is even asked of the other server
(d / "calls").unlink()
rc, out = go(RUN_LIVE="1")
assert rc == 3 and not (d / "calls").exists() and not mark.exists(), out
# whole: the mark, with every file of this run and no other
rc, out = go()
assert rc == 0 and mark.exists(), out
got = sorted(p.relative_to(dst).as_posix() for x in DIRS for p in (dst / x).iterdir())
assert got == sorted([f"{x}/run_0480.dat.a" for x in DIRS] + [f"{x}/run_0480.dat.a.1" for x in DIRS] + ["cobo1/run_0480.dat.a.2"]), got
assert len(mark.read_text().splitlines()) == 15 and (dst / "cobo3/run_0480.dat.a").read_bytes() == (src / "cobo3/run_0480.dat.a").read_bytes()
assert "--bwlimit=50000" in (d / "calls").read_text()
# again, and it goes wrong: the old mark does not stand for it
rc, out = go(SPOIL="grow")
assert rc == 3 and not mark.exists(), out
# written there by the DAQ itself (a NAS): nothing to copy, listed as it is
(dst / "cobo0" / "run_0500.dat.a").write_text("nas\n")
rc, out = go("500")
assert rc == 0 and "written here by the DAQ" in out and (dst / "copied" / "run_0500.txt").read_text().split()[-1] == "cobo0/run_0500.dat.a", out
# nothing of that run, no number, no settings, no limit
assert go("999")[0] == 1 and "no files" in go("999")[1]
assert go("4;ls")[0] == 1 and go(conf=d / "none")[0] == 1
conf.write_text(f"RAW_FROM={src}\nRAW_TO={dst}\n")
assert go()[0] == 1
print("ok")

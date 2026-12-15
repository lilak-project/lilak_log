"""pipeline: ■ stops a task and its children, a time limit does too, two autos waiting on each other
run once each, braces take only {run}/{run:0Nd}, and a task left running by a restart is adopted."""
import os, tempfile, time
from pathlib import Path
os.environ.pop("PORTAL_DATA_ROOT", None)
from fastapi import HTTPException
import pipeline
from pipeline import Pipeline, fill
from rackstore.store import Document


def state(doc, rid, tid):
    return ((doc.read()["runs"][[r["id"] for r in doc.read()["runs"]].index(rid)].get("pipe") or {}).get(tid) or {})


def until(doc, rid, tid, want, n=100):
    for _ in range(n):
        st = state(doc, rid, tid)
        if st.get("state") in want:
            return st
        time.sleep(0.1)
    raise AssertionError(st)


# braces
assert fill("r_{run:04d}_{run}", "0472") == "r_0472_472"
for bad in ("{run:99999999d}", "{0}", "{run!r}", "{x}"):
    try:
        fill(bad, "1"); raise AssertionError(bad)
    except HTTPException as e:
        assert e.status_code == 400

d = Path(tempfile.mkdtemp())
(d / "w").mkdir()
(d / "w/long.sh").write_text("sleep 30 & echo $! > child_$RUN.pid; wait\n")
(d / "w/a.sh").write_text("echo a >> ring_$RUN.txt\n")
(d / "w/b.sh").write_text("echo b >> ring_$RUN.txt\n")
doc = Document(d / "data.json", keys=("runs", "tasks", "settings"))
with doc.lock:
    doc.write({"runs": [{"id": "r1", "run": "run 7"}, {"id": "r2", "run": "8"}, {"id": "r3", "run": "9"}, {"id": "r4", "run": "10"}],
               "tasks": [{"id": "L", "name": "L", "kind": "bash", "target": str(d / "w/long.sh")},
                         {"id": "T", "name": "T", "kind": "bash", "target": str(d / "w/long.sh"), "timeout": 0.02},
                         {"id": "a", "name": "a", "kind": "bash", "target": str(d / "w/a.sh"), "after": "b", "auto": True},
                         {"id": "b", "name": "b", "kind": "bash", "target": str(d / "w/b.sh"), "after": "a", "auto": True}]})
p = Pipeline(doc, d)


def alive(pid):
    try:
        os.kill(pid, 0); return True
    except ProcessLookupError:
        return False


# ■ ends the shell and what it started; RUN is the run's number
p.start("r1", "L", "t")
try:
    p.start("r1", "L", "t"); raise AssertionError("ran twice")
except HTTPException as e:
    assert e.status_code == 409
for _ in range(50):
    if (d / "w/child_7.pid").exists() and (d / "w/child_7.pid").read_text().strip():
        break
    time.sleep(0.1)
child = int((d / "w/child_7.pid").read_text())
assert p.stop("r1", "L", "me") == {"stopped": True}
st = until(doc, "r1", "L", ("failed", "ok"))
assert st["state"] == "failed" and st["stopped"] == "me", st
time.sleep(0.3)
assert not alive(child), "child left running"

# a time limit (0.02 min = 1.2 s) stops it the same way
p.start("r2", "T", "t")
st = until(doc, "r2", "T", ("failed", "ok"), 60)
assert st["state"] == "failed" and st.get("timeout"), st

# a ring of autos: a, then b by itself, then a is not started again
with doc.lock:
    cur = doc.read(); r = cur["runs"][2]; r["pipe"] = {"b": {"state": "ok"}}
    doc.write(cur, replaces=doc.read())
p.start("r3", "a", "t")
until(doc, "r3", "b", ("ok",))
time.sleep(1)
assert (d / "w/ring_9.txt").read_text() == "a\nb\n", (d / "w/ring_9.txt").read_text()

# a restart: a task still going is watched to its end, one whose shell is gone is lost
p.start("r4", "L", "t")
time.sleep(0.5)
pipeline._procs.clear()                   # as a new runboard process sees it
with doc.lock:
    cur = doc.read(); cur["runs"][0]["pipe"]["L"] = {"state": "running", "pid": 999999, "mark": "nothing"}
    doc.write(cur, replaces=doc.read())
Pipeline(doc, d).lost()
assert state(doc, "r1", "L")["lost"] and state(doc, "r4", "L")["state"] == "running"
st4 = state(doc, "r4", "L")
pipeline._kill(st4["pid"])
st = until(doc, "r4", "L", ("ok", "failed"), 100)
assert st.get("adopted"), st
# the column's ▶: the picked runs one after another, never two at once; a waiting one can be taken out
(d / "w/q.sh").write_text("echo start $RUN >> q.txt; sleep 0.4; echo end $RUN >> q.txt\n")
with doc.lock:
    cur = doc.read(); cur["tasks"].append({"id": "Q", "name": "Q", "kind": "bash", "target": str(d / "w/q.sh")})
    doc.write(cur, replaces=doc.read())
assert p.queue(["r2", "r3", "r4", "nope"], "Q", "t") == {"queued": 3}
assert p.queue(["r2"], "Q", "t") == {"queued": 0}           # waiting already
until(doc, "r2", "Q", ("running",))
assert state(doc, "r4", "Q")["state"] == "queued"
assert p.stop("r4", "Q", "me") == {"stopped": True}
assert "Q" not in (doc.read()["runs"][3].get("pipe") or {})   # it had none: none again
until(doc, "r3", "Q", ("ok",), 60)
time.sleep(0.6)
assert (d / "w/q.txt").read_text().split("\n")[:4] == ["start 8", "end 8", "start 9", "end 9"], (d / "w/q.txt").read_text()
assert "Q" not in (doc.read()["runs"][3].get("pipe") or {})
# again: a run that ran keeps what it had while it waits, and gets it back if taken out
p.queue(["r2", "r3"], "Q", "t")
until(doc, "r2", "Q", ("running",))
assert state(doc, "r3", "Q")["prev"]["state"] == "ok"
p.stop("r3", "Q", "me")
assert state(doc, "r3", "Q")["state"] == "ok"
until(doc, "r2", "Q", ("ok",), 60)
# a queue goes on past a run that cannot start at all (not a refusal: an error, as a missing user
# or a log folder that cannot be made would be), and is not left stuck
real_start = p.start
def start(rid, *a, **k):
    if rid == "r1":
        raise RuntimeError("no such user")
    return real_start(rid, *a, **k)
p.start = start
assert p.queue(["r1", "r2"], "Q", "t") == {"queued": 2}
assert "RuntimeError" in until(doc, "r1", "Q", ("failed",))["why"]
until(doc, "r2", "Q", ("ok",), 60)
p.start = real_start
for _ in range(30):                       # the drain looks once a second whether its task ended
    if not p._draining:
        break
    time.sleep(0.1)
assert not p._draining
# ■ on a state someone planted in a run (pid of another process, a mark its command line has): that process is not touched
import subprocess
other = subprocess.Popen(["sleep", "30"], start_new_session=True)
with doc.lock:
    cur = doc.read(); cur["runs"][1]["pipe"]["Q"] = {"state": "running", "pid": other.pid, "mark": "sleep"}
    doc.write(cur, replaces=doc.read())
assert p.stop("r2", "Q", "me") == {"stopped": False}
time.sleep(0.2)
assert other.poll() is None, "a planted pid was killed"
other.kill()
# a run with no number is not run (RUN would be 0); a log is never looked for above logs/
with doc.lock:
    cur = doc.read(); cur["runs"].append({"id": "rx", "run": "test"})
    doc.write(cur, replaces=doc.read())
d_ = doc.read()
assert "번호" in p.why_not(d_, d_["runs"][-1], d_["tasks"][-1]) or "number" in p.why_not(d_, d_["runs"][-1], d_["tasks"][-1])
assert p.logs in p.log("..", "..").parents and p.logs in p.log("../../x", "y").parents
print("ok")

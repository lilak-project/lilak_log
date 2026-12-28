"""pipeline on a board that two servers share: a server leaves the other's tasks and states alone; a task that
starts at a run's end; rsync's progress; and LILAK files as Kubernetes jobs, by lilak flow's real runner on a kubectl
that is made up here (its jobs are files): ■ and the time limit delete the job, a restart follows it again."""
import copy, json, os, signal, sys, tempfile, time
from datetime import datetime, timedelta, timezone
from pathlib import Path

d = Path(tempfile.mkdtemp()).resolve()
os.environ.pop("PORTAL_DATA_ROOT", None)
bin_, jobs = d / "bin", d / "jobs"
bin_.mkdir(); jobs.mkdir()
os.environ.update(LILAK_K8S_NAMESPACE="ns-test", LILAK_K8S_HOME_NODE="node-a", PATH=f"{bin_}:{os.environ['PATH']}")
(bin_ / "kubectl").write_text(f"""#!{sys.executable}
import json, sys, time
from pathlib import Path
J, a = Path({str(jobs)!r}), sys.argv[3:]
with (J / "calls").open("a") as f: f.write(" ".join(a) + "\\n")
def out(x): print(json.dumps(x)); sys.exit(0)
def nf(): sys.stderr.write('Error from server (NotFound): not found\\n'); sys.exit(1)
def pod(n):
    end = J / (n + ".end")
    return {{"metadata": {{"name": n}}, "spec": {{"nodeName": "node-a"}}, "status": {{"phase": "Running"}} if not end.exists() else
            {{"phase": "Succeeded", "containerStatuses": [{{"state": {{"terminated": {{"exitCode": int(end.read_text()), "reason": "Completed"}}}}}}]}}}}
if a[0] == "create":
    n = "lilak-t-%d" % sum(p.suffix != ".end" for p in J.glob("lilak-t-*")); (J / (n + ".json")).write_text(sys.stdin.read()); print("job.batch/" + n)
elif a[0] == "delete": (J / (a[2] + ".json")).rename(J / (a[2] + ".deleted"))
elif a[0] == "logs":
    print("Execute Event 99 (100/400)", flush=True)
    while (J / (a[2] + ".json")).exists() and not (J / (a[2] + ".end")).exists(): time.sleep(0.05)
elif a[:2] == ["get", "pods"]:
    n = a[3].split("=")[1]; out({{"items": [pod(n)] if (J / (n + ".json")).exists() else []}})
else:
    n = a[2]; out(pod(n)) if (J / (n + ".json")).exists() else nf()
""")
(bin_ / "kubectl").chmod(0o755)

from fastapi import HTTPException  # noqa: E402
import pipeline  # noqa: E402
from pipeline import Pipeline  # noqa: E402
from rackstore.store import Document  # noqa: E402

pipeline.K8S_WAIT = 0.3
(d / "w").mkdir()
(d / "w/a.sh").write_text("echo $RUN$RUN_LIVE >> a.txt\n")
(d / "w/out_9.root").write_text("x")
(d / "w/r.mac").write_text("x\n")
doc = Document(d / "data.json", keys=("runs", "tasks", "settings"))
OLD = {"state": "running", "at": "2026-12-28T00:00:00Z", "pid": 999999, "mark": "x"}
sh = {"kind": "bash", "target": str(d / "w/a.sh")}
with doc.lock:
    doc.write({"runs": [{"id": "r1", "run": "7", "pipe": {"T": dict(OLD), "Q": {"state": "queued", "prev": None}, "B": {**OLD, "server": "atomx"}, "M": dict(OLD)}},
                        {"id": "r2", "run": "9", "pipe": {"B": {"state": "ok", "server": "atomx", "output": "/there/x"}}}],
               "tasks": [{"id": "T", "name": "T", "server": "atomx", **sh, "output": str(d / "w/out_{run}.root")},
                         {"id": "Q", "name": "Q", "server": "atomx", **sh}, {"id": "B", "name": "B", **sh, "output": str(d / "w/out_{run}.root")},
                         {"id": "M", "name": "M", **sh}, {"id": "A", "name": "A", "after": "M", "auto": True, "server": "atomx", **sh},
                         {"id": "K", "name": "K", "kind": "lilak", "on": "k8s", "server": "alpha00", "target": str(d / "w/r.mac"), "cpu": "2", "memory": "3Gi", "output": "k_{run}.root"}]})
runs = lambda: {r["id"]: r.get("pipe") or {} for r in doc.read()["runs"]}  # noqa: E731


def edit(fn):
    with doc.lock:
        cur = doc.read(); new = copy.deepcopy(cur); fn(new); doc.write(new, replaces=cur)


def until(rid, tid, *want, n=150):
    for _ in range(n):
        st = runs()[rid].get(tid) or {}
        if st.get("state") in want:
            return st
        time.sleep(0.1)
    raise AssertionError((rid, tid, st))


def refused(fn, word="atomx"):
    try:
        fn()
    except HTTPException as e:
        assert e.status_code == 409 and word in str(e.detail), e.detail
        return
    raise AssertionError("not refused")


# the other server's: running, waiting, done or found there — nothing here changes it. One that names no server is ours, as before
p = Pipeline(doc, d, "alpha00")
was = runs()
p.lost(); p.scan()
now = runs()
assert {k: now["r1"][k] for k in "TQB"} == {k: was["r1"][k] for k in "TQB"} and now["r2"] == was["r2"], now
assert now["r1"]["M"]["lost"]
refused(lambda: p.stop("r1", "T", "me")); refused(lambda: p.stop("r1", "Q", "me")); refused(lambda: p.stop("r1", "B", "me"))
refused(lambda: p.start("r2", "T", "me")); refused(lambda: p.queue(["r2"], "T", "me"))
assert "T" not in runs()["r2"], "a refusal was written on the other server's task"
assert p.going(doc.read()) == 0 and Pipeline(doc, d, "atomx").going(doc.read()) == 2
# ... nor does the next one start here by itself, when it is the other's
p.start("r2", "M", "me")
assert until("r2", "M", "ok")["server"] == "alpha00"
time.sleep(0.5)
assert "A" not in runs()["r2"]
# on the server it is of, the same board: found, and judged
q = Pipeline(doc, d, "atomx")
assert q.scan() >= 1 and runs()["r2"]["T"]["found"]
q.lost()
assert runs()["r1"]["T"]["lost"] and "Q" not in runs()["r1"] and runs()["r1"]["B"]["lost"]
# the name is kept on this server, by a file the sync leaves
for k in ("RUNBOARD_SERVER", "PORTAL_HOSTNAME"):
    os.environ.pop(k, None)
(d / ".server").write_text("kept\n")
assert pipeline.server_name(d) == "kept"

# a run's end starts it: not a run that ended before it was set, nor one still taken, nor twice, nor where no server is named
at = lambda **k: (datetime.now(timezone.utc) + timedelta(**k)).isoformat()  # noqa: E731
E = lambda i, **q: {"id": i, "run": i[1:], "daq": q}  # noqa: E731
edit(lambda n: (n["tasks"].extend([{"id": "E", "name": "E", "on_end": True, "server": "alpha00", **sh}, {"id": "F", "name": "F", "on_end": True, **sh}]),
                n["runs"].extend([E("e101", stopped=at(hours=-1), live=False), E("e102", stopped=None, live=True)])))
p.ended()
assert not runs()["e101"] and not runs()["e102"]
edit(lambda n: n["runs"].append(E("e103", stopped=at(seconds=30), live=False)) or n["runs"].append(E("e104", stopped=at(seconds=30), live=True)))
Pipeline(doc, d, "alpha00").ended()                         # a restart remembers when it was set
until("e103", "E", "ok")
first = runs()["e103"]["E"]
p.ended(); time.sleep(0.5)
assert runs()["e103"] == {"E": first} and not runs()["e101"] and not runs()["e102"] and not runs()["e104"], runs()
p.start("e104", "M", "me"); until("e104", "M", "ok")
assert "1041" in (d / "w/a.txt").read_text().split(), "RUN_LIVE"

# rsync's line, written over with \r
p.log("r1", "C").parent.mkdir(parents=True, exist_ok=True)
p.log("r1", "C").write_bytes(b"14 files\n      1,024   3%    1.00MB/s    0:00:09\r  1,234,567  45%  110.00MB/s    0:00:10 (xfr#1, to-chk=3/9)\r")
edit(lambda n: n["runs"][0]["pipe"].update(C={"state": "running", "server": "alpha00"}))
assert p.progress()["r1"]["C"] == 45, p.progress()
edit(lambda n: n["runs"][0]["pipe"].pop("C"))

# Kubernetes: made by lilak flow's runner, its notes and size on the job, its own room, its percent; it ends with the job's code
(d / "w/k_7.root").write_text("x")
edit(lambda n: n.update(settings={"max_runs": 1, "max_k8s": 1}))
job = lambda n: json.loads((jobs / f"lilak-t-{n}.json").read_text())  # noqa: E731


def upto(fn, n=100):
    for _ in range(n):
        if fn():
            return
        time.sleep(0.1)
    raise AssertionError("not in time")


p.start("r1", "K", "me@x", user="kim")
upto(lambda: p.progress().get("r1", {}).get("K") == 25)
assert p.start("r2", "K", "me")["state"] == "queued" and p.start("r2", "M", "me")["state"] == "running"   # each its own room
j = job(0)
assert j["metadata"]["labels"]["lilak/from"] == "runboard" and j["spec"]["template"]["spec"]["containers"][0]["resources"]["limits"] == {"cpu": "2", "memory": "3Gi"}
a = j["metadata"]["annotations"]
assert a["lilak/user"] == "kim" and a["lilak/job"] == "K" and a["lilak/program"] == "LILAK" and a["lilak/output"] == str(d / "w/k_7.root")
assert {"name": "RUN", "value": "7"} in j["spec"]["template"]["spec"]["containers"][0]["env"]
(jobs / "lilak-t-0.end").write_text("0")
st = until("r1", "K", "ok", "failed")
assert st["state"] == "ok" and st["exit"] == 0 and st["job"] == "lilak-t-0", st
# ■: SIGINT (SIGTERM would leave the job), and the job is gone
until("r2", "K", "running")
sent, real = [], os.killpg
os.killpg = lambda pid, sig: (sent.append(sig), real(pid, sig))
assert p.stop("r2", "K", "me") == {"stopped": True}
st = until("r2", "K", "failed")
assert st["stopped"] == "me" and st["exit"] == 130 and sent == [signal.SIGINT] and (jobs / "lilak-t-1.deleted").exists(), (st, sent)
# over its time: the same
edit(lambda n: next(t for t in n["tasks"] if t["id"] == "K").update(timeout=0.03))
p.start("r2", "K", "me")
st = until("r2", "K", "failed")
assert st["timeout"] and sent == [signal.SIGINT] * 2 and (jobs / "lilak-t-2.deleted").exists(), (st, sent)
os.killpg = real
edit(lambda n: next(t for t in n["tasks"] if t["id"] == "K").pop("timeout"))


def end_life(rid, sig):
    """This runboard ends, the follower with it. Returns its pid and the next one's pipeline."""
    pid, old = runs()[rid]["K"]["pid"], p
    def gone(*a, **k): raise SystemExit                       # its thread ends as the process would, writing nothing
    old._state = old._set = old._done = gone
    real(pid, sig)
    upto(lambda: (rid, "K") not in old._following)
    pipeline._procs.clear()
    return pid, Pipeline(doc, d, "alpha00")


def other_life(rid):
    global p
    pid, p = end_life(rid, signal.SIGTERM)                    # as a restart of the portal sends
    p.lost()
    return pid


# a restart: the follower is gone, the job is not: found again by its name, and judged by its end
p.start("r1", "K", "me"); upto(lambda: (jobs / "lilak-t-3.json").exists() and pipeline.k8s_job(p.log("r1", "K")))
pid = other_life("r1")
upto(lambda: runs()["r1"]["K"]["pid"] != pid)
assert runs()["r1"]["K"]["state"] == "running" and (jobs / "lilak-t-3.json").exists() and "--attach" not in (jobs / "calls").read_text()
upto(lambda: "attached to job lilak-t-3" in p.log("r1", "K").read_text())
(jobs / "lilak-t-3.end").write_text("0")
st = until("r1", "K", "ok", "failed")
assert st["state"] == "ok" and st["adopted"], st
# ... and stopped after one
p.start("r1", "K", "me"); upto(lambda: (jobs / "lilak-t-4.json").exists() and pipeline.k8s_job(p.log("r1", "K")))
pid = other_life("r1"); upto(lambda: runs()["r1"]["K"]["pid"] != pid)
p.stop("r1", "K", "me")
st = until("r1", "K", "failed")
assert st["stopped"] == "me" and (jobs / "lilak-t-4.deleted").exists(), st
# the follower alone dies (killed): followed again, not failed
p.start("r1", "K", "me"); upto(lambda: (jobs / "lilak-t-5.json").exists() and pipeline.k8s_job(p.log("r1", "K")))
pid = runs()["r1"]["K"]["pid"]; os.killpg(pid, signal.SIGKILL)
upto(lambda: runs()["r1"]["K"]["pid"] != pid); assert runs()["r1"]["K"]["state"] == "running"
(jobs / "lilak-t-5.end").write_text("3")
st = until("r1", "K", "ok", "failed")
assert st["state"] == "failed" and st["exit"] == 3, st
# running, but nobody follows it here: ■ deletes the job itself
p.start("r1", "K", "me"); upto(lambda: (jobs / "lilak-t-6.json").exists() and pipeline.k8s_job(p.log("r1", "K")))
_, p = end_life("r1", signal.SIGKILL)
assert p.stop("r1", "K", "me") == {"stopped": True} and (jobs / "lilak-t-6.deleted").exists() and runs()["r1"]["K"]["state"] == "failed"
# whose job it is (kubeboard shows its log to that one): the username of the login, by ▶ and through the queue; nothing
# of the request, the task or the display name; and nobody's when it started by itself
os.environ.update(RUNBOARD_DATA_DIR=str(d / "app"), RUNBOARD_SERVER="alpha00")
import main  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from lilak_portal_auth import manager  # noqa: E402
me = {}
main.app.dependency_overrides[manager] = lambda: me
c, P = TestClient(main.app), main.PIPE                       # not entered: its loops do not run
kt = {"kind": "lilak", "on": "k8s", "server": "alpha00", "target": str(d / "w/r.mac"), "user": "eve", "label": "lilak/user=eve", "note": "lilak/user=eve"}
with main.DOC.lock:
    main.DOC.write({"runs": [{"id": f"u{n}", "run": str(n)} for n in range(1, 4)] + [E("u4", stopped=at(seconds=30), live=False)], "settings": {"max_k8s": 1},
                    "tasks": [{"id": "U", "name": "U", **kt}, {"id": "V", "name": "V", "after": "U", "auto": True, **kt}, {"id": "W", "name": "W", "on_end": True, **kt}]})


def ends():
    """The jobs now running end well; {(run, task): annotations} of those."""
    out = {}
    for r in main.DOC.read()["runs"]:
        for tid, st in (r.get("pipe") or {}).items():
            f = jobs / (pipeline.k8s_job(P.log(r["id"], tid)) + ".json")
            if st.get("state") == "running" and f.is_file():
                x = json.loads(f.read_text())
                assert {"name": "RUN", "value": r["run"]} in x["spec"]["template"]["spec"]["containers"][0]["env"]
                out[r["id"], tid] = x["metadata"]["annotations"]
                f.with_suffix(".end").write_text("0")
    return out


say_eve = {"user": "eve", "who": "eve", "username": "eve", "by": "eve", "label": ["lilak/user=eve"], "note": ["lilak/user=eve"]}
me.update(username="kim", name="Kim Display", email="kim@x", role="admin")
assert c.post("/api/pipeline/run", json={"run": "u1", "task": "U", **say_eve}).json()["state"] == "running"
me.update(username="lee", name="Lee Display", email="lee@x")
assert c.post("/api/pipeline/run", json={"run": "u2", "task": "U", **say_eve}).json()["state"] == "queued"      # ▶, no room
me.update(username="park", name="Park Display", email="park@x")
assert c.post("/api/pipeline/queue", json={"runs": ["u3"], "task": "U", **say_eve}).json() == {"queued": 1}      # the column's ▶
P.ended()                                                                                                        # a run's end
me.update(username=None, name="No One", email="none@x")
got = {}
upto(lambda: got.update(ends()) or len(got) == 7, 300)
assert {k: v.get("lilak/user") for k, v in got.items()} == {("u1", "U"): "kim", ("u2", "U"): "lee", ("u3", "U"): "park", ("u4", "W"): None,
                                                            ("u1", "V"): None, ("u2", "V"): None, ("u3", "V"): None}, got
assert not any(w in json.dumps(v) for v in got.values() for w in ("eve", "Display", "@x", '"runboard"')), got
upto(lambda: P._state("u1", "U").get("state") == "ok")
assert P._state("u1", "U")["by"] == "kim@x" and P._state("u4", "W")["by"] == "runboard"
c.post("/api/pipeline/run", json={"run": "u1", "task": "U"})                                                     # a login without a username: nobody's
upto(lambda: P._state("u1", "U").get("pid") and pipeline.k8s_job(P.log("u1", "U")))
last = json.loads((jobs / (pipeline.k8s_job(P.log("u1", "U")) + ".json")).read_text())["metadata"]["annotations"]
assert "lilak/user" not in last, last
c.post("/api/pipeline/stop", json={"run": "u1", "task": "U"}); upto(lambda: P._state("u1", "U").get("state") == "failed")
# a size that is no size, no namespace: refused before anything is made
n = len(list(jobs.glob("lilak-t-*")))
edit(lambda x: next(t for t in x["tasks"] if t["id"] == "K").update(memory="4G; ls"))
refused(lambda: p.start("r1", "K", "me"), "4Gi")
pipeline.K8S_NS = ""
assert not pipeline.k8s_ok()
refused(lambda: p.start("r1", "K", "me"), "")
assert len(list(jobs.glob("lilak-t-*"))) == n
print("ok")

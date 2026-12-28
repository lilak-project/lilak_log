"""a press on the other server's task: asked through the document two servers share (here one file, as after a sync)."""
import copy, os, tempfile, time
from datetime import datetime, timedelta, timezone
from pathlib import Path

d = Path(tempfile.mkdtemp()).resolve()
os.environ.pop("PORTAL_DATA_ROOT", None)
from fastapi import HTTPException  # noqa: E402
from pipeline import ASK_S, Pipeline  # noqa: E402
from rackstore.store import Document  # noqa: E402

(d / "a.sh").write_text("echo $RUN >> a.txt\n"); (d / "slow.sh").write_text("sleep 30\n")
doc = Document(d / "data.json", keys=("runs", "tasks", "settings"))
T = lambda i, f="a.sh", **k: {"id": i, "name": i, "kind": "bash", "server": "alpha00", "target": str(d / f), **k}  # noqa: E731
with doc.lock:
    doc.write({"runs": [{"id": "r1", "run": "1"}, {"id": "r2", "run": "2", "pipe": {"C": {"state": "ok", "server": "alpha00"}}}, {"id": "r3", "run": "3"}],
               "tasks": [T("C"), T("R", after="C"), T("S", "slow.sh"), T("X", server="atomx")], "settings": {}})
(d / "A").mkdir(); (d / "B").mkdir()
here, there = Pipeline(doc, d / "A", "atomx"), Pipeline(doc, d / "B", "alpha00")
pipe = lambda r: next(x for x in doc.read()["runs"] if x["id"] == r).get("pipe") or {}  # noqa: E731


def until(r, t, want):
    for _ in range(100):
        if pipe(r).get(t, {}).get("state") == want:
            return pipe(r)[t]
        time.sleep(0.1)
    raise AssertionError((r, t, pipe(r)))


def refused(fn):
    try:
        fn()
    except HTTPException as e:
        return str(e.detail)
    raise AssertionError("not refused")


# its own task is not asked for; one that waits on another is not either
assert here.ask("run", ["r1"], "X", "me") is None and there.ask("run", ["r1"], "C", "me") is None
assert "C" in refused(lambda: here.ask("run", ["r1"], "R", "me"))
# nobody there said yes: refused, with why, and what it had is kept
assert here.ask("run", ["r2"], "C", "me")["asked"] == 1
here.asked(); assert "no" not in pipe("r2")["ask:C"]            # not the asker's to answer
there.asked()
assert "atomx" in pipe("r2")["ask:C"]["no"] and pipe("r2")["C"]["state"] == "ok" and not (d / "a.txt").exists()
# said there, in a file of that server alone
refused(lambda: there.accept("elsewhere", True))
assert there.accept("atomx", True) == ["atomx"] and here.accepts() == [] and (d / "B/.accept.json").exists()
# pressed again: run there, once, by whom; asked twice is refused
here.ask("run", ["r2"], "C", "me"); refused(lambda: here.ask("run", ["r2"], "C", "me"))
there.asked(); there.asked()
st = until("r2", "C", "ok")
time.sleep(0.3)
assert st["by"] == "me (atomx)" and st["server"] == "alpha00" and "ask:C" not in pipe("r2") and (d / "a.txt").read_text() == "2\n", (st, pipe("r2"))
# a task and the one after it, asked together
here.ask("run", ["r1"], "C", "me"); here.ask("run", ["r1"], "R", "me")
there.asked(); until("r1", "R", "ok"); assert pipe("r1")["C"]["state"] == "ok"
# taken back before it is answered
here.ask("run", ["r3"], "S", "me"); assert here.ask("stop", ["r3"], "S", "me")["asked"] == 1 and pipe("r3") == {}
there.asked(); assert pipe("r3") == {}
# stopped from here
here.ask("run", ["r3"], "S", "me"); there.asked(); until("r3", "S", "running")
refused(lambda: here.ask("run", ["r3"], "S", "me"))
here.ask("stop", ["r3"], "S", "me"); there.asked()
assert until("r3", "S", "failed")["stopped"] == "me (atomx)" and "ask:S" not in pipe("r3")


def late(s):
    with doc.lock:
        cur = doc.read(); new = copy.deepcopy(cur)
        next(x for x in new["runs"] if x["id"] == "r3")["pipe"]["ask:S"]["at"] = (datetime.now(timezone.utc) - timedelta(seconds=s)).isoformat()
        doc.write(new, replaces=cur)


# it came late (the sync was down): not run. No answer at all: the asker gives up, and it is not run after that
here.ask("run", ["r3"], "S", "me"); late(ASK_S + 5); there.asked()
assert pipe("r3")["ask:S"]["no"] and pipe("r3")["S"]["state"] == "failed"
here.ask("run", ["r3"], "S", "me"); late(ASK_S + 65); here.asked()
assert "alpha00" in pipe("r3")["ask:S"]["no"]; there.asked(); assert pipe("r3")["S"]["state"] == "failed"
# taken away again: refused again. An old refusal goes when the task runs
there.accept("atomx", False); here.ask("run", ["r2"], "C", "me"); there.asked(); assert pipe("r2")["ask:C"]["no"]
there.start("r2", "C", "you"); until("r2", "C", "ok"); assert "ask:C" not in pipe("r2")
print("ask ok")

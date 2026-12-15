"""Who may change what runs on the host, what a task is handed, and which paths are looked at."""
import os, tempfile, time
from pathlib import Path

root = Path(tempfile.mkdtemp())                     # the portal's data root
os.environ.pop("PORTAL_PORT", None)                 # no portal to ask: reach() says yes outside the root
os.environ["PORTAL_DATA_ROOT"] = str(root)
os.environ["RUNBOARD_DATA_DIR"] = str(root / "runboard")
os.environ["PORTAL_SERVICE_KEY"] = "do-not-pass"
os.environ["SOME_TOKEN"] = "do-not-pass"
from fastapi import HTTPException
import pipeline
from main import guard
from rackstore.store import Document


def refused(fn, code):
    try:
        fn()
    except HTTPException as e:
        assert e.status_code == code, e.detail
        return
    raise AssertionError("not refused")


# R1: tasks, settings and a run's pipe are a manager's; the runs themselves anyone's.
user, mgr = {"role": "user"}, {"role": "manager"}
cur = {"runs": [{"id": "r", "run": "1", "title": "a", "pipe": {"t": {"state": "ok"}}}],
       "tasks": [{"id": "t", "target": "/x/a.sh"}], "settings": {}}
guard(user, {**cur, "runs": [{**cur["runs"][0], "title": "b"}]}, cur)
guard(user, {**cur, "runs": cur["runs"] + [{"id": "n", "run": "2"}]}, cur)
refused(lambda: guard(user, {**cur, "tasks": [{"id": "t", "target": "/tmp/evil.sh"}]}, cur), 403)
refused(lambda: guard(user, {**cur, "settings": {"x": 1}}, cur), 403)
refused(lambda: guard(user, {**cur, "runs": [{**cur["runs"][0], "pipe": {}}]}, cur), 403)
refused(lambda: guard(user, {**cur, "runs": cur["runs"] + [{"id": "n", "pipe": {"t": {"state": "ok"}}}]}, cur), 403)
guard(mgr, {**cur, "tasks": []}, cur)
# …and a run sent twice under one id (a changed copy beside the original) is refused, for anyone
twin = {**cur["runs"][0], "pipe": {"t": {"state": "running", "pid": 1, "mark": "/"}}}
refused(lambda: guard(user, {**cur, "runs": [twin, cur["runs"][0]]}, cur), 400)
refused(lambda: guard(mgr, {**cur, "runs": [twin, cur["runs"][0]]}, cur), 400)
# …and so are the columns a person makes and their values on a run.
guard(user, {**cur, "columns": [{"id": "c", "name": "quality", "type": "select", "options": "good, bad"}],
             "runs": [{**cur["runs"][0], "x": {"c": "good"}}]}, cur)
import main
assert "columns" in main.DOC.keys

# R1: a task's file never under the data root (uploads land there); R3: no .. or odd characters in input/output.
refused(lambda: pipeline.paths({"target": str(root / "runboard/uploads/x.sh")}, "1"), 400)
w = Path(tempfile.mkdtemp())
refused(lambda: pipeline.paths({"target": str(w / "a.sh"), "output": "../../etc/*"}, "1"), 400)
refused(lambda: pipeline.paths({"target": str(w / "a.sh"), "input": "x;rm"}, "1"), 400)
assert pipeline.paths({"target": str(w / "a.sh"), "output": "out/r_{run:04d}*.root"}, "7")["output"] == w / "out/r_0007*.root"

# R2: a task gets RUN, not the portal's keys or anything secret-looking.
(w / "a.sh").write_text('env > env_$RUN.txt\n')
doc = Document(w / "data.json", keys=("runs", "tasks", "settings"))
with doc.lock:
    doc.write({"runs": [{"id": "r", "run": "5"}], "tasks": [{"id": "t", "name": "t", "kind": "bash", "target": str(w / "a.sh"),
                                                              "output": "env_{run}.txt"}]})
p = pipeline.Pipeline(doc, w)
p.start("r", "t", "test")
for _ in range(50):
    if doc.read()["runs"][0]["pipe"]["t"]["state"] != "running":
        break
    time.sleep(0.1)
env = (w / "env_5.txt").read_text()
assert "RUN=5" in env and "do-not-pass" not in env, env
print("ok")

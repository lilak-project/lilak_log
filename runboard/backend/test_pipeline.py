"""pipeline: a task runs with RUN set, writes its output, the next (auto) follows; not before its time."""
import os, tempfile, time
from pathlib import Path
os.environ.pop("PORTAL_DATA_ROOT", None)          # no portal: every folder may be used
from fastapi import HTTPException
from rackstore.store import Document
from pipeline import Pipeline

d = Path(tempfile.mkdtemp())
(d / "w").mkdir()
(d / "w/a.sh").write_text('echo "run $RUN" > out_$RUN.txt\n')
(d / "w/b.sh").write_text('cat out_$RUN.txt > b_$(printf %04d $RUN).txt\n')
doc = Document(d / "data.json", keys=("runs", "tasks", "settings"))
with doc.lock:
    doc.write({"runs": [{"id": "r1", "run": "7"}],
               "tasks": [{"id": "a", "name": "a", "kind": "bash", "target": str(d / "w/a.sh"), "output": "out_{run}.txt"},
                         {"id": "b", "name": "b", "kind": "bash", "target": str(d / "w/b.sh"), "after": "a", "auto": True,
                          "input": "out_{run}.txt", "output": "b_{run:04d}.txt"}]})
p = Pipeline(doc, d)
try:
    p.start("r1", "b", "t")
    raise AssertionError("b ran before a")
except HTTPException as e:
    assert e.status_code == 409
p.start("r1", "a", "t")
for _ in range(50):
    pipe = doc.read()["runs"][0].get("pipe", {})
    if pipe.get("b", {}).get("state") in ("ok", "failed"):
        break
    time.sleep(0.1)
assert pipe["a"]["state"] == "ok" and pipe["a"]["output"].endswith("out_7.txt"), pipe
assert pipe["b"]["state"] == "ok", (pipe, p.log("r1", "b").read_text())          # by itself, after a
assert (d / "w/b_0007.txt").read_text() == "run 7\n"
# made outside: a second run whose output is there is found done
(d / "w/out_8.txt").write_text("x")
with doc.lock:
    cur = doc.read(); doc.write({**cur, "runs": cur["runs"] + [{"id": "r2", "run": "8"}]}, replaces=cur)
assert p.scan() == 1 and doc.read()["runs"][1]["pipe"]["a"]["found"]
print("ok")

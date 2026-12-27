"""A task's `source` keeps it to that source's runs; a `scope` task runs nothing and names the run's raw files."""
import os, tempfile, time
from pathlib import Path
os.environ.pop("PORTAL_DATA_ROOT", None)          # no portal: every folder may be used
from fastapi import HTTPException
from rackstore.store import Document
import pipeline

d = Path(tempfile.mkdtemp()).resolve()
(d / "real/cobo0").mkdir(parents=True); (d / "real/cobo1").mkdir(); (d / "raw").symlink_to(d / "real")
for c in (0, 1):
    (d / f"real/cobo{c}/run_0010.dat.x").write_text("x")
(d / "a.sh").write_text("echo hi > out_$RUN.txt\n")
doc = Document(d / "data.json", keys=("runs", "tasks", "settings"))
scope = {"id": "s", "name": "raw", "kind": "scope", "source": "ganil_daq", "input": str(d / "raw/cobo[0-5]/run_{run:04d}.dat*"),
         "output": "out_{run}.txt", "target": str(d / "a.sh"), "after": "a", "auto": True}
with doc.lock:
    doc.write({"runs": [{"id": "q", "run": "10", "source": "ganil_daq"}, {"id": "n", "run": "10", "source": "nptool_runner"}],
               "tasks": [scope, {"id": "a", "name": "a", "kind": "bash", "source": "ganil_daq", "target": str(d / "a.sh"), "output": "out_{run}.txt"}]})
p = pipeline.Pipeline(doc, d)


def refused(fn, code):
    try:
        fn()
    except HTTPException as e:
        assert e.status_code == code, (e.status_code, e.detail)
        return
    raise AssertionError("not refused")


pipe = lambda rid: next(r for r in doc.read()["runs"] if r["id"] == rid).get("pipe") or {}  # noqa: E731
# scope: the real files of the run, nothing started and nothing written on the run
assert pipeline.raw(scope, "10") == [str(d / f"real/cobo{c}/run_0010.dat.x") for c in (0, 1)]
assert pipeline.raw({**scope, "input": "raw/cobo0/run_{run:04d}.dat*"}, "10") == [str(d / "real/cobo0/run_0010.dat.x")]
refused(lambda: pipeline.raw(scope, "11"), 404)
refused(lambda: pipeline.raw({**scope, "input": "../../etc/*"}, "10"), 400)
refused(lambda: pipeline.raw({**scope, "input": ""}, "10"), 400)
ok, pipeline.reach = pipeline.reach, lambda *_: False
refused(lambda: pipeline.raw(scope, "10"), 409)       # a folder the portal has not approved
pipeline.reach = ok
refused(lambda: p.start("q", "s", "t"), 400)
assert p.queue(["q"], "s", "t") == {"queued": 0} and pipe("q") == {}
# source: not on the other source's run of the same number — pressed, queued or found
refused(lambda: p.start("n", "a", "t"), 409)
assert pipe("n") == {}
assert p.queue(["n"], "a", "t") == {"queued": 0}
# a list of sources: those runs only; an empty one, no run; '' every run
on = lambda src: [pipeline.fits({"source": src}, r) for r in ({"source": "ganil_daq"}, {"source": "nptool_runner"}, {})]  # noqa: E731
assert on(["ganil_daq"]) == [True, False, False] and on(["ganil_daq", "nptool_runner"]) == [True, True, False]
assert on([]) == [False] * 3 and on("") == on(None) == [True] * 3 and on("ganil_daq") == [True, False, False]
# 'none', as it was once stored: for no run, one without a source either
assert not any(pipeline.fits({"source": "none"}, r) for r in ({}, {"source": "ganil_daq"}, {"source": "manual"}))
# flow_id: a LILAK file as lilak_flow names it, through a link too; nothing else, nothing outside the LILAK folder
(d / "lilak/m").mkdir(parents=True); (d / "lilak/m/a_0010.mac").write_text("x"); (d / "out.mac").write_text("x"); (d / "ln").symlink_to(d / "lilak")
pipeline.LILAK_PATH = d / "lilak"
for t in ("m/a_{run:04d}.mac", str(d / "lilak/m/a_0010.mac"), str(d / "ln/m/a_0010.mac")):
    assert pipeline.flow_id({"kind": "lilak", "target": t}, "10") == "lilak:m/a_0010.mac", t
for t, code in (({"target": "m/none.mac"}, 404), ({"target": str(d / "out.mac")}, 409), ({"target": str(d / "a.sh")}, 400), ({"kind": "root", "target": "m/a_0010.mac"}, 400)):
    refused(lambda: pipeline.flow_id(t, "10"), code)
p.start("q", "a", "t")
for _ in range(50):
    if pipe("q").get("a", {}).get("state") in ("ok", "failed"):
        break
    time.sleep(0.1)
time.sleep(0.3)
assert pipe("q")["a"]["state"] == "ok" and "s" not in pipe("q"), pipe("q")      # the auto scope task did not "run"
p.scan()
assert pipe("n") == {} and "s" not in pipe("q")
print("ok")

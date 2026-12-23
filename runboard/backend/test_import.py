"""merge(): one row per run number, from its last attempt; a hand-written row keeps its words."""
import os, tempfile
os.environ.setdefault("RUNBOARD_DATA_DIR", tempfile.mkdtemp())
from main import merge

A = lambda run, note, started, size: {"run": run, "note": note, "started": started, "stopped": started,
                                      "elapsed_s": 12.0, "size": size, "files": [{"path": "cobo0/x", "size": 1}]}
runs = [{"id": "h", "run": "472", "source": "manual", "title": "mine", "date": "", "time": ""}]
attempts = [A(473, "late", "2026-12-11T12:00:00+00:00", 9), A(473, "early", "2026-12-11T11:00:00+00:00", 1),
            A(472, "daq note", "2026-12-11T11:47:59+00:00", 3026689538)]
assert merge(runs, attempts, "/run") == (1, 1)
r473 = next(r for r in runs if r["run"] == "473")
assert r473["title"] == "late" and r473["size"] == 9 and r473["source"] == "ganil_daq"
r472 = next(r for r in runs if r["run"] == "472")
assert r472["title"] == "mine" and r472["source"] == "manual" and r472["size"] == 3026689538 and r472["date"]
assert merge(runs, attempts, "/run") == (0, 0)            # again: nothing new
assert merge(runs, attempts, "/run", {"999"}) == (0, 0)   # only the runs asked for
print("ok")
# another source's run of the same number is not the DAQ's: the DAQ gets a row of its own
runs = [{"id": "n", "run": "10", "source": "nptool_runner", "title": "sim"}]
assert merge(runs, [A(10, "daq", "2026-12-11T11:00:00+00:00", 5)], "/run") == (1, 0)
assert next(r for r in runs if r["id"] == "n") == {"id": "n", "run": "10", "source": "nptool_runner", "title": "sim"}
print("ok sources")

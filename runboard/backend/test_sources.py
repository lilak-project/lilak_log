"""The board's sources: written once from the share set, then a person's; one taken off is not read from again."""
import json, os, tempfile
from pathlib import Path
root = Path(tempfile.mkdtemp())
os.environ.update(RUNBOARD_DATA_DIR=str(root / "rb"), PORTAL_DATA_ROOT=str(root), PORTAL_PROJECT="p")
from fastapi import HTTPException
import main

sets = lambda m: (root / "_portal").mkdir(exist_ok=True) or (root / "_portal/share_sets.json").write_text(json.dumps({"sets": [{"members": m}]}))  # noqa: E731
froms = lambda: [s["from"] for s in main._sources()]  # noqa: E731


def put(**kw):
    with main.DOC.lock:
        cur = main.DOC.read()
        main.DOC.write({**cur, **kw}, "t", replaces=cur)


sets({"runboard": "p"})
assert froms() == [] and not main.SEEDED.exists()                    # nothing to read from: one tab, asked again later
sets({"runboard": "p", main.DAQ: "", "nptool_runner": "runs"})
assert froms() == ["nptool_runner", "ganil_daq"]                     # newest first, as a new record goes on top
assert main._reads_daq() and main.import_sources({})["set"] == {"ganil_daq": "", "nptool_runner": "runs"} and main.import_sources({})["rest"] is False
put(runs=[{"id": "1", "run": "1", "source": "ganil_daq"}, {"id": "2", "run": "1", "source": "nptool_runner"}])
assert main.import_sources({})["rest"] is False
put(sources=[s for s in main._sources() if s["from"] != "ganil_daq"])
assert froms() == ["nptool_runner"] and not main._reads_daq()           # taken off stays off, and is not read
assert main.import_sources({})["rest"] is True and len(main.DOC.read()["runs"]) == 2
put(sources=[])
assert froms() == [] and not main._reads_daq()
# two sources from one place are refused; only a manager edits them
main.is_manager, two = (lambda me: me["m"]), [{"id": "a", "from": "ganil_daq"}, {"id": "b", "from": "ganil_daq"}]
for me, new, code in (({"m": True}, two, 400), ({"m": False}, two[:1], 403)):
    try:
        main.guard(me, {"sources": new}, {})
        raise AssertionError("not refused")
    except HTTPException as e:
        assert e.status_code == code
main.guard({"m": True}, {"sources": [*two[:1], {"id": "c", "from": ""}, {"id": "d", "from": ""}]}, {})
# the DAQ outside the share set: read only where a manager put it among the sources, on that server
def refused(fn, code):
    try:
        fn()
    except HTTPException as e:
        assert e.status_code == code, (e.status_code, e.detail)
        return
    raise AssertionError("not refused")


sets({"runboard": "p"})
daq = [{"id": "a", "name": "DAQ", "from": "ganil_daq"}]
main._allow("ganil_daq", False)
put(sources=daq)                                                     # as a sync brings it: nobody here said so
assert not main._reads_daq()
refused(lambda: main._daq_runs(), 409); refused(lambda: main.import_follow({"on": True}, {}), 409)
(root / main.DAQ).mkdir(); (root / main.DAQ / "service.json").write_text("{}")
assert main._daq_state() == "ask"
main.guard({"m": False}, {"sources": daq}, {"sources": daq})         # not a manager's: nothing is allowed by it
main.guard({"m": True, "via": "x"}, {"sources": daq}, {"sources": []})   # nor by what a service writes for one
main.guard({"m": True}, {"sources": daq}, {"sources": daq})          # nor by another change of the sources
assert not main._reads_daq()
refused(lambda: main.import_allow({"m": True, "via": "x"}), 409)
main.import_allow({"m": True})
assert main._reads_daq() and main._daq_state() == "off"
main.guard({"m": True}, {"sources": []}, {"sources": daq})           # taken off: no longer, were it to come back
assert not main._reads_daq()
main.guard({"m": True}, {"sources": daq}, {"sources": []})
assert main._reads_daq()
refused(lambda: main._import("t"), 503)                              # allowed, not running: said, and kept with the last reading
assert main.import_sources({})["read"]["ganil_daq"]["error"]
import http.server, threading  # noqa: E402


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers()
        self.wfile.write(json.dumps({"run_dir": "/r", "attempts": [{"run": 7, "started": "2026-12-11T12:00:00+00:00", "files": []}]}).encode())

    def log_message(self, *_):
        pass


srv = http.server.HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
(root / main.DAQ / ".port").write_text(str(srv.server_port))
assert main._daq_state() == "on" and main._import("t")["added"] == 1
last = main.import_sources({})["read"]["ganil_daq"]
assert last["added"] == 1 and not last.get("error") and last["at"]
main.import_read({"added": 2, "updated": 1}, {}); main.import_read({"error": "no"}, {})
last = main.import_sources({})["read"]["nptool_runner"]
assert last["added"] == 2 and last["error"] == "no"                  # an error keeps when it last went well
refused(lambda: main.guard({"m": True}, {"sources": [{"id": "n", "from": "nptool_runner", "at": "../x"}]}, {}), 400)
main.guard({"m": True}, {"sources": [{"id": "n", "from": "nptool_runner", "at": "runs", "projects": ["a"]}]}, {})
# what the raw and flow buttons open: the set's project, else the service's only one that is nobody's own
refused(lambda: main._opens("scope"), 409)                           # no scope here
for p in ("one", "mine", "_old"):
    (root / "scope/projects" / p).mkdir(parents=True)
(root / "scope/projects/mine/.owner").write_text("7")
assert main._opens("scope") == "one"
(root / "scope/projects/two").mkdir()
refused(lambda: main._opens("scope"), 409)                           # several: said, not guessed
sets({"runboard": "p", "scope": "two"})
assert main._opens("scope") == "two"
(root / "raw_1.root").write_text("x")
t = {"id": "raw", "kind": "scope", "input": str(root / "raw_{run}.root")}
put(tasks=[t], runs=[{"id": "1", "run": "1", "source": "ganil_daq"}])
assert main.pipeline_raw("1", "raw", {})["project"] == "two"
print("ok")

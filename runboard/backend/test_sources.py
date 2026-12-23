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
assert main._in_set() and main.import_sources({})["nptool"] == "runs" and main.import_sources({})["rest"] is False
put(runs=[{"id": "1", "run": "1", "source": "ganil_daq"}, {"id": "2", "run": "1", "source": "nptool_runner"}])
assert main.import_sources({})["rest"] is False
put(sources=[s for s in main._sources() if s["from"] != "ganil_daq"])
assert froms() == ["nptool_runner"] and not main._in_set()           # taken off stays off, and is not read
assert main.import_sources({})["rest"] is True and len(main.DOC.read()["runs"]) == 2
put(sources=[])
assert froms() == [] and not main._in_set()
# two sources from one place are refused; only a manager edits them
main.is_manager, two = (lambda me: me["m"]), [{"id": "a", "from": "ganil_daq"}, {"id": "b", "from": "ganil_daq"}]
for me, new, code in (({"m": True}, two, 400), ({"m": False}, two[:1], 403)):
    try:
        main.guard(me, {"sources": new}, {})
        raise AssertionError("not refused")
    except HTTPException as e:
        assert e.status_code == code
main.guard({"m": True}, {"sources": [*two[:1], {"id": "c", "from": ""}, {"id": "d", "from": ""}]}, {})
print("ok")

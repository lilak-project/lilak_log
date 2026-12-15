"""The pipeline: what is done to each run, task by task, run here.

A task (the document's `tasks`, edited on the pipeline tab) is one file run for one
run number: a LILAK parameter file (`lilak`, root on LILAK's run_lilak.C), a ROOT
macro, a python or a bash script. It runs from its own folder with RUN=<run> set,
in a login shell (ROOT's and LILAK's environment are there). `{run}` / `{run:04d}`
in its file, input and output are that number.

    input   what must exist before it may run (a path or a glob, from the file's folder)
    output  what it makes: there = done (a run made before runboard is found by scan);
            a .root opens in data_viewer
    after   the task that must have finished well first
    auto    run by itself as soon as `after` finished well

A run's state per task is kept on the run, `pipe: {task id: {state, at, end, exit, output}}`,
state running | ok | failed. Only a manager starts a task (it runs on this host), and only in
folders the portal approved for runboard (the account menu's Outside paths).
"""
import copy
import glob
import os
import re
import shlex
import subprocess
import threading
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException

from lilak_portal_auth import require_reach, say

KINDS = ("lilak", "root", "python", "bash")
LILAK_PATH = Path(os.environ.get("LILAK_PATH") or Path.home() / "Research" / "lilak").expanduser()
SAFE = re.compile(r"[A-Za-z0-9_./+~-]+")         # a path that goes into a shell line and a C++ string
SHELL = "/bin/zsh" if Path("/bin/zsh").exists() else "/bin/bash"
WHY = "runboard pipeline: a task's file, input and output"
_procs: dict = {}                                 # (run id, task id) -> Popen, while it runs


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def fill(text: str, run: str) -> str:
    """`{run}` and `{run:04d}` in a task's paths, as the run's number."""
    if not text:
        return ""
    n = int(re.sub(r"\D", "", run) or 0)
    try:
        return text.format(run=n)
    except (KeyError, IndexError, ValueError):
        raise HTTPException(400, say(f"경로의 {{}} 는 {{run}} 이나 {{run:04d}} 만 됩니다: {text}",
                                     f"Only {{run}} or {{run:04d}} may stand in braces: {text}")) from None


def paths(task: dict, run: str) -> dict:
    """The task's file, its folder, input and output for this run (absolute)."""
    f = fill(str(task.get("target") or "").strip(), run)
    if not f or not SAFE.fullmatch(f) or ".." in f.split("/"):
        raise HTTPException(400, say(f"작업 파일 경로가 올바르지 않습니다: {f!r}", f"Not a usable task file path: {f!r}"))
    p = Path(f).expanduser()
    if not p.is_absolute():
        p = LILAK_PATH / p
    at = lambda s: (p.parent / s) if s else None  # noqa: E731
    return {"file": p, "dir": p.parent, "input": at(fill(task.get("input") or "", run)),
            "output": at(fill(task.get("output") or "", run))}


def line(task: dict, p: Path) -> str:
    kind = task.get("kind") or "lilak"
    if kind == "lilak":
        call = str(LILAK_PATH / "macros" / "run_lilak.C") + '("' + str(p) + '",0,1)'
        return f"root -l -b -q {shlex.quote(call)}"
    if kind == "root":
        return f"root -l -b -q {shlex.quote(str(p))}"
    if kind == "python":
        return f"python3 {shlex.quote(str(p))}"
    if kind == "bash":
        return f"bash {shlex.quote(str(p))}"
    raise HTTPException(400, say(f"작업 종류는 {', '.join(KINDS)} 중 하나입니다.", f"A task's kind is one of {', '.join(KINDS)}."))


def found(out: Path | None) -> str:
    """The output that is there (the newest a glob matches), '' when none. Its real path: a
    folder reached by a link (data_reco -> the DAQ disk) is approved for others by where it is."""
    if not out:
        return ""
    hits = sorted(glob.glob(str(out)), key=lambda x: os.path.getmtime(x))
    return os.path.realpath(hits[-1]) if hits else ""


class Pipeline:
    def __init__(self, doc, data: Path):
        self.doc, self.logs = doc, data / "pipeline"

    def log(self, rid: str, tid: str) -> Path:
        safe = lambda s: re.sub(r"[^\w.-]", "_", s)  # noqa: E731
        return self.logs / safe(rid) / (safe(tid) + ".log")

    # -- the document ---------------------------------------------------------
    def _change(self, fn, who: str = "runboard"):
        """fn(new document) under the lock, written when it says something changed."""
        with self.doc.lock:
            cur = self.doc.read()
            new = copy.deepcopy(cur)
            out = fn(new)
            if out:
                self.doc.write(new, who, replaces=cur)
            return out

    def _set(self, rid: str, tid: str, st: dict) -> bool:
        def put(d):
            r = next((x for x in d.get("runs") or [] if isinstance(x, dict) and x.get("id") == rid), None)
            if r is None:
                return False
            r.setdefault("pipe", {})[tid] = st
            r["updatedAt"] = _now()
            return True
        return self._change(put)

    @staticmethod
    def _find(d: dict, rid: str, tid: str) -> tuple:
        r = next((x for x in d.get("runs") or [] if isinstance(x, dict) and x.get("id") == rid), None)
        t = next((x for x in d.get("tasks") or [] if isinstance(x, dict) and x.get("id") == tid), None)
        if r is None or t is None:
            raise HTTPException(404, say("그 런이나 작업이 없습니다.", "No such run or task."))
        return r, t

    # -- running --------------------------------------------------------------
    def why_not(self, d: dict, r: dict, t: dict) -> str:
        """'' when the task may run for this run now, else why not (the button's reason)."""
        if (r.get("pipe") or {}).get(t["id"], {}).get("state") == "running":
            return say("이미 돌고 있습니다.", "It is running already.")
        after = next((x for x in d.get("tasks") or [] if x.get("name") == t.get("after") or x.get("id") == t.get("after")), None)
        if t.get("after") and (after is None or (r.get("pipe") or {}).get(after["id"], {}).get("state") != "ok"):
            return say(f"먼저 '{t.get('after')}'이(가) 끝나야 합니다.", f"'{t.get('after')}' has to finish first.")
        p = paths(t, str(r.get("run") or ""))
        if not p["file"].is_file():
            return say(f"작업 파일이 없습니다: {p['file']}", f"No such task file: {p['file']}")
        if p["input"] and not glob.glob(str(p["input"])):
            return say(f"입력이 아직 없습니다: {p['input']}", f"No input yet: {p['input']}")
        return ""

    def start(self, rid: str, tid: str, who: str) -> dict:
        d = self.doc.read()
        r, t = self._find(d, rid, tid)
        no = self.why_not(d, r, t)
        if no:
            raise HTTPException(409, no)
        p = paths(t, str(r["run"]))
        for x in {p["dir"], p["output"].parent if p["output"] else p["dir"]}:
            require_reach(x, WHY)
        sh = f"cd {shlex.quote(str(p['dir']))} && {line(t, p['file'])}"
        log = self.log(rid, tid)
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("w") as f:
            f.write(f"$ RUN={r['run']} {sh}\n")
        proc = subprocess.Popen([SHELL, "-lc", sh], stdout=log.open("a"), stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, env={**os.environ, "RUN": str(r["run"])})
        _procs[(rid, tid)] = proc
        st = {"state": "running", "at": _now(), "by": who, "pid": proc.pid}
        self._set(rid, tid, st)
        threading.Thread(target=self._wait, args=(rid, tid, proc, st, p["output"]), daemon=True).start()
        return st

    def _wait(self, rid: str, tid: str, proc, st: dict, out: Path | None) -> None:
        rc = proc.wait()
        _procs.pop((rid, tid), None)
        got = found(out)
        ok = rc == 0 and (got or not out)
        self._set(rid, tid, {**{k: v for k, v in st.items() if k != "pid"}, "state": "ok" if ok else "failed",
                             "end": _now(), "exit": rc, "output": got})
        if ok:
            self._next(rid, tid)

    def _next(self, rid: str, tid: str) -> None:
        """The tasks that wait on this one and run by themselves."""
        d = self.doc.read()
        t = next((x for x in d.get("tasks") or [] if x.get("id") == tid), {})
        for n in d.get("tasks") or []:
            if n.get("auto") and n.get("after") in (t.get("name"), tid):
                try:
                    self.start(rid, n["id"], "runboard")
                except HTTPException:
                    pass                          # not ready (no input yet): its button says why

    def scan(self, rids: set | None = None) -> int:
        """Outputs made outside runboard (lilak_flow, by hand): a task whose output is there is done.
        A run that is going or went wrong here is left as it is."""
        def put(d):
            n = 0
            for r in d.get("runs") or []:
                if not isinstance(r, dict) or (rids and r.get("id") not in rids) or not r.get("run"):
                    continue
                for t in d.get("tasks") or []:
                    have = (r.get("pipe") or {}).get(t.get("id"), {})
                    if have.get("state") in ("running", "failed") or not t.get("output"):
                        continue
                    try:
                        got = found(paths(t, str(r["run"]))["output"])
                    except HTTPException:
                        continue
                    if got and have.get("output") != got:
                        r.setdefault("pipe", {})[t["id"]] = {"state": "ok", "found": True, "output": got,
                                                             "end": datetime.fromtimestamp(os.path.getmtime(got), timezone.utc)
                                                             .isoformat(timespec="seconds").replace("+00:00", "Z")}
                        n += 1
            return n
        return self._change(put) or 0

    def lost(self) -> None:
        """At start: a task this process did not start is not running any more."""
        def put(d):
            n = 0
            for r in d.get("runs") or []:
                for tid, st in ((r.get("pipe") or {}) if isinstance(r, dict) else {}).items():
                    if st.get("state") == "running" and (r.get("id"), tid) not in _procs:
                        st.update(state="failed", end=_now(), lost=True)
                        n += 1
            return n
        self._change(put)

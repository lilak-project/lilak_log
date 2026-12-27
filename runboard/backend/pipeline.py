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
    auto    run by itself as soon as `after` finished well (once per chain: a ring of autos stops)
    timeout minutes it may take; then it is stopped (empty: no limit)

    source  the sources whose runs it is for, a list ([]: none; one name, or 'none', as once stored); empty: every run

One more kind, `scope`, runs nothing: its one button opens the run's raw data (the files its `input`
matches) in the scope service. raw() says which files; the page hands them to scope.

A task runs in its own process group, so ■ (stop), a timeout and a restart reach its children.
The shell is a login shell because that is where ROOT's and LILAK's setup live on the hosts
(thisroot.sh in .zprofile / .bash_profile); a portal started by launchd or systemd has none.

At most `settings.max_runs` tasks run at once (5 unless set); one started past that waits its turn.

A run's state per task is kept on the run, `pipe: {task id: {state, at, end, exit, output}}`,
state running | ok | failed. Only a manager starts a task (it runs on this host), and only in
folders the portal approved for runboard (the account menu's Outside paths).
"""
import collections
import copy
import glob
import os
import re
import shlex
import signal
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException

from lilak_portal_auth import reach, require_reach, say

KINDS = ("lilak", "root", "python", "bash")
CAP = 5                                           # tasks at once, unless the settings say (ten filled a 3 GB host, 2026-12-22)
LILAK_PATH = Path(os.environ.get("LILAK_PATH") or Path.home() / "Research" / "lilak").expanduser()
SAFE = re.compile(r"[A-Za-z0-9_./+~-]+")         # a path that goes into a shell line and a C++ string
# How far a LILAK run is, in its log: "Execute Event 99 (100/2100)" (an input tree) or
# "New merged event! … event 100/2100" (raw CoBo files). A log without the total says nothing.
STEP = re.compile(r"(?:Execute Event \d+ \(|New merged event!.*? event )(\d+)/(\d+)")
GLOB = re.compile(r"[A-Za-z0-9_./+~*?\[\]-]+")    # an input or output: a path or a glob, never run
# Never handed to a task: the portal's keys and anything that looks like a secret (lilak_flow's run_env).
SECRET_RX = re.compile(r"^PORTAL_|KEY|SECRET|TOKEN|PASSWORD|PASSWD|CREDENTIAL", re.IGNORECASE)
DATA_ROOT = os.environ.get("PORTAL_DATA_ROOT") or ""
CONTENT_ROOT = os.environ.get("PORTAL_CONTENT_ROOT") or ""      # the projects, when they are kept elsewhere
SHELL = "/bin/zsh" if Path("/bin/zsh").exists() else "/bin/bash"
WHY = "runboard pipeline: a task's file, input and output"
_procs: dict = {}                                 # (run id, task id) -> Popen, while it runs


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def fill(text: str, run: str) -> str:
    """`{run}` and `{run:04d}` in a task's paths, as the run's number."""
    if not text:
        return ""
    n = number(run)
    out = re.sub(r"\{run(?::0(\d)d)?\}", lambda m: f"{n:0{m.group(1) or 0}d}", text)
    if "{" in out or "}" in out:
        raise HTTPException(400, say(f"경로의 {{}} 는 {{run}} 이나 {{run:04d}} 만 됩니다: {text}",
                                     f"Only {{run}} or {{run:04d}} may stand in braces: {text}"))
    return out


def fits(task: dict, run: dict) -> bool:
    """Is the task for this run's source? Run 10 of the DAQ and run 10 of nptool are two runs."""
    on = task.get("source")
    return on in (None, "") or (run.get("source") or "manual") in (on if isinstance(on, list) else [on])


def raw(task: dict, run: str) -> list:
    """The run's files a `scope` task opens: what its `input` matches (from its file's folder, else
    the LILAK folder), as real paths and only in folders the portal approved."""
    if not re.search(r"\d", str(run or "")):
        raise HTTPException(400, say("런 번호가 없습니다.", "The run has no number."))
    s = fill(str(task.get("input") or "").strip(), run)
    if not s or not GLOB.fullmatch(s) or ".." in s.split("/"):
        raise HTTPException(400, say(f"입력 경로가 올바르지 않습니다: {s!r}", f"Not a usable input path: {s!r}"))
    p = Path(s).expanduser()
    if not p.is_absolute():
        t = str(task.get("target") or "").strip()
        p = (paths(task, run)["dir"] if t else LILAK_PATH) / p
    hits = sorted({os.path.realpath(h) for h in glob.glob(str(p)) if os.path.isfile(h)})
    if not hits:
        raise HTTPException(404, say(f"이 런의 raw 파일이 없습니다: {p}", f"No raw files for this run: {p}"))
    no = sorted({os.path.dirname(h) for h in hits if not reach(os.path.dirname(h), WHY)})
    if no:
        raise HTTPException(409, say(f"포털이 이 폴더를 아직 승인하지 않았습니다: {', '.join(no)} — 매니저가 계정 메뉴의 '바깥 경로'에서 승인합니다.",
                                     f"The portal has not approved these folders yet: {', '.join(no)} — a manager approves them under Outside paths."))
    return hits


def number(run: str) -> int:
    """A run's number: its digits (what RUN and {run} are)."""
    return int(re.sub(r"\D", "", str(run))[:12] or 0)


def run_env(run: str) -> dict:
    """This process's environment without the secrets, and RUN."""
    return {**{k: v for k, v in os.environ.items() if not SECRET_RX.search(k)}, "RUN": run}


def _under(path, root: str) -> bool:
    real, top = os.path.realpath(path), os.path.realpath(root)
    return real == top or real.startswith(top.rstrip("/") + "/")


def paths(task: dict, run: str) -> dict:
    """The task's file, its folder, input and output for this run (absolute).
    The file is never under the portal's data root: anyone who may enter a project can put a
    file there (uploads), and the portal approves that root without asking."""
    f = fill(str(task.get("target") or "").strip(), run)
    if not f or not SAFE.fullmatch(f) or ".." in f.split("/"):
        raise HTTPException(400, say(f"작업 파일 경로가 올바르지 않습니다: {f!r}", f"Not a usable task file path: {f!r}"))
    p = Path(f).expanduser()
    if not p.is_absolute():
        p = LILAK_PATH / p
    if any(r and _under(p, r) for r in (DATA_ROOT, CONTENT_ROOT)):
        raise HTTPException(400, say(f"작업 파일은 포털 데이터 폴더 밖에 둡니다: {p}",
                                     f"A task's file lives outside the portal's data folder: {p}"))

    def at(s):
        s = fill(s or "", run)
        if not s:
            return None
        if not GLOB.fullmatch(s) or ".." in s.split("/"):
            raise HTTPException(400, say(f"입력·출력 경로가 올바르지 않습니다: {s!r}", f"Not a usable input or output path: {s!r}"))
        return p.parent / s
    return {"file": p, "dir": p.parent, "input": at(task.get("input")), "output": at(task.get("output"))}


def flow_id(task: dict, run: str) -> str:
    """The task's parameter file as lilak_flow names it (`lilak:<path in the LILAK folder>`)."""
    p = paths(task, run)["file"]
    if (task.get("kind") or "lilak") != "lilak" or p.suffix != ".mac":
        raise HTTPException(400, say("LILAK 파라미터 파일(.mac)이 아닙니다.", "Not a LILAK parameter file (.mac)."))
    if not p.is_file():
        raise HTTPException(404, say(f"작업 파일이 없습니다: {p}", f"No such task file: {p}"))
    real, top = Path(os.path.realpath(p)), Path(os.path.realpath(LILAK_PATH))
    if top not in real.parents:
        raise HTTPException(409, say(f"lilak flow는 LILAK 폴더({top}) 안의 파일만 엽니다: {real}",
                                     f"lilak flow opens files in the LILAK folder ({top}) only: {real}"))
    return f"lilak:{real.relative_to(top).as_posix()}"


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
    if not out or not reach(out.parent, WHY):
        return ""
    hits = [os.path.realpath(h) for h in glob.glob(str(out))]
    hits = sorted((h for h in hits if reach(os.path.dirname(h), WHY)), key=os.path.getmtime)
    return hits[-1] if hits else ""


def _ours(pid: int, mark: str) -> bool:
    """Is `pid` still this task (not a pid used again since)? `mark` is its file's path, which
    stays on the command line when the shell hands over to bash, python or root (exec) — worked
    out from the task, not read from the run (a run is anyone's to write). And it leads a session
    of its own, as everything start() spawns does."""
    try:
        if os.getsid(pid) != pid:
            return False
    except (OSError, ValueError):
        return False
    try:
        got = subprocess.run(["ps", "-ww", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return bool(mark) and mark in got


def _mark(d: dict, tid: str, run) -> str:
    """The file a task's process carries on its command line, from the task as it is now."""
    t = next((x for x in d.get("tasks") or [] if x.get("id") == tid), None)
    try:
        return str(paths(t, str(run))["file"]) if t and run is not None else ""
    except HTTPException:
        return ""


def cap(d: dict) -> int:
    """How many tasks may run at once (settings.max_runs, the settings tab)."""
    # ponytail: counted per board; two boards on one host each have their own.
    try:
        return max(1, int((d.get("settings") or {}).get("max_runs") or CAP))
    except (TypeError, ValueError):
        return CAP


def going(d: dict) -> int:
    return sum(isinstance(st, dict) and st.get("state") == "running"
               for r in d.get("runs") or [] if isinstance(r, dict) for st in (r.get("pipe") or {}).values())


def before(d: dict, t: dict) -> dict | None:
    """The task this one comes after."""
    return next((x for x in d.get("tasks") or [] if t.get("after") and t["after"] in (x.get("name"), x.get("id"))), None)


def _waits(d: dict, r: dict, t: dict) -> bool:
    """The task comes after another that has not ended well for this run yet."""
    after = before(d, t)
    return bool(t.get("after")) and (after is None or (r.get("pipe") or {}).get(after["id"], {}).get("state") != "ok")


def _kill(pid: int) -> None:
    """The task's whole process group (it was started in a session of its own)."""
    try:
        os.killpg(pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass


class Pipeline:
    def __init__(self, doc, data: Path):
        self.doc, self.logs = doc, data / "pipeline"
        self._start = threading.RLock()           # one start at a time: "already running" and cap() hold
        self._q = collections.deque()             # (run id, task id, who, chain): waiting for a place
        self._draining = False

    def log(self, rid: str, tid: str) -> Path:
        # no dots: ".." would climb out of logs/ and read any *.log in the data folder
        safe = lambda s: re.sub(r"[^\w-]", "_", s)  # noqa: E731
        return self.logs / safe(rid) / (safe(tid) + ".log")

    def progress(self) -> dict:
        """{run id: {task id: percent}} of the running tasks whose log says how many events there are in all."""
        out: dict = {}
        for r in self.doc.read().get("runs") or []:
            for tid, st in ((r.get("pipe") or {}) if isinstance(r, dict) else {}).items():
                if not isinstance(st, dict) or st.get("state") != "running":
                    continue
                try:
                    with self.log(str(r["id"]), tid).open("rb") as f:
                        f.seek(max(0, f.seek(0, 2) - 65536))
                        got = STEP.findall(f.read().decode(errors="replace"))
                except OSError:
                    continue
                if got and int(got[-1][1]) > 0:
                    out.setdefault(r["id"], {})[tid] = min(100, int(got[-1][0]) * 100 // int(got[-1][1]))
        return out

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

    def _set(self, rid: str, tid: str, st: dict | None) -> bool:
        """The run's state for a task; None takes it off (a run taken out of the queue that had none)."""
        def put(d):
            r = next((x for x in d.get("runs") or [] if isinstance(x, dict) and x.get("id") == rid), None)
            if r is None:
                return False
            if st is None:
                (r.get("pipe") or {}).pop(tid, None)
            else:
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
    def why_not(self, d: dict, r: dict, t: dict, queued: bool = False) -> str:
        """'' when the task may run for this run now, else why not (the button's reason)."""
        if not fits(t, r):
            return say("이 런의 소스에 붙은 작업이 아닙니다.", "This task is not for runs of this source.")
        st = (r.get("pipe") or {}).get(t["id"], {}).get("state")
        if st == "running":
            return say("이미 돌고 있습니다.", "It is running already.")
        if st == "queued" and not queued:
            return say("차례를 기다리고 있습니다.", "It is waiting its turn.")
        if _waits(d, r, t):
            return say(f"먼저 '{t.get('after')}'이(가) 끝나야 합니다.", f"'{t.get('after')}' has to finish first.")
        if not re.search(r"\d", str(r.get("run") or "")):   # else RUN=0 and {run} = 0: another run's files
            return say("런 번호가 없습니다.", "The run has no number.")
        p = paths(t, str(r.get("run") or ""))
        if not p["file"].is_file():
            return say(f"작업 파일이 없습니다: {p['file']}", f"No such task file: {p['file']}")
        # Every folder asked at once, so the portal's Outside paths holds all of them to approve together.
        want = dict.fromkeys([p["dir"], p["output"].parent if p["output"] else p["dir"], *([p["input"].parent] if p["input"] else [])])
        no = [str(x) for x in want if not reach(x, WHY)]
        if no:
            return say(f"포털이 이 폴더를 아직 승인하지 않았습니다: {', '.join(no)} — 매니저가 계정 메뉴의 '바깥 경로'에서 승인합니다.",
                       f"The portal has not approved these folders yet: {', '.join(no)} — a manager approves them under Outside paths.")
        if p["input"] and not glob.glob(str(p["input"])):
            return say(f"입력이 아직 없습니다: {p['input']}", f"No input yet: {p['input']}")
        return ""

    def start(self, rid: str, tid: str, who: str, chain: frozenset = frozenset(), queued: bool = False) -> dict:
        with self._start:
            d = self.doc.read()
            r, t = self._find(d, rid, tid)
            if t.get("kind") == "scope":
                raise HTTPException(400, say("이 작업은 돌리는 것이 아니라 scope로 엽니다.", "This task opens in scope; there is nothing to run."))
            no = self.why_not(d, r, t, queued)
            if no:
                # Refused: the run shows ✗ with why (and its log says so), not "never ran" — as a
                # refused turn in the queue does. One running or waiting, or waiting on the task
                # before it (it follows that one by itself), or not this source's, is left as it is.
                if ((r.get("pipe") or {}).get(tid) or {}).get("state") not in ("running", "queued") and fits(t, r) and not _waits(d, r, t):
                    log = self.log(rid, tid)
                    log.parent.mkdir(parents=True, exist_ok=True)
                    log.write_text(f"(not started) {no}\n")
                    self._set(rid, tid, {"state": "failed", "at": _now(), "end": _now(), "by": who, "why": no})
                raise HTTPException(409, no)
            if not queued and going(d) >= cap(d):     # full: it waits its turn, and starts by itself
                return self._put(rid, tid, who, (r.get("pipe") or {}).get(tid) or {}, chain)
            p = paths(t, str(r["run"]))
            for x in {p["dir"], p["output"].parent if p["output"] else p["dir"]}:
                require_reach(x, WHY)
            run = str(number(r["run"]))
            sh = f"cd {shlex.quote(str(p['dir']))} && {line(t, p['file'])}"
            log = self.log(rid, tid)
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open("w") as f:
                f.write(f"$ RUN={run} {sh}\n")
            proc = subprocess.Popen([SHELL, "-lc", sh], stdout=log.open("a"), stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, env=run_env(run), start_new_session=True)
            _procs[(rid, tid)] = proc
            st = {"state": "running", "at": _now(), "by": who, "pid": proc.pid, "mark": str(p["file"])}
            self._set(rid, tid, st)
        try:
            limit = float(t.get("timeout") or 0) * 60 or None
        except (TypeError, ValueError):
            limit = None
        threading.Thread(target=self._wait, args=(rid, tid, proc, st, p["output"], limit, chain | {tid}),
                         daemon=True).start()
        return st

    def _wait(self, rid: str, tid: str, proc, st: dict, out: Path | None, limit, chain) -> None:
        late = False
        try:
            rc = proc.wait(timeout=limit)
        except subprocess.TimeoutExpired:
            late = True
            _kill(proc.pid)
            rc = proc.wait()
        _procs.pop((rid, tid), None)
        self._done(rid, tid, st, out, rc, **({"timeout": True} if late else {}))
        if self._ok(rid, tid):
            self._next(rid, tid, chain)

    def _ok(self, rid: str, tid: str) -> bool:
        r = next((x for x in self.doc.read().get("runs") or [] if isinstance(x, dict) and x.get("id") == rid), {})
        return ((r.get("pipe") or {}).get(tid) or {}).get("state") == "ok"

    def _done(self, rid: str, tid: str, st: dict, out: Path | None, rc, **more) -> None:
        got = found(out)
        r = next((x for x in self.doc.read().get("runs") or [] if isinstance(x, dict) and x.get("id") == rid), {})
        by = ((r.get("pipe") or {}).get(tid) or {}).get("stopping")
        ok = rc == 0 and not more and not by and (got or not out)
        self._set(rid, tid, {**{k: v for k, v in st.items() if k not in ("pid", "mark")}, **more,
                             **({"stopped": by} if by else {}),
                             "state": "ok" if ok else "failed", "end": _now(), "exit": rc, "output": got})

    def queue(self, rids: list, tid: str, who: str) -> dict:
        """The picked runs, as many at a time as cap() says. A run already waiting or running is
        left as it is; the state it had is kept (`prev`)."""
        n = 0
        with self._start:
            d = self.doc.read()
            for rid in dict.fromkeys(str(x) for x in rids):
                try:
                    r, t = self._find(d, rid, tid)
                except HTTPException:
                    continue
                if t.get("kind") == "scope" or not fits(t, r):
                    continue
                st = (r.get("pipe") or {}).get(tid) or {}
                if st.get("state") in ("running", "queued"):
                    continue
                self._put(rid, tid, who, st)
                n += 1
        return {"queued": n}

    def _put(self, rid: str, tid: str, who: str, had: dict, chain: frozenset = frozenset()) -> dict:
        """Into the queue (under _start); the thread that empties it runs while there is something in it."""
        st = {"state": "queued", "at": _now(), "by": who, "prev": had or None}
        self._q.append((rid, tid, who, chain))
        self._set(rid, tid, st)
        if not self._draining:
            self._draining = True
            threading.Thread(target=self._drain, daemon=True).start()
        return st

    def _ready(self) -> tuple | None:
        """The first in the queue that may start now: there is room, and the task it comes after is
        not itself waiting or running for that run."""
        d = self.doc.read()
        busy = going(d)
        if busy >= cap(d):
            return None
        for job in self._q:
            try:
                r, t = self._find(d, job[0], job[1])
            except HTTPException:
                return job                           # gone meanwhile: start() says so
            b = before(d, t)
            if not b or ((r.get("pipe") or {}).get(b["id"]) or {}).get("state") not in ("running", "queued"):
                return job
        return None if busy else self._q[0]          # all wait on each other: the first is refused, saying why

    def _drain(self) -> None:
        try:
            while True:
                with self._start:                    # picked and started in one go: no press takes the place between
                    if not self._q:
                        self._draining = False       # in the same lock _put() looks at it under
                        return
                    job = self._ready()
                    if job:
                        self._q.remove(job)
                        self._go(*job)
                if not job:
                    time.sleep(1)
        except Exception:                            # never left marked as draining: the next _put() starts one again
            with self._start:
                self._draining = False
            raise

    def _go(self, rid: str, tid: str, who: str, chain: frozenset) -> None:
        try:
            self.start(rid, tid, who, chain, queued=True)
        except Exception as e:                       # not ready after all, or could not start: said on the run, the next one goes
            why = str(e.detail) if isinstance(e, HTTPException) else f"{type(e).__name__}: {e}"
            try:
                self._set(rid, tid, {"state": "failed", "at": _now(), "end": _now(), "by": who, "why": why})
            except Exception:
                pass

    def stop(self, rid: str, tid: str, who: str) -> dict:
        """■: the task's process group is ended; its state then becomes failed, saying so.
        A run waiting its turn is taken out of the queue and has the state it had before."""
        with self._start:
            d = self.doc.read()
            r, _t = self._find(d, rid, tid)
            st = (r.get("pipe") or {}).get(tid) or {}
            if st.get("state") == "queued":
                for x in [x for x in self._q if x[:2] == (rid, tid)]:
                    self._q.remove(x)
                self._set(rid, tid, st.get("prev") or None)
                return {"stopped": True}
            if st.get("state") != "running":
                raise HTTPException(409, say("돌고 있지 않습니다.", "It is not running."))
            proc = _procs.get((rid, tid))
            pid = proc.pid if proc else st.get("pid")
            if not proc and not (pid and _ours(pid, _mark(d, tid, r.get("run")))):
                self._set(rid, tid, {**st, "state": "failed", "end": _now(), "lost": True})
                return {"stopped": False}
            self._set(rid, tid, {**st, "stopping": who})
            _kill(pid)
        return {"stopped": True}

    def _next(self, rid: str, tid: str, chain: frozenset = frozenset()) -> None:
        """The tasks that wait on this one and run by themselves — each once in a chain,
        so two autos that wait on each other do not go round for ever."""
        d = self.doc.read()
        t = next((x for x in d.get("tasks") or [] if x.get("id") == tid), {})
        r = next((x for x in d.get("runs") or [] if isinstance(x, dict) and x.get("id") == rid), {})
        for n in d.get("tasks") or []:
            if (n.get("auto") and n.get("after") in (t.get("name"), tid) and n.get("id") not in chain
                    and n.get("kind") != "scope" and fits(n, r)):
                try:
                    self.start(rid, n["id"], "runboard", chain)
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
                    if (have.get("state") in ("running", "failed") or not t.get("output")
                            or t.get("kind") == "scope" or not fits(t, r)):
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
        """At start: a task left running by the runboard before this one. Still going (its
        shell is there, a session of its own outlives us): watched until it ends, then judged
        by its output. Gone: failed, `lost`."""
        keep = []
        def put(d):
            n = 0
            for r in d.get("runs") or []:
                pipe = (r.get("pipe") or {}) if isinstance(r, dict) else {}
                for tid, st in list(pipe.items()):
                    if st.get("state") == "queued":     # the queue went with the old process
                        if st.get("prev"):
                            pipe[tid] = st["prev"]
                        else:
                            del pipe[tid]
                        n += 1
                        continue
                    if st.get("state") != "running" or (r.get("id"), tid) in _procs:
                        continue
                    mark = _mark(d, tid, r.get("run"))
                    if st.get("pid") and _ours(st["pid"], mark):
                        keep.append((r.get("id"), tid, {**st, "mark": mark}, r.get("run")))
                        continue
                    st.update(state="failed", end=_now(), lost=True)
                    n += 1
            return n
        self._change(put)
        for rid, tid, st, run in keep:
            threading.Thread(target=self._adopt, args=(rid, tid, st, run), daemon=True).start()

    def _adopt(self, rid: str, tid: str, st: dict, run) -> None:
        while _ours(st["pid"], st.get("mark") or ""):
            time.sleep(5)
        d = self.doc.read()
        t = next((x for x in d.get("tasks") or [] if x.get("id") == tid), None)
        try:
            out = paths(t, str(run))["output"] if t else None
        except HTTPException:
            out = None
        got = found(out)
        self._set(rid, tid, {**{k: v for k, v in st.items() if k not in ("pid", "mark")},
                             "state": "ok" if got else "failed", "end": _now(), "output": got, "adopted": True})

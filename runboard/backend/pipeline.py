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
    server  the server it runs on, by name (server_name()); empty: whichever the board is open on
    on_end  start by itself when a run ends (daq.stopped), for runs that ended after this was set; needs `server`
    on      "k8s": a LILAK file as a Kubernetes job of `cpu` and `memory` (lilak flow's jobrun/lilak_k8s.py)

    source  the sources whose runs it is for, a list ([]: none; one name, or 'none', as once stored); empty: every run

One more kind, `scope`, runs nothing: its one button opens the run's raw data (the files its `input`
matches) in the scope service. raw() says which files; the page hands them to scope.

A task runs in its own process group, so ■ (stop), a timeout and a restart reach its children.
The shell is a login shell because that is where ROOT's and LILAK's setup live on the hosts
(thisroot.sh in .zprofile / .bash_profile); a portal started by launchd or systemd has none.

At most `settings.max_runs` tasks run at once (5 unless set), and `settings.max_k8s` Kubernetes jobs; one
started past that waits its turn.

The board may be on two servers, its document synced both ways. A state says which server it is of (`server`),
and a server touches only its own.

A press on the other server's task is asked of that server through the same sync: pipe["ask:<task>"] = {do: run |
stop, by, at, from, to}, beside the state so that neither overwrites the other. The server it is `to` takes it off
and runs it as a press of its own, only when a manager there said it takes presses from that server (.accept.json,
a dot file: not synced, so the other server cannot say it for itself). Else it answers with `no`: why.

A run's state per task is kept on the run, `pipe: {task id: {state, at, end, exit, output}}`,
state running | ok | failed. Only a manager starts a task (it runs on this host), and only in
folders the portal approved for runboard (the account menu's Outside paths).
"""
import collections
import copy
import glob
import json
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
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
# Or an rsync's (--info=progress2): "  1,234,567  45%  110.00MB/s    0:00:10".
STEP = re.compile(r"(?:Execute Event \d+ \(|New merged event!.*? event )(\d+)/(\d+)|^[ \t]*[\d.,]+[KMGT]?[ \t]+(\d{1,3})%[ \t]+\S+/s", re.M)
GLOB = re.compile(r"[A-Za-z0-9_./+~*?\[\]-]+")    # an input or output: a path or a glob, never run
# Never handed to a task: the portal's keys and anything that looks like a secret (lilak_flow's run_env).
SECRET_RX = re.compile(r"^PORTAL_|KEY|SECRET|TOKEN|PASSWORD|PASSWD|CREDENTIAL", re.IGNORECASE)
DATA_ROOT = os.environ.get("PORTAL_DATA_ROOT") or ""
CONTENT_ROOT = os.environ.get("PORTAL_CONTENT_ROOT") or ""      # the projects, when they are kept elsewhere
SHELL = "/bin/zsh" if Path("/bin/zsh").exists() else "/bin/bash"
WHY = "runboard pipeline: a task's file, input and output"
# A lilak task may run as a Kubernetes job instead (task.on = "k8s"), only where the server sets LILAK_K8S_NAMESPACE:
# lilak flow's own runner makes the job and follows it, its log on stdout. SIGINT deletes the job; SIGTERM (a
# portal restart) leaves it going, and --attach finds it again.
K8S_RUNNER = Path(__file__).resolve().parents[3] / "lilak_analysis" / "lilak_flow" / "jobrun" / "lilak_k8s.py"
K8S_NS = os.environ.get("LILAK_K8S_NAMESPACE", "")
K8S_JOB = re.compile(r"^\[k8s\] (?:job|attached to job) ([a-z0-9-]+) in ", re.M)
K8S_END = re.compile(r"^\[k8s\] end (-?\d+)$", re.M)
CPU, MEMORY = re.compile(r"\d{1,3}(\.\d{1,3})?|\d{1,6}m"), re.compile(r"\d{1,6}(Mi|Gi)")
K8S_TRIES, K8S_WAIT = 5, 3                        # a follower that died is started again so often, after so many seconds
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


def server_name(data: Path) -> str:
    """This server, as a task's `server` names it: said by the environment, else its host name as it was the
    first time (kept in the project's .server: a container's or a laptop's changes; a dot file is not synced)."""
    said = (os.environ.get("RUNBOARD_SERVER") or os.environ.get("PORTAL_HOSTNAME") or "").strip()
    if said:
        return said
    f = data / ".server"
    try:
        got = f.read_text(encoding="utf-8").strip()
    except OSError:
        got = ""
    if not got:
        got = socket.gethostname().split(".")[0] or "server"
        data.mkdir(parents=True, exist_ok=True)
        f.write_text(got + "\n", encoding="utf-8")
    return got


def k8s_ok() -> bool:
    return bool(K8S_NS and shutil.which("kubectl") and K8S_RUNNER.is_file())


def on_k8s(task: dict) -> bool:
    return task.get("on") == "k8s" and (task.get("kind") or "lilak") == "lilak"


def _tail(log: Path, n: int = 65536) -> str:
    try:
        with log.open("rb") as f:
            f.seek(max(0, f.seek(0, 2) - n))
            return f.read().decode(errors="replace")
    except OSError:
        return ""


def k8s_job(log: Path) -> str:
    """The job's name, from the top of the log ('' before there is one)."""
    try:
        with log.open("rb") as f:
            m = K8S_JOB.search(f.read(65536).decode(errors="replace"))
    except OSError:
        return ""
    return m.group(1) if m else ""


def k8s_end(log: Path) -> int | None:
    """The job's exit code once it is over, else None."""
    m = K8S_END.findall(_tail(log, 4000))
    return int(m[-1]) if m else None


def k8s_cmd(task: dict, p: dict, run: str, user: str) -> list:
    """`user`: the username of who pressed ▶, from their login; none when nobody did (kubeboard shows a job's
    log and command line to that person, so nothing else may ever stand there)."""
    notes = {"user": user, "program": "LILAK", "input": p["input"], "output": p["output"], "job": task["id"]}
    return [sys.executable, str(K8S_RUNNER), str(p["file"]), "run", "--env", f"RUN={run}",
            "--cpu", str(task.get("cpu") or "1"), "--memory", str(task.get("memory") or "4Gi"),
            "--label", "lilak/from=runboard", *[x for k, v in notes.items() if v for x in ("--note", f"lilak/{k}={v}")]]


def _k8s_ours(pid, tid: str, log: Path) -> bool:
    """Is `pid` still the follower of this task's job (as it was started, or attached again)?"""
    job = k8s_job(log)
    return bool(pid) and _ours(pid, K8S_RUNNER.name) and (_ours(pid, f"lilak/job={tid}") or bool(job) and _ours(pid, f"--attach {job}"))


def _k8s_interrupt(pid: int, log: Path) -> None:
    """SIGINT to the follower: it deletes the job. Not before it has said the job's name: one being made
    just then would be left without anyone to delete it."""
    for _ in range(100):
        if k8s_job(log):
            time.sleep(0.3)                       # it sets its handler right after that line
            break
        time.sleep(0.1)
    try:
        os.killpg(pid, signal.SIGINT)
    except (ProcessLookupError, PermissionError):
        pass


def _k8s_delete(job: str) -> None:
    """The job itself, when nobody follows it any more."""
    try:
        subprocess.run(["kubectl", "-n", K8S_NS, "delete", "job", job, "--wait=false"], capture_output=True, timeout=30, env=run_env(""))
    except (OSError, subprocess.SubprocessError):
        pass


def _when(s) -> datetime | None:
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).astimezone()
    except ValueError:
        return None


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


def cap(d: dict, k8s: bool = False) -> int:
    """How many tasks may run at once on a server (settings.max_runs, the settings tab); as Kubernetes
    jobs, which do not run on it, max_k8s."""
    # ponytail: counted per board; two boards on one host each have their own.
    try:
        return max(1, int((d.get("settings") or {}).get("max_k8s" if k8s else "max_runs") or CAP))
    except (TypeError, ValueError):
        return CAP


def before(d: dict, t: dict) -> dict | None:
    """The task this one comes after."""
    return next((x for x in d.get("tasks") or [] if t.get("after") and t["after"] in (x.get("name"), x.get("id"))), None)


def _waits(d: dict, r: dict, t: dict) -> bool:
    """The task comes after another that has not ended well for this run yet."""
    after = before(d, t)
    return bool(t.get("after")) and (after is None or (r.get("pipe") or {}).get(after["id"], {}).get("state") != "ok")


ASK = "ask:"
ASK_S = 600     # an ask older than this is not run: the sync was down, and whoever pressed is no longer waiting for it


def asks(pipe) -> dict:
    """{task id: the ask} waiting for an answer."""
    return {k[len(ASK):]: a for k, a in (pipe or {}).items() if k.startswith(ASK) and isinstance(a, dict) and not a.get("no")}


def _limit(t: dict) -> float | None:
    """The task's time limit, in seconds."""
    try:
        return float(t.get("timeout") or 0) * 60 or None
    except (TypeError, ValueError):
        return None


def _kill(pid: int) -> None:
    """The task's whole process group (it was started in a session of its own)."""
    try:
        os.killpg(pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass


class Pipeline:
    """The board may be on two servers, synced both ways. Each runs, counts, stops, scans and judges only
    what is its own (other()); of the other's it has the state, as the sync brings it."""
    def __init__(self, doc, data: Path, here: str = ""):
        self.doc, self.logs = doc, data / "pipeline"
        self.here = here or server_name(data)
        self.takes = data / ".accept.json"        # [server]: whose presses are run here, not synced
        self.since = data / ".on_end.json"        # {task: when it was set to start by itself}, not synced
        self._following: set = set()              # (run id, task id): Kubernetes jobs a thread here looks after
        self._start = threading.RLock()           # one start at a time: "already running" and cap() hold
        self._q = collections.deque()             # (run id, task id, who, chain, user): waiting for a place
        self._draining = False

    def other(self, task: dict | None, st: dict | None = None) -> str:
        """The other server's name when the task runs there ('' when it is this one's, or anyone's). `st`:
        where that state is from, which says it itself."""
        at = (st or {}).get("server") or (task or {}).get("server") or ""
        return at if at != self.here else ""

    def going(self, d: dict, k8s: bool = False) -> int:
        """How many run here now."""
        tasks = {t.get("id"): t for t in d.get("tasks") or [] if isinstance(t, dict)}
        return sum(isinstance(st, dict) and st.get("state") == "running" and (st.get("on") == "k8s") == k8s and not self.other(tasks.get(tid), st)
                   for r in d.get("runs") or [] if isinstance(r, dict) for tid, st in (r.get("pipe") or {}).items())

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
                got = STEP.findall(_tail(self.log(str(r["id"]), tid)).replace("\r", "\n"))   # rsync writes its line over with \r
                if got:
                    n, of, pct = got[-1]
                    if pct or int(of) > 0:
                        out.setdefault(r["id"], {})[tid] = min(100, int(pct) if pct else int(n) * 100 // int(of))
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
        """The run's state for a task, saying it is this server's; None takes it off (a run taken out of
        the queue that had none)."""
        def put(d):
            r = next((x for x in d.get("runs") or [] if isinstance(x, dict) and x.get("id") == rid), None)
            if r is None:
                return False
            if st is None:
                (r.get("pipe") or {}).pop(tid, None)
            else:
                r.setdefault("pipe", {})[tid] = {"server": self.here, **st}
            if ((r.get("pipe") or {}).get(ASK + tid) or {}).get("no"):      # an old refusal
                del r["pipe"][ASK + tid]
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
        if self.other(t):
            return self._there(self.other(t))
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
        if on_k8s(t):
            if not k8s_ok():
                return say("이 서버에서는 쿠버네티스로 돌릴 수 없습니다.", "This server cannot run it on Kubernetes.")
            if p["file"].suffix != ".mac":
                return say("쿠버네티스로는 .mac 파일만 돌립니다.", "Only a .mac file runs on Kubernetes.")
            if not CPU.fullmatch(str(t.get("cpu") or "1")) or not MEMORY.fullmatch(str(t.get("memory") or "4Gi")):
                return say("CPU는 1이나 500m, 메모리는 4Gi나 512Mi처럼 씁니다.", "CPU is like 1 or 500m, memory like 4Gi or 512Mi.")
        # Every folder asked at once, so the portal's Outside paths holds all of them to approve together.
        want = dict.fromkeys([p["dir"], p["output"].parent if p["output"] else p["dir"], *([p["input"].parent] if p["input"] else [])])
        no = [str(x) for x in want if not reach(x, WHY)]
        if no:
            return say(f"포털이 이 폴더를 아직 승인하지 않았습니다: {', '.join(no)} — 매니저가 계정 메뉴의 '바깥 경로'에서 승인합니다.",
                       f"The portal has not approved these folders yet: {', '.join(no)} — a manager approves them under Outside paths.")
        if p["input"] and not glob.glob(str(p["input"])):
            return say(f"입력이 아직 없습니다: {p['input']}", f"No input yet: {p['input']}")
        return ""

    @staticmethod
    def _there(server: str) -> str:
        return say(f"이 작업은 {server} 서버에서 돕니다. 그 서버의 런보드에서 돌리고 멈춥니다.",
                   f"This task runs on {server}: it is started and stopped on that server's runboard.")

    def start(self, rid: str, tid: str, who: str, chain: frozenset = frozenset(), queued: bool = False, user: str = "") -> dict:
        """`who` is written on the run (an address, or "runboard" for one that starts by itself); `user`, the
        presser's username, goes on a Kubernetes job (k8s_cmd), through the queue too, and is kept nowhere else."""
        with self._start:
            d = self.doc.read()
            r, t = self._find(d, rid, tid)
            if t.get("kind") == "scope":
                raise HTTPException(400, say("이 작업은 돌리는 것이 아니라 scope로 엽니다.", "This task opens in scope; there is nothing to run."))
            no = self.why_not(d, r, t, queued)
            if no:
                # Refused: the run shows ✗ with why (and its log says so), not "never ran" — as a
                # refused turn in the queue does. One running or waiting, or waiting on the task
                # before it (it follows that one by itself), or not this source's or this server's, is left as it is.
                if (((r.get("pipe") or {}).get(tid) or {}).get("state") not in ("running", "queued") and fits(t, r)
                        and not self.other(t) and not _waits(d, r, t)):
                    log = self.log(rid, tid)
                    log.parent.mkdir(parents=True, exist_ok=True)
                    log.write_text(f"(not started) {no}\n")
                    self._set(rid, tid, {"state": "failed", "at": _now(), "end": _now(), "by": who, "why": no})
                raise HTTPException(409, no)
            k8s = on_k8s(t)
            if not queued and self.going(d, k8s) >= cap(d, k8s):     # full: it waits its turn, and starts by itself
                return self._put(rid, tid, who, (r.get("pipe") or {}).get(tid) or {}, chain, user)
            p = paths(t, str(r["run"]))
            for x in {p["dir"], p["output"].parent if p["output"] else p["dir"]}:
                require_reach(x, WHY)
            run = str(number(r["run"]))
            sh = shlex.join(k8s_cmd(t, p, run, user)) if k8s else f"cd {shlex.quote(str(p['dir']))} && {line(t, p['file'])}"
            log = self.log(rid, tid)
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open("w") as f:
                f.write(f"$ RUN={run} {sh}\n")
            # RUN_LIVE: the DAQ is still writing this run, for a task that has to know (jobrun/pull_run.sh).
            env = {**run_env(run), "RUN_LIVE": "1" if (r.get("daq") or {}).get("live") else ""}
            proc = subprocess.Popen(k8s_cmd(t, p, run, user) if k8s else [SHELL, "-lc", sh], stdout=log.open("a"), stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, env=env, start_new_session=True)
            _procs[(rid, tid)] = proc
            st = {"state": "running", "at": _now(), "by": who, "pid": proc.pid, "mark": str(p["file"]), **({"on": "k8s"} if k8s else {})}
            if k8s:
                self._following.add((rid, tid))
            self._set(rid, tid, st)
        limit = _limit(t)
        if k8s:
            threading.Thread(target=self._follow, args=(rid, tid, st, p["output"], limit, chain | {tid}, proc), daemon=True).start()
            return st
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

    def _follow(self, rid: str, tid: str, st: dict, out: Path | None, limit, chain, proc=None) -> None:
        """A Kubernetes job to its end, which its log says ("[k8s] end N"). Its follower gone before that (a
        restart of the portal ends it, not the job; so `proc` None: the one before us had it): followed
        again by the job's name. Stopped or over its time with nobody following: the job is deleted here."""
        log, late, tries, pid = self.log(rid, tid), False, 0, st.get("pid")
        began, more = _when(st.get("at")), {}
        stopping = lambda: self._state(rid, tid).get("stopping")  # noqa: E731
        try:
            while True:
                if proc.poll() is None if proc else _k8s_ours(pid, tid, log):
                    if limit and not late and began and time.time() - began.timestamp() > limit:
                        late = True
                        _k8s_interrupt(pid, log)
                    time.sleep(0.5)
                    continue
                rc, job = k8s_end(log), k8s_job(log)
                if rc is not None:
                    break
                if not job:                       # refused before there was a job: the log says why
                    rc = (proc.returncode if proc else 0) or 1
                    break
                if tries or proc:
                    time.sleep(K8S_WAIT)
                if late or stopping():
                    _k8s_delete(job)
                    rc = 130
                    break
                if tries >= K8S_TRIES:
                    rc, more = 1, {"why": say(f"쿠버네티스 잡 {job}을(를) 더 따라가지 못합니다. 잡은 아직 돌고 있을 수 있습니다.",
                                              f"Lost sight of the Kubernetes job {job}; it may still be running.")}
                    break
                tries += 1
                with self._start, log.open("a") as f:      # stop() is not in between
                    if stopping():
                        continue
                    proc = subprocess.Popen([sys.executable, str(K8S_RUNNER), "--attach", job], stdout=f, stderr=subprocess.STDOUT,
                                            stdin=subprocess.DEVNULL, env=run_env(""), start_new_session=True)
                    pid, st = proc.pid, {**st, "pid": proc.pid}
                    _procs[(rid, tid)] = proc
                    self._set(rid, tid, st)
            job = k8s_job(log)
            self._done(rid, tid, {**st, **({"job": job} if job else {})}, out, rc, **more, **({"timeout": True} if late else {}))
        finally:
            _procs.pop((rid, tid), None)
            self._following.discard((rid, tid))
        if self._ok(rid, tid):
            self._next(rid, tid, chain)

    def _state(self, rid: str, tid: str) -> dict:
        r = next((x for x in self.doc.read().get("runs") or [] if isinstance(x, dict) and x.get("id") == rid), {})
        return (r.get("pipe") or {}).get(tid) or {}

    def _ok(self, rid: str, tid: str) -> bool:
        return self._state(rid, tid).get("state") == "ok"

    def _done(self, rid: str, tid: str, st: dict, out: Path | None, rc, **more) -> None:
        got = found(out)
        by = self._state(rid, tid).get("stopping")
        ok = rc == 0 and not more and not by and (got or not out)
        self._set(rid, tid, {**{k: v for k, v in st.items() if k not in ("pid", "mark")}, **more,
                             **({"stopped": by} if by else {}),
                             "state": "ok" if ok else "failed", "end": _now(), "exit": rc, "output": got})

    def queue(self, rids: list, tid: str, who: str, user: str = "") -> dict:
        """The picked runs, as many at a time as cap() says. A run already waiting or running is
        left as it is; the state it had is kept (`prev`)."""
        n = 0
        with self._start:
            d = self.doc.read()
            there = self.other(next((t for t in d.get("tasks") or [] if isinstance(t, dict) and t.get("id") == tid), None))
            if there:
                raise HTTPException(409, self._there(there))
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
                self._put(rid, tid, who, st, user=user)
                n += 1
        return {"queued": n}

    def _put(self, rid: str, tid: str, who: str, had: dict, chain: frozenset = frozenset(), user: str = "") -> dict:
        """Into the queue (under _start); the thread that empties it runs while there is something in it."""
        st = {"state": "queued", "at": _now(), "by": who, "prev": had or None}
        self._q.append((rid, tid, who, chain, user))
        self._set(rid, tid, st)
        if not self._draining:
            self._draining = True
            threading.Thread(target=self._drain, daemon=True).start()
        return st

    def _ready(self) -> tuple | None:
        """The first in the queue that may start now: there is room (here, or among the Kubernetes jobs),
        and the task it comes after is not itself waiting or running for that run."""
        d = self.doc.read()
        busy = [self.going(d, k) for k in (False, True)]
        full = [busy[k] >= cap(d, bool(k)) for k in (0, 1)]
        waits = any(busy)
        for job in self._q:
            try:
                r, t = self._find(d, job[0], job[1])
            except HTTPException:
                return job                           # gone meanwhile: start() says so
            if full[on_k8s(t)]:
                continue
            b = before(d, t)
            bst = b and (r.get("pipe") or {}).get(b["id"]) or {}
            if bst.get("state") not in ("running", "queued"):
                return job
            waits = waits or bool(self.other(b, bst))    # it goes on, on the other server
        return None if waits else self._q[0]          # all wait on each other: the first is refused, saying why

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

    def _go(self, rid: str, tid: str, who: str, chain: frozenset, user: str) -> None:
        try:
            self.start(rid, tid, who, chain, queued=True, user=user)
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
            r, t = self._find(d, rid, tid)
            st = (r.get("pipe") or {}).get(tid) or {}
            if st.get("state") in ("running", "queued") and self.other(t, st):
                raise HTTPException(409, self._there(self.other(t, st)))
            if st.get("state") == "queued":
                for x in [x for x in self._q if x[:2] == (rid, tid)]:
                    self._q.remove(x)
                self._set(rid, tid, st.get("prev") or None)
                return {"stopped": True}
            if st.get("state") != "running":
                raise HTTPException(409, say("돌고 있지 않습니다.", "It is not running."))
            proc = _procs.get((rid, tid))
            pid = proc.pid if proc else st.get("pid")
            if st.get("on") == "k8s":
                log = self.log(rid, tid)
                if (rid, tid) not in self._following:    # nobody has it: the job is ended all the same
                    job = k8s_job(log)
                    if job and k8s_end(log) is None:
                        _k8s_delete(job)
                    self._set(rid, tid, {**st, "state": "failed", "end": _now(), "lost": True})
                    return {"stopped": bool(job)}
                self._set(rid, tid, {**st, "stopping": who})     # _follow() ends it
                if proc and proc.poll() is None or not proc and _k8s_ours(pid, tid, log):
                    threading.Thread(target=_k8s_interrupt, args=(pid, log), daemon=True).start()
                return {"stopped": True}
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
        A run that is going or went wrong here is left as it is, and so is what the other server runs or found."""
        def put(d):
            n = 0
            for r in d.get("runs") or []:
                if not isinstance(r, dict) or (rids and r.get("id") not in rids) or not r.get("run"):
                    continue
                for t in d.get("tasks") or []:
                    have = (r.get("pipe") or {}).get(t.get("id"), {})
                    if (have.get("state") in ("running", "failed", "queued") or not t.get("output")
                            or t.get("kind") == "scope" or not fits(t, r) or self.other(t) or self.other(t, have)):
                        continue
                    try:
                        got = found(paths(t, str(r["run"]))["output"])
                    except HTTPException:
                        continue
                    if got and have.get("output") != got:
                        r.setdefault("pipe", {})[t["id"]] = {"server": self.here, "state": "ok", "found": True, "output": got,
                                                             "end": datetime.fromtimestamp(os.path.getmtime(got), timezone.utc)
                                                             .isoformat(timespec="seconds").replace("+00:00", "Z")}
                        n += 1
            return n
        return self._change(put) or 0

    # -- a press on the other server's task ------------------------------------
    def accepts(self) -> list:
        """The servers whose presses are run here."""
        try:
            got = json.loads(self.takes.read_text())
            return [s for s in got if isinstance(s, str)] if isinstance(got, list) else []
        except (OSError, ValueError):
            return []

    def others(self) -> list:
        """The other servers this board knows of: named by a task, a state or an ask."""
        d = self.doc.read()
        got = {t.get("server") for t in d.get("tasks") or [] if isinstance(t, dict)}
        for r in d.get("runs") or []:
            for st in ((r.get("pipe") or {}) if isinstance(r, dict) else {}).values():
                got |= {st.get("server"), st.get("from")} if isinstance(st, dict) else set()
        return sorted(s for s in got if s and isinstance(s, str) and s != self.here)

    def accept(self, server: str, on: bool) -> list:
        if on and server not in self.others():
            raise HTTPException(400, say("그런 서버가 이 런보드에 없습니다.", "This board knows no such server."))
        got = sorted({*self.accepts(), server} if on else {*self.accepts()} - {server})
        self.takes.parent.mkdir(parents=True, exist_ok=True)
        self.takes.write_text(json.dumps(got))
        return got

    def ask(self, do: str, rids: list, tid: str, who: str) -> dict | None:
        """`do` (run, stop) asked of the server the task is on; None when that is this one, and the press is its own."""
        no = []
        def put(d):
            n = 0
            for rid in dict.fromkeys(str(x) for x in rids):
                try:
                    r, t = self._find(d, rid, tid)
                except HTTPException as e:
                    no.append(e)
                    continue
                pipe = r.get("pipe") or {}
                st, had = pipe.get(tid) or {}, pipe.get(ASK + tid) or {}
                live, waiting = st.get("state") in ("running", "queued"), bool(had) and not had.get("no")
                if do == "stop" and waiting and had.get("do") == "run":      # not answered yet: taken back
                    del pipe[ASK + tid]
                    r["updatedAt"] = _now()
                    n += 1
                    continue
                b = before(d, t)
                if waiting or live != (do == "stop"):
                    why = say("이미 요청했거나 상태가 바뀌었습니다.", "It is asked already, or its state has changed.")
                elif do == "run" and (t.get("kind") == "scope" or not fits(t, r)):
                    why = say("이 런의 소스에 붙은 작업이 아닙니다.", "This task is not for runs of this source.")
                elif do == "run" and _waits(d, r, t) and not (b and (b["id"] in asks(pipe) or (pipe.get(b["id"]) or {}).get("state") in ("running", "queued"))):
                    why = say(f"먼저 '{t.get('after')}'이(가) 끝나야 합니다.", f"'{t.get('after')}' has to finish first.")
                else:
                    r.setdefault("pipe", {})[ASK + tid] = {"do": do, "by": who, "at": _now(), "from": self.here, "to": self.other(t, st if live else None)}
                    r["updatedAt"] = _now()
                    n += 1
                    continue
                no.append(HTTPException(409, why))
            return n
        with self._start:
            d = self.doc.read()
            t = next((x for x in d.get("tasks") or [] if isinstance(x, dict) and x.get("id") == tid), None)
            r = next((x for x in d.get("runs") or [] if isinstance(x, dict) and rids and x.get("id") == str(rids[0])), {}) if do == "stop" else {}
            pipe = r.get("pipe") or {}
            if not self.other(t, pipe.get(tid)) and tid not in asks(pipe):
                return None
            n = self._change(put)
        if not n and no and len(rids) == 1:
            raise no[0]
        return {"asked": n or 0, "server": self.other(t)}

    def _answer(self, rid: str, tid: str, no: str = "") -> None:
        """The ask is taken off; or, not run, says why (until the next press, or until the task runs)."""
        def put(d):
            r = next((x for x in d.get("runs") or [] if isinstance(x, dict) and x.get("id") == rid), None)
            pipe = (r or {}).get("pipe") or {}
            if ASK + tid not in pipe:
                return False
            if no:
                pipe[ASK + tid] = {**pipe[ASK + tid], "no": no}
            else:
                del pipe[ASK + tid]
            r["updatedAt"] = _now()
            return True
        self._change(put)

    def asked(self) -> None:
        """What the other server asks of this one, done as a press here or refused; and what this one asked
        and got no answer to, given up. Who pressed there is written on the run, but no username goes on a
        Kubernetes job (k8s_cmd): the same name may be somebody else's here."""
        with self._start:                              # a task and the one after it, asked at once, are queued in one go
            d = self.doc.read()
            for r in d.get("runs") or []:
                for tid, a in asks(r.get("pipe") if isinstance(r, dict) else None).items():
                    at = _when(a.get("at"))
                    age = abs(time.time() - at.timestamp()) if at else ASK_S * 9
                    if a.get("to") == self.here:
                        t = next((x for x in d.get("tasks") or [] if isinstance(x, dict) and x.get("id") == tid), None)
                        if a.get("from") not in self.accepts():
                            no = say(f"{self.here}이(가) 아직 {a.get('from')}에서 누른 것을 받지 않습니다. {self.here} 런보드의 설정에서 매니저가 켭니다.",
                                     f"{self.here} does not take presses from {a.get('from')} yet: a manager turns it on in the settings of {self.here}'s runboard.")
                        elif age > ASK_S:
                            no = say("요청이 너무 늦게 닿아 돌리지 않았습니다. 다시 누르세요.", "The request arrived too late and was not run. Press again.")
                        elif t is None or a.get("do") == "run" and self.other(t):
                            no = say("그 작업은 이제 이 서버의 것이 아닙니다.", "That task is not this server's any more.")
                        else:
                            no = ""
                        self._answer(r["id"], tid, no)     # off before it is run: never run twice
                        if no:
                            continue
                        who = f"{a.get('by') or '?'} ({a.get('from')})"
                        try:
                            if a.get("do") == "stop":
                                self.stop(r["id"], tid, who)
                            elif a.get("do") == "run":
                                self.queue([r["id"]], tid, who)
                        except HTTPException:
                            pass                           # over, or running, meanwhile: its state says so
                    elif a.get("from") == self.here and age > ASK_S + 60:
                        self._answer(r["id"], tid, say(f"{a.get('to')}에서 답이 없습니다. 동기화나 그 서버의 런보드를 확인하세요.",
                                                       f"No answer from {a.get('to')}: look at the sync, or that server's runboard."))

    def ended(self) -> None:
        """The tasks set to start by themselves when a run ends (`on_end`; the DAQ says it: daq.stopped, not
        live), into the queue: for runs that ended after it was set, and have no state for the task yet.
        Only a task that names this server: on a board that is on two, both would start one that names none."""
        d = self.doc.read()
        on = {t["id"]: t for t in d.get("tasks") or [] if isinstance(t, dict) and t.get("on_end") and t.get("server") == self.here and t.get("kind") != "scope"}
        try:
            had = json.loads(self.since.read_text())
        except (OSError, ValueError):
            had = {}
        since = {tid: had.get(tid) or _now() for tid in on}
        if since != had:
            self.since.parent.mkdir(parents=True, exist_ok=True)
            self.since.write_text(json.dumps(since))
        for tid, t in on.items():
            due = []
            for r in d.get("runs") or []:
                daq = (r.get("daq") if isinstance(r, dict) else None) or {}
                end = _when(daq.get("stopped")) if daq.get("stopped") and not daq.get("live") else None
                if end and end > _when(since[tid]) and tid not in (r.get("pipe") or {}) and fits(t, r) and not _waits(d, r, t):
                    due.append((end, r["id"]))
            if due:
                self.queue([rid for _, rid in sorted(due)], tid, "runboard")

    def lost(self) -> None:
        """At start: a task left running by the runboard before this one (not the other server's, whose
        state came by the sync). Still going (its shell is there, a session of its own outlives us):
        watched until it ends, then judged by its output. A Kubernetes job: followed again. Gone: failed, `lost`."""
        keep, jobs = [], []
        def put(d):
            n = 0
            tasks = {t.get("id"): t for t in d.get("tasks") or [] if isinstance(t, dict)}
            for r in d.get("runs") or []:
                pipe = (r.get("pipe") or {}) if isinstance(r, dict) else {}
                for tid, st in list(pipe.items()):
                    if self.other(tasks.get(tid), st):
                        continue
                    if st.get("state") == "queued":     # the queue went with the old process
                        if st.get("prev"):
                            pipe[tid] = st["prev"]
                        else:
                            del pipe[tid]
                        n += 1
                        continue
                    if st.get("state") != "running" or (r.get("id"), tid) in _procs:
                        continue
                    if st.get("on") == "k8s" and (k8s_job(self.log(r["id"], tid)) or _k8s_ours(st.get("pid"), tid, self.log(r["id"], tid))):
                        jobs.append((r["id"], tid, dict(st), tasks.get(tid) or {}, r.get("run")))
                        continue
                    mark = _mark(d, tid, r.get("run"))
                    if st.get("pid") and _ours(st["pid"], mark):
                        keep.append((r.get("id"), tid, {**st, "mark": mark}, r.get("run")))
                        continue
                    st.update(server=self.here, state="failed", end=_now(), lost=True)
                    n += 1
            return n
        self._change(put)
        for rid, tid, st, run in keep:
            threading.Thread(target=self._adopt, args=(rid, tid, st, run), daemon=True).start()
        for rid, tid, st, t, run in jobs:
            try:
                out = paths(t, str(run))["output"] if t else None
            except HTTPException:
                out = None
            self._following.add((rid, tid))
            threading.Thread(target=self._follow, args=(rid, tid, {**st, "adopted": True}, out, _limit(t), frozenset({tid})), daemon=True).start()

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

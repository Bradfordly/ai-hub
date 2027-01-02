"""Deterministic job state machine, locking, events.jsonl, ledger.tsv, and cost.json."""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from . import RefusalError
from .config import FactoryConfig

STAGES = (
    "intake",
    "needs-info",
    "design",
    "spec",
    "build",
    "gate",
    "review",
    "triage",
    "decide",
    "merge",
    "ready",
    "needs-human",
    "done",
    "rejected",
)

TERMINAL_STAGES = frozenset({"done", "rejected"})
ACTIVE_STAGES = frozenset({"intake", "spec", "build", "gate", "review", "triage", "decide", "merge"})
WAITING_STAGES = frozenset({"needs-info", "design", "ready", "needs-human"})

# Explicit deterministic transition table.
MOVES: dict[str, set[str]] = {
    "intake": {"spec", "needs-info", "design", "needs-human", "rejected"},
    "needs-info": {"intake", "rejected"},
    "design": {"spec", "intake", "needs-human", "rejected"},
    "spec": {"build", "needs-human", "rejected"},
    "build": {"gate", "needs-human", "done", "rejected"},
    "gate": {"review", "build", "needs-human", "rejected"},
    "review": {"decide", "build", "needs-human", "rejected"},
    "triage": {"build", "merge", "ready", "needs-human", "done", "rejected"},
    "decide": {"merge", "ready", "needs-human", "done", "rejected"},
    "merge": {"done", "ready", "triage", "build", "needs-human", "rejected"},
    "ready": {"done", "triage", "build", "needs-human", "rejected"},
    "needs-human": {"done", "build", "intake", "spec", "decide", "merge", "rejected"},
    "done": set(),
    "rejected": set(),
}

LEDGER_HEADER = (
    "time\tjob\tround\tevent\tsubject\tresult\tsource\thead\tmodel\tversions\tnote\n"
)


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def atomic_write_json(path: Path, data: Any) -> None:
    atomic_write_text(path, json.dumps(data, indent=2, sort_keys=True) + "\n")


@contextlib.contextmanager
def factory_lock(jobs_dir: Path, *, blocking: bool = False) -> Iterator[None]:
    """Acquire an exclusive flock over `.factory/jobs/.lock` to prevent overlapping runs."""
    parent = jobs_dir.parent
    if parent.is_symlink():
        raise RefusalError(f"refusing to lock through symlinked directory: {parent}")
    if jobs_dir.is_symlink():
        raise RefusalError(f"refusing to lock symlinked jobs directory: {jobs_dir}")
    parent.mkdir(parents=True, exist_ok=True)
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        parent_fd = os.open(parent, dir_flags)
    except OSError as exc:
        raise RefusalError(f"refusing to open jobs parent directory {parent}: {exc}") from exc
    try:
        try:
            os.mkdir(jobs_dir.name, dir_fd=parent_fd)
        except FileExistsError:
            pass
        try:
            dir_fd = os.open(jobs_dir.name, dir_flags, dir_fd=parent_fd)
        except OSError as exc:
            raise RefusalError(f"refusing to open jobs directory {jobs_dir}: {exc}") from exc
    finally:
        with contextlib.suppress(OSError):
            os.close(parent_fd)

    lock_flags = os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW
    try:
        try:
            lock_fd = os.open(".lock", lock_flags, 0o600, dir_fd=dir_fd)
        except OSError as exc:
            raise RefusalError(f"refusing to open lock file in {jobs_dir}: {exc}") from exc
    finally:
        with contextlib.suppress(OSError):
            os.close(dir_fd)

    try:
        fh = os.fdopen(lock_fd, "r+", encoding="utf-8")
    except Exception:
        with contextlib.suppress(OSError):
            os.close(lock_fd)
        raise

    flags = fcntl.LOCK_EX if blocking else (fcntl.LOCK_EX | fcntl.LOCK_NB)
    lock_path = jobs_dir / ".lock"
    try:
        try:
            fcntl.flock(fh.fileno(), flags)
        except BlockingIOError as exc:
            raise RefusalError(
                f"another factory run holds {lock_path}; wait for it to finish before starting a new run"
            ) from exc
        fh.seek(0)
        fh.truncate()
        fh.write(f"pid={os.getpid()} acquired_at={utc_now()}\n")
        fh.flush()
        yield
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        fh.close()


def slugify(text: str, max_len: int = 38) -> str:
    s = "".join(ch.lower() if ch.isalnum() else "-" for ch in text)
    parts = [p for p in s.split("-") if p]
    return "-".join(parts)[:max_len].strip("-") or "job"


class JobStore:
    """Persistent state, event stream, cost tracker, and outcome ledger for one repo."""

    def __init__(self, cfg: FactoryConfig) -> None:
        self.cfg = cfg
        self.jobs_dir = cfg.jobs_dir
        self.ledger_path = self.jobs_dir / "ledger.tsv"
        self.repo_events_path = self.jobs_dir / "events.jsonl"

    def job_dir(self, issue: int) -> Path:
        return self.jobs_dir / str(issue)

    def state_path(self, issue: int) -> Path:
        return self.job_dir(issue) / "state.json"

    def round_dir(self, issue: int, round_num: int) -> Path:
        return self.job_dir(issue) / f"round-{round_num}"

    def exists(self, issue: int) -> bool:
        return self.state_path(issue).is_file() or (self.job_dir(issue) / "stage").is_file()

    def list_issue_numbers(self) -> list[int]:
        if not self.jobs_dir.is_dir():
            return []
        nums: list[int] = []
        for entry in self.jobs_dir.iterdir():
            if entry.is_dir() and entry.name.isdigit():
                nums.append(int(entry.name))
        return sorted(nums)

    def load_job(self, issue: int) -> dict[str, Any]:
        """Load canonical state.json, seamlessly importing legacy v1 plain-text job folders."""
        sp = self.state_path(issue)
        if sp.is_file():
            return json.loads(sp.read_text(encoding="utf-8"))
        jdir = self.job_dir(issue)
        stage_file = jdir / "stage"
        if not stage_file.is_file():
            raise RefusalError(f"no factory job found for issue #{issue}")

        # Backward-compatible read of legacy v1 plain-text job folders.
        def _read(name: str, default: str = "") -> str:
            p = jdir / name
            return p.read_text(encoding="utf-8").strip() if p.is_file() else default

        pr_raw = _read("pr")
        round_raw = _read("round", "0")
        branch = _read("branch")
        worktree = str(self.cfg.root.parent / f"{self.cfg.root.name}-factory-{issue}")
        state: dict[str, Any] = {
            "issue": issue,
            "title": _read("title", f"Issue #{issue}"),
            "author": _read("author", ""),
            "branch": branch,
            "worktree": worktree,
            "stage": _read("stage", "intake"),
            "round": int(round_raw) if round_raw.isdigit() else 0,
            "pr": int(pr_raw) if pr_raw.isdigit() else None,
            "head_sha": _read("head") or None,
            "risk": None,
            "surfaces": [],
            "security_asked": (jdir / "security-asked").is_file(),
            "design_pr": int(_read("design-pr")) if _read("design-pr").isdigit() else None,
            "is_retro": False,
            "active_agent": None,
            "created_at": utc_now(),
            "updated_at": utc_now(),
            "legacy_imported": True,
        }
        return state

    def save_job(self, state: dict[str, Any]) -> None:
        state["updated_at"] = utc_now()
        issue = int(state["issue"])
        atomic_write_json(self.state_path(issue), state)

    def create_job(
        self,
        issue: int,
        title: str,
        author: str,
        issue_md: str,
        *,
        is_retro: bool = False,
    ) -> dict[str, Any]:
        if self.exists(issue):
            raise RefusalError(f"job #{issue} already exists")
        branch = f"factory/{issue}-{slugify(title)}"
        worktree = str(self.cfg.root.parent / f"{self.cfg.root.name}-factory-{issue}")
        now = utc_now()
        state: dict[str, Any] = {
            "issue": issue,
            "title": title,
            "author": author,
            "branch": branch,
            "worktree": worktree,
            "stage": "intake",
            "round": 0,
            "pr": None,
            "head_sha": None,
            "risk": None,
            "surfaces": [],
            "security_asked": False,
            "design_pr": None,
            "is_retro": is_retro,
            "active_agent": None,
            "created_at": now,
            "updated_at": now,
        }
        jdir = self.job_dir(issue)
        jdir.mkdir(parents=True, exist_ok=True)
        atomic_write_text(jdir / "issue.md", issue_md)
        self.save_job(state)
        self.emit_event(issue, "job_created", stage="intake", title=title, author=author)
        self.append_ledger(issue, 0, "create", f"issue#{issue}", "intake", "factory", note=title)
        return state

    def can_move(self, current: str, target: str) -> bool:
        return target in MOVES.get(current, set())

    def move_stage(
        self,
        issue: int,
        target: str,
        *,
        source: str = "factory",
        model: str = "",
        note: str = "",
        increment_round: bool = False,
    ) -> dict[str, Any]:
        state = self.load_job(issue)
        current = state["stage"]
        if target not in STAGES:
            raise RefusalError(f"unknown stage: {target}")
        if not self.can_move(current, target):
            raise RefusalError(f"illegal move for job #{issue}: {current} -> {target}")
        if target == "build" and (increment_round or current in ("spec", "gate", "review", "triage", "merge", "ready", "needs-human")):
            next_round = int(state.get("round", 0)) + 1
            if next_round > self.cfg.max_rounds and current in ("gate", "review"):
                raise RefusalError(
                    f"job #{issue} reached max_rounds ({self.cfg.max_rounds}); escalate to needs-human instead"
                )
            state["round"] = next_round
            self.round_dir(issue, next_round).mkdir(parents=True, exist_ok=True)
        state["stage"] = target
        state["active_agent"] = None
        self.save_job(state)
        self.emit_event(
            issue,
            "stage_moved",
            from_stage=current,
            to_stage=target,
            round=state["round"],
            note=note,
        )
        self.append_ledger(
            issue,
            int(state["round"]),
            "move",
            f"{current}->{target}",
            target,
            source,
            head=state.get("head_sha") or "",
            model=model,
            note=note,
        )
        return state

    def set_active_agent(
        self,
        issue: int,
        agent_name: str | None,
        *,
        model: str = "",
        status: str = "working",
        detail: str = "",
    ) -> None:
        if not self.exists(issue):
            return
        state = self.load_job(issue)
        state["active_agent"] = (
            {"name": agent_name, "model": model, "status": status, "updated_at": utc_now()}
            if agent_name
            else None
        )
        self.save_job(state)
        self.emit_event(
            issue,
            "agent_status",
            agent=agent_name,
            model=model,
            status=status,
            stage=state["stage"],
            round=state["round"],
            detail=detail,
        )

    def emit_event(self, issue: int, event_type: str, **payload: Any) -> None:
        record = {
            "ts": utc_now(),
            "repo": self.cfg.root.name,
            "issue": issue,
            "type": event_type,
            **payload,
        }
        line = json.dumps(record, sort_keys=True) + "\n"
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        with open(self.repo_events_path, "a", encoding="utf-8") as fh:
            fh.write(line)
        jdir = self.job_dir(issue)
        jdir.mkdir(parents=True, exist_ok=True)
        with open(jdir / "events.jsonl", "a", encoding="utf-8") as fh:
            fh.write(line)

    def read_events(self, *, issue: int | None = None, limit: int = 100) -> list[dict[str, Any]]:
        path = (self.job_dir(issue) / "events.jsonl") if issue is not None else self.repo_events_path
        if not path.is_file():
            return []
        lines = path.read_text(encoding="utf-8").splitlines()
        out: list[dict[str, Any]] = []
        for ln in lines[-limit:]:
            ln = ln.strip()
            if not ln:
                continue
            with contextlib.suppress(json.JSONDecodeError):
                out.append(json.loads(ln))
        return out

    # --- Outcome ledger (.factory/jobs/ledger.tsv) -----------------------------------

    def _ensure_ledger(self) -> None:
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        if not self.ledger_path.is_file():
            atomic_write_text(self.ledger_path, LEDGER_HEADER)

    def append_ledger(
        self,
        issue: int,
        round_num: int,
        event: str,
        subject: str,
        result: str,
        source: str,
        *,
        head: str = "",
        model: str = "",
        versions: str = "factory=2.0.0",
        note: str = "",
    ) -> None:
        self._ensure_ledger()
        clean = lambda s: str(s).replace("\t", " ").replace("\r", " ").replace("\n", " ").strip()
        row = "\t".join(
            [
                utc_now(),
                str(issue),
                str(round_num),
                clean(event),
                clean(subject),
                clean(result),
                clean(source),
                clean(head),
                clean(model),
                clean(versions),
                clean(note),
            ]
        )
        with open(self.ledger_path, "a", encoding="utf-8") as fh:
            fh.write(row + "\n")

    def read_ledger(self, issue: int | None = None) -> list[dict[str, str]]:
        if not self.ledger_path.is_file():
            return []
        lines = self.ledger_path.read_text(encoding="utf-8").splitlines()
        if len(lines) <= 1:
            return []
        headers = lines[0].split("\t")
        rows: list[dict[str, str]] = []
        for ln in lines[1:]:
            if not ln.strip():
                continue
            cols = ln.split("\t")
            row = {h: (cols[i] if i < len(cols) else "") for i, h in enumerate(headers)}
            if issue is None or row.get("job") == str(issue):
                rows.append(row)
        return rows

    def record_finding(
        self,
        issue: int,
        round_num: int,
        lens: str,
        finding_idx: int,
        severity: str,
        location: str,
        summary: str,
        *,
        head: str = "",
        model: str = "",
    ) -> str:
        fid = f"r{round_num}-{lens}-{finding_idx}"
        self.append_ledger(
            issue,
            round_num,
            "finding",
            fid,
            severity,
            lens,
            head=head,
            model=model,
            note=f"{location}: {summary}",
        )
        return fid

    def list_findings(self, issue: int) -> list[dict[str, str]]:
        rows = self.read_ledger(issue)
        labels: dict[str, dict[str, str]] = {}
        findings: list[dict[str, str]] = []
        for r in rows:
            if r.get("event") == "label":
                labels[r["subject"]] = r
        for r in rows:
            if r.get("event") == "finding":
                lbl = labels.get(r["subject"])
                findings.append(
                    {
                        "id": r["subject"],
                        "round": r["round"],
                        "lens": r["source"],
                        "severity": r["result"],
                        "note": r["note"],
                        "label": lbl["result"] if lbl else "unproven",
                        "label_source": lbl["source"] if lbl else "",
                        "label_evidence": lbl["note"] if lbl else "",
                    }
                )
        return findings

    def label_finding(
        self,
        issue: int,
        finding_id: str,
        verdict: str,
        source: str,
        evidence: str,
    ) -> None:
        if verdict not in ("upheld", "overturned"):
            raise RefusalError(f"finding label must be upheld or overturned (got {verdict!r})")
        if source not in ("owner", "commit", "review", "ci"):
            raise RefusalError(f"finding label source must be owner, commit, review, or ci (got {source!r})")
        if not evidence.strip():
            raise RefusalError("finding label requires non-empty evidence")
        known = {f["id"] for f in self.list_findings(issue)}
        if finding_id not in known:
            raise RefusalError(f"unknown finding id {finding_id!r} for job #{issue}")
        state = self.load_job(issue)
        self.append_ledger(
            issue,
            int(state.get("round", 0)),
            "label",
            finding_id,
            verdict,
            source,
            head=state.get("head_sha") or "",
            note=evidence,
        )
        self.emit_event(issue, "finding_labeled", finding_id=finding_id, verdict=verdict, source=source)

    def record_outcome(self, issue: int, outcome: str, ref: str, why: str) -> None:
        if outcome not in ("merged", "reverted", "corrected", "closed"):
            raise RefusalError(f"invalid outcome: {outcome!r}")
        state = self.load_job(issue)
        self.append_ledger(
            issue,
            int(state.get("round", 0)),
            "outcome",
            ref,
            outcome,
            "owner" if outcome in ("reverted", "corrected") else "factory",
            head=state.get("head_sha") or "",
            note=why,
        )
        self.emit_event(issue, "job_outcome", outcome=outcome, ref=ref, why=why)

    # --- Token & cost tracking (cost.json) -------------------------------------------

    def load_cost(self, issue: int) -> dict[str, Any]:
        p = self.job_dir(issue) / "cost.json"
        if p.is_file():
            return json.loads(p.read_text(encoding="utf-8"))
        return {
            "issue": issue,
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_read_tokens": 0,
            "total_tokens": 0,
            "agents_used": 0,
            "elapsed_seconds": 0.0,
            "by_stage": {},
        }

    def record_cost(
        self,
        issue: int,
        stage: str,
        tokens: dict[str, Any],
        *,
        agents_delta: int = 1,
        elapsed_delta: float = 0.0,
    ) -> dict[str, Any]:
        cost = self.load_cost(issue)
        inp = int(tokens.get("input_tokens", 0))
        out = int(tokens.get("output_tokens", 0))
        cache = int(tokens.get("cache_read_tokens", 0))
        total = int(tokens.get("total_tokens", inp + out + cache))
        cost["input_tokens"] += inp
        cost["output_tokens"] += out
        cost["cache_read_tokens"] += cache
        cost["total_tokens"] += total
        cost["agents_used"] += int(agents_delta)
        cost["elapsed_seconds"] = round(float(cost.get("elapsed_seconds", 0.0)) + float(elapsed_delta), 2)
        st = cost.setdefault("by_stage", {}).setdefault(
            stage, {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0, "total_tokens": 0, "runs": 0}
        )
        st["input_tokens"] += inp
        st["output_tokens"] += out
        st["cache_read_tokens"] += cache
        st["total_tokens"] += total
        st["runs"] += 1
        atomic_write_json(self.job_dir(issue) / "cost.json", cost)
        return cost

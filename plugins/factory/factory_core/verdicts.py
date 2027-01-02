"""Strict JSON schemas, verdict evaluators, and human-readable Markdown renderers.

Canonical truth lives in JSON files (never parsed back out of Markdown via regex).
"""

from __future__ import annotations

import re
from typing import Any

from . import RefusalError
from .github import format_issue_link, format_pr_link

SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")

# ---------------------------------------------------------------------------
# Strict JSON schemas shared by Antigravity `run_workflow` finish() and tests
# ---------------------------------------------------------------------------

INTAKE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["decision", "risk", "surfaces", "request", "kind", "scope", "out_of_scope", "why"],
    "properties": {
        "decision": {"type": "string", "enum": ["ACCEPT", "NEEDS-INFO", "NEEDS-DESIGN", "REJECT"]},
        "risk": {"type": "string", "enum": ["low", "medium", "high"]},
        "surfaces": {
            "type": "array",
            "items": {"type": "string", "enum": ["none", "ui", "security"]},
        },
        "request": {"type": "string"},
        "kind": {"type": "string", "enum": ["bug", "enhancement"]},
        "scope": {"type": "array", "items": {"type": "string"}},
        "out_of_scope": {"type": "array", "items": {"type": "string"}},
        "why": {"type": "string"},
        "questions": {"type": "array", "items": {"type": "string"}},
    },
}

DESIGN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["outcome", "decision_title", "summary"],
    "properties": {
        "outcome": {"type": "string", "enum": ["adr", "no-adr", "question"]},
        "adr_path": {"type": ["string", "null"]},
        "decision_title": {"type": "string"},
        "summary": {"type": "string"},
        "open_questions": {"type": "array", "items": {"type": "string"}},
    },
}

SPEC_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["title", "summary", "criteria", "out_of_scope", "assumptions", "builder_notes"],
    "properties": {
        "title": {"type": "string"},
        "summary": {"type": "string"},
        "criteria": {
            "type": "array",
            "minItems": 1,
            "maxItems": 7,
            "items": {
                "type": "object",
                "required": ["outcome", "seam", "check"],
                "properties": {
                    "outcome": {"type": "string"},
                    "seam": {"type": "string"},
                    "check": {"type": "string"},
                },
            },
        },
        "out_of_scope": {"type": "array", "items": {"type": "string"}},
        "assumptions": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["text", "product_decision"],
                "properties": {
                    "text": {"type": "string"},
                    "product_decision": {"type": "boolean"},
                },
            },
        },
        "builder_notes": {"type": "array", "items": {"type": "string"}},
    },
}

BUILD_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["status", "summary"],
    "properties": {
        "status": {"type": "string", "enum": ["done", "blocked"]},
        "pr_number": {"type": ["integer", "null"]},
        "head_sha": {"type": ["string", "null"]},
        "summary": {"type": "string"},
        "decisions": {"type": "array", "items": {"type": "string"}},
        "blocker_question": {"type": ["string", "null"]},
        "blocker_options": {"type": "array", "items": {"type": "string"}},
        "blocker_recommendation": {"type": ["string", "null"]},
    },
}

CODE_REVIEW_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["verdict", "correctness_summary", "standards_summary", "spec_summary", "findings"],
    "properties": {
        "verdict": {"type": "string", "enum": ["LGTM", "CHANGES_REQUESTED"]},
        "correctness_summary": {"type": "string"},
        "standards_summary": {"type": "string"},
        "spec_summary": {"type": "string"},
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["severity", "location", "problem", "scenario", "fix"],
                "properties": {
                    "severity": {"type": "string", "enum": ["blocker", "should-fix", "nit"]},
                    "location": {"type": "string"},
                    "problem": {"type": "string"},
                    "scenario": {"type": "string"},
                    "fix": {"type": "string"},
                },
            },
        },
        "security_review_needed": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["location", "concern"],
                "properties": {
                    "location": {"type": "string"},
                    "concern": {"type": "string"},
                },
            },
        },
    },
}

SECURITY_REVIEW_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["verdict", "scanners_ran", "scanners_unavailable", "findings"],
    "properties": {
        "verdict": {"type": "string", "enum": ["NO_FINDINGS", "FINDINGS"]},
        "scanners_ran": {"type": "array", "items": {"type": "string"}},
        "scanners_unavailable": {"type": "array", "items": {"type": "string"}},
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["severity", "cwe", "location", "problem", "exploit", "fix"],
                "properties": {
                    "severity": {"type": "string", "enum": ["critical", "high", "medium", "low"]},
                    "cwe": {"type": "string"},
                    "location": {"type": "string"},
                    "problem": {"type": "string"},
                    "exploit": {"type": "string"},
                    "fix": {"type": "string"},
                },
            },
        },
    },
}

UI_REVIEW_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["verdict", "checked_flows", "console_errors", "findings"],
    "properties": {
        "verdict": {"type": "string", "enum": ["UI PASS", "UI FAIL"]},
        "checked_flows": {"type": "array", "items": {"type": "string"}},
        "console_errors": {"type": "array", "items": {"type": "string"}},
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["severity", "surface", "problem", "fix"],
                "properties": {
                    "severity": {"type": "string", "enum": ["ui-blocker", "ui-should-fix", "nit"]},
                    "surface": {"type": "string"},
                    "problem": {"type": "string"},
                    "fix": {"type": "string"},
                },
            },
        },
    },
}

TRIAGE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["decisions"],
    "properties": {
        "decisions": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["comment_id", "action", "message"],
                "properties": {
                    "comment_id": {"type": "string"},
                    "action": {"type": "string", "enum": ["FIX", "RESOLVE", "ASK"]},
                    "message": {"type": "string"},
                },
            },
        },
    },
}

APPROVER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["decision", "triggers", "fit_summary"],
    "properties": {
        "decision": {"type": "string", "enum": ["APPROVE", "ESCALATE"]},
        "triggers": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["area", "file"],
                "properties": {
                    "area": {"type": "string"},
                    "file": {"type": "string"},
                },
            },
        },
        "risk_override": {"type": ["string", "null"], "enum": ["low", "medium", "high", None]},
        "fit_summary": {"type": "array", "items": {"type": "string"}},
        "notes": {"type": ["string", "null"]},
        "question": {"type": ["string", "null"]},
        "options": {"type": "array", "items": {"type": "string"}},
        "recommendation": {"type": ["string", "null"]},
    },
}

RETRO_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["proposed_learnings", "summary"],
    "properties": {
        "summary": {"type": "string"},
        "proposed_learnings": {
            "type": "array",
            "maxItems": 3,
            "items": {
                "type": "object",
                "required": [
                    "rule",
                    "evidence_issue",
                    "evidence_pr",
                    "evidence_sha",
                    "evidence_summary",
                    "target_file",
                ],
                "properties": {
                    "rule": {"type": "string"},
                    "evidence_issue": {"type": "integer"},
                    "evidence_pr": {"type": "integer"},
                    "evidence_sha": {"type": "string"},
                    "evidence_summary": {"type": "string"},
                    "target_file": {"type": "string", "enum": [".factory/learnings.md"]},
                },
            },
        },
    },
}


# ---------------------------------------------------------------------------
# Strict validators (exact enum matching; zero hedged strings allowed)
# ---------------------------------------------------------------------------


def validate_intake(data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise RefusalError("intake verdict must be a JSON object")
    decision = data.get("decision")
    if decision not in ("ACCEPT", "NEEDS-INFO", "NEEDS-DESIGN", "REJECT"):
        raise RefusalError(f"invalid intake decision: {decision!r}")
    risk = data.get("risk")
    if risk not in ("low", "medium", "high"):
        raise RefusalError(f"invalid intake risk: {risk!r}")
    raw_surfaces = data.get("surfaces")
    if not isinstance(raw_surfaces, list):
        raise RefusalError("intake surfaces must be a list")
    normalized_surfaces: list[str] = []
    for s in raw_surfaces:
        if s not in ("none", "ui", "security"):
            raise RefusalError(f"invalid intake surface: {s!r}")
        if s != "none" and s not in normalized_surfaces:
            normalized_surfaces.append(s)
    kind = data.get("kind", "enhancement")
    if kind not in ("bug", "enhancement"):
        raise RefusalError(f"invalid intake kind: {kind!r}")
    if decision == "NEEDS-INFO" and not data.get("questions"):
        raise RefusalError("NEEDS-INFO intake must include at least one question")
    cleaned = dict(data)
    cleaned["surfaces"] = normalized_surfaces
    cleaned["kind"] = kind
    return cleaned


def validate_spec(data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise RefusalError("spec must be a JSON object")
    criteria = data.get("criteria")
    if not isinstance(criteria, list) or not (1 <= len(criteria) <= 7):
        raise RefusalError("spec must include between 1 and 7 acceptance criteria")
    for idx, c in enumerate(criteria, start=1):
        if not isinstance(c, dict) or not c.get("outcome") or not c.get("check"):
            raise RefusalError(f"spec criterion #{idx} must have non-empty outcome and check")
    return data


def validate_code_review(data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise RefusalError("code review verdict must be a JSON object")
    verdict = data.get("verdict")
    if verdict not in ("LGTM", "CHANGES_REQUESTED"):
        raise RefusalError(f"invalid code review verdict: {verdict!r}")
    findings = data.get("findings")
    if not isinstance(findings, list):
        raise RefusalError("code review findings must be a list")
    for f in findings:
        if not isinstance(f, dict) or f.get("severity") not in ("blocker", "should-fix", "nit"):
            raise RefusalError(f"invalid code review finding severity: {f!r}")
    sec_needed = data.get("security_review_needed", [])
    if not isinstance(sec_needed, list):
        raise RefusalError("security_review_needed must be a list")
    return data


def evaluate_code_review(data: dict[str, Any]) -> tuple[bool, list[dict[str, Any]], list[dict[str, Any]]]:
    """Evaluate code review using advisory-nit semantics while honoring explicit empty-finding fails.

    Returns ``(passed, blocking_findings, advisory_findings)``.
    - ``blocker`` and ``should-fix`` always fail review.
    - ``nit`` is advisory-only and does NOT trigger another build round on its own.
    - Explicit ``CHANGES_REQUESTED`` with zero findings ALWAYS fails (prevents silent-PASS bug).
    """
    cleaned = validate_code_review(data)
    findings = cleaned["findings"]
    blocking = [f for f in findings if f["severity"] in ("blocker", "should-fix")]
    advisory = [f for f in findings if f["severity"] == "nit"]
    explicit_empty_fail = cleaned["verdict"] == "CHANGES_REQUESTED" and len(findings) == 0
    passed = (len(blocking) == 0) and not explicit_empty_fail
    return passed, blocking, advisory


def validate_security_review(data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise RefusalError("security review verdict must be a JSON object")
    verdict = data.get("verdict")
    if verdict not in ("NO_FINDINGS", "FINDINGS"):
        raise RefusalError(f"invalid security review verdict: {verdict!r}")
    findings = data.get("findings")
    if not isinstance(findings, list):
        raise RefusalError("security review findings must be a list")
    for f in findings:
        if not isinstance(f, dict) or f.get("severity") not in ("critical", "high", "medium", "low"):
            raise RefusalError(f"invalid security finding severity: {f!r}")
    return data


def evaluate_security_review(data: dict[str, Any]) -> tuple[bool, list[dict[str, Any]], list[dict[str, Any]]]:
    """Evaluate security review: critical/high/medium block; low is advisory; empty FINDINGS fails."""
    cleaned = validate_security_review(data)
    findings = cleaned["findings"]
    blocking = [f for f in findings if f["severity"] in ("critical", "high", "medium")]
    advisory = [f for f in findings if f["severity"] == "low"]
    explicit_empty_fail = cleaned["verdict"] == "FINDINGS" and len(findings) == 0
    passed = (len(blocking) == 0) and not explicit_empty_fail
    return passed, blocking, advisory


def validate_ui_review(data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise RefusalError("ui review verdict must be a JSON object")
    verdict = data.get("verdict")
    if verdict not in ("UI PASS", "UI FAIL"):
        raise RefusalError(f"invalid ui review verdict: {verdict!r}")
    findings = data.get("findings")
    if not isinstance(findings, list):
        raise RefusalError("ui review findings must be a list")
    for f in findings:
        if not isinstance(f, dict) or f.get("severity") not in ("ui-blocker", "ui-should-fix", "nit"):
            raise RefusalError(f"invalid ui finding severity: {f!r}")
    return data


def evaluate_ui_review(data: dict[str, Any]) -> tuple[bool, list[dict[str, Any]], list[dict[str, Any]]]:
    cleaned = validate_ui_review(data)
    findings = cleaned["findings"]
    blocking = [f for f in findings if f["severity"] in ("ui-blocker", "ui-should-fix")]
    advisory = [f for f in findings if f["severity"] == "nit"]
    explicit_empty_fail = cleaned["verdict"] == "UI FAIL" and len(findings) == 0
    passed = (len(blocking) == 0) and not explicit_empty_fail
    return passed, blocking, advisory


def validate_triage(data: dict[str, Any], expected_ids: set[str]) -> list[dict[str, Any]]:
    if not isinstance(data, dict) or not isinstance(data.get("decisions"), list):
        raise RefusalError("triage result must contain a decisions list")
    seen: set[str] = set()
    cleaned: list[dict[str, Any]] = []
    for item in data["decisions"]:
        if not isinstance(item, dict):
            raise RefusalError("each triage decision must be an object")
        cid = str(item.get("comment_id", "")).strip()
        action = item.get("action")
        message = str(item.get("message", "")).strip()
        if not cid or cid not in expected_ids:
            raise RefusalError(f"triage referenced unknown comment_id: {cid!r}")
        if cid in seen:
            raise RefusalError(f"duplicate triage decision for comment_id: {cid}")
        if action not in ("FIX", "RESOLVE", "ASK"):
            raise RefusalError(f"invalid triage action for {cid}: {action!r}")
        if not message:
            raise RefusalError(f"triage decision for {cid} requires a non-empty message")
        seen.add(cid)
        cleaned.append({"comment_id": cid, "action": action, "message": message})
    missing = sorted(expected_ids - seen)
    if missing:
        raise RefusalError(f"triage missed open comment(s): {', '.join(missing)}")
    return cleaned


def validate_approver(data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise RefusalError("approver verdict must be a JSON object")
    decision = data.get("decision")
    if decision not in ("APPROVE", "ESCALATE"):
        raise RefusalError(f"invalid approver decision: {decision!r}")
    triggers = data.get("triggers")
    if not isinstance(triggers, list):
        raise RefusalError("approver triggers must be a list of {area, file} objects")
    for t in triggers:
        if not isinstance(t, dict) or not str(t.get("area", "")).strip() or not str(t.get("file", "")).strip():
            raise RefusalError(f"invalid approver trigger entry: {t!r}")
    risk_override = data.get("risk_override")
    if risk_override is not None and risk_override not in ("low", "medium", "high"):
        raise RefusalError(f"invalid approver risk_override: {risk_override!r}")
    if decision == "ESCALATE" and not str(data.get("question", "")).strip():
        raise RefusalError("ESCALATE decision must include a question for the owner")
    return data


def validate_retro(data: dict[str, Any]) -> dict[str, Any]:
    """Enforce evidence-backed retro learnings (mandatory issue, PR, SHA, summary)."""
    if not isinstance(data, dict):
        raise RefusalError("retro output must be a JSON object")
    learnings = data.get("proposed_learnings")
    if not isinstance(learnings, list):
        raise RefusalError("retro proposed_learnings must be a list")
    if len(learnings) > 3:
        raise RefusalError("retro may propose at most 3 learnings per job")
    for idx, item in enumerate(learnings, start=1):
        if not isinstance(item, dict):
            raise RefusalError(f"retro learning #{idx} must be an object")
        rule = str(item.get("rule", "")).strip()
        if not rule:
            raise RefusalError(f"retro learning #{idx} missing rule text")
        issue = item.get("evidence_issue")
        pr = item.get("evidence_pr")
        sha = str(item.get("evidence_sha", "")).strip()
        summary = str(item.get("evidence_summary", "")).strip()
        target = item.get("target_file")
        if not isinstance(issue, int) or issue <= 0:
            raise RefusalError(f"retro learning #{idx} must cite a positive integer evidence_issue")
        if not isinstance(pr, int) or pr <= 0:
            raise RefusalError(f"retro learning #{idx} must cite a positive integer evidence_pr")
        if not SHA_RE.match(sha):
            raise RefusalError(f"retro learning #{idx} must cite a valid commit SHA (got {sha!r})")
        if not summary:
            raise RefusalError(f"retro learning #{idx} must include evidence_summary")
        if target != ".factory/learnings.md":
            raise RefusalError(f"retro learning #{idx} target_file must be '.factory/learnings.md'")
    return data


# ---------------------------------------------------------------------------
# Human-readable Markdown renderers (GitHub comments & PR descriptions only)
# ---------------------------------------------------------------------------


def render_intake_md(data: dict[str, Any]) -> str:
    cleaned = validate_intake(data)
    surfaces = ", ".join(cleaned["surfaces"]) if cleaned["surfaces"] else "none"
    lines = [
        f"**Decision:** `{cleaned['decision']}` | **Risk:** `{cleaned['risk']}` | **Surfaces:** `{surfaces}` | **Kind:** `{cleaned['kind']}`",
        "",
        f"**Request:** {cleaned.get('request', '')}",
        "",
        "**Scope:**",
    ]
    for item in cleaned.get("scope") or ["none"]:
        lines.append(f"- {item}")
    lines.append("")
    lines.append("**Out of scope:**")
    for item in cleaned.get("out_of_scope") or ["none"]:
        lines.append(f"- {item}")
    lines.append("")
    lines.append(f"**Why:** {cleaned.get('why', '')}")
    if cleaned.get("questions"):
        lines.append("")
        lines.append("**Questions:**")
        for idx, q in enumerate(cleaned["questions"], start=1):
            lines.append(f"{idx}. {q}")
    return "\n".join(lines) + "\n"


def render_spec_md(data: dict[str, Any]) -> str:
    cleaned = validate_spec(data)
    lines = [f"# Spec: {cleaned.get('title', '')}", "", cleaned.get("summary", ""), "", "## Acceptance criteria", ""]
    for idx, c in enumerate(cleaned["criteria"], start=1):
        lines.append(f"{idx}. {c['outcome']}. Seam: {c.get('seam', 'none')}. Check: {c['check']}.")
    lines.extend(["", "## Out of scope", ""])
    for item in cleaned.get("out_of_scope") or ["none"]:
        lines.append(f"- {item}")
    lines.extend(["", "## Assumptions", ""])
    for a in cleaned.get("assumptions") or []:
        if isinstance(a, dict):
            tag = " `(product decision)`" if a.get("product_decision") else ""
            lines.append(f"- {a.get('text', '')}{tag}")
        else:
            lines.append(f"- {a}")
    lines.extend(["", "## Notes for the builder", ""])
    for note in cleaned.get("builder_notes") or ["none"]:
        lines.append(f"- {note}")
    return "\n".join(lines) + "\n"


def render_code_review_md(data: dict[str, Any]) -> str:
    passed, blocking, advisory = evaluate_code_review(data)
    lines = [
        f"## Code Review — {'LGTM' if passed else 'CHANGES REQUESTED'}",
        "",
        f"- **Correctness:** {data.get('correctness_summary', '')}",
        f"- **Standards:** {data.get('standards_summary', '')}",
        f"- **Spec:** {data.get('spec_summary', '')}",
        "",
    ]
    if blocking:
        lines.append("### Blocking Findings")
        for f in blocking:
            lines.append(
                f"- **[{f['severity']}]** `{f['location']}` — {f['problem']} "
                f"Scenario: {f['scenario']}. Fix: {f['fix']}"
            )
        lines.append("")
    if advisory:
        lines.append("### Advisory Nits (Non-Blocking)")
        for f in advisory:
            lines.append(
                f"- **[nit]** `{f['location']}` — {f['problem']} Fix: {f['fix']}"
            )
        lines.append("")
    sec = data.get("security_review_needed") or []
    if sec:
        lines.append("### Security Review Requested")
        for s in sec:
            lines.append(f"- `{s['location']}` — {s['concern']}")
        lines.append("")
    if not blocking and not passed:
        lines.append("_Reviewer returned `CHANGES_REQUESTED` with no enumerated findings._")
    return "\n".join(lines).rstrip() + "\n"


def render_security_review_md(data: dict[str, Any]) -> str:
    passed, blocking, advisory = evaluate_security_review(data)
    lines = [
        f"## Security Review — {'PASS' if passed else 'BLOCKING FINDINGS'}",
        "",
        f"- **Scanners ran:** {', '.join(data.get('scanners_ran') or ['none'])}",
        f"- **Scanners unavailable:** {', '.join(data.get('scanners_unavailable') or ['none'])}",
        "",
    ]
    if blocking:
        lines.append("### Blocking Security Findings (medium+)")
        for f in blocking:
            lines.append(
                f"- **[{f['severity']}]** `{f['cwe']}` `{f['location']}` — {f['problem']} "
                f"Exploit: {f['exploit']}. Fix: {f['fix']}"
            )
        lines.append("")
    if advisory:
        lines.append("### Advisory Low-Severity Notes (Non-Blocking)")
        for f in advisory:
            lines.append(
                f"- **[low]** `{f['cwe']}` `{f['location']}` — {f['problem']} Fix: {f['fix']}"
            )
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_approver_md(data: dict[str, Any]) -> str:
    cleaned = validate_approver(data)
    triggers = cleaned["triggers"]
    trig_str = ", ".join(f"{t['area']} ({t['file']})" for t in triggers) if triggers else "none"
    lines = [
        f"**Decision:** `{cleaned['decision']}` | **Triggers:** {trig_str}",
        "",
    ]
    if cleaned["decision"] == "APPROVE":
        lines.append("**Fit:**")
        for item in cleaned.get("fit_summary") or []:
            lines.append(f"- {item}")
        if cleaned.get("notes"):
            lines.extend(["", f"**Notes:** {cleaned['notes']}"])
    else:
        lines.append(f"**Question:** {cleaned.get('question', '')}")
        if cleaned.get("options"):
            lines.append("")
            lines.append("**Options:**")
            for opt in cleaned["options"]:
                lines.append(f"- {opt}")
        if cleaned.get("recommendation"):
            lines.extend(["", f"**Recommendation:** {cleaned['recommendation']}"])
    return "\n".join(lines) + "\n"


def render_retro_pr_body(
    job_issue: int,
    job_pr: int,
    data: dict[str, Any],
    *,
    repo_url: str | None = None,
) -> str:
    cleaned = validate_retro(data)
    lines = [
        "> [!IMPORTANT]",
        "> **HUMAN REVIEW REQUIRED — NEVER AUTO-MERGE**",
        "> This pull request proposes reusable conventions for `.factory/learnings.md` from a completed factory job. "
        "Review every cited piece of evidence below before merging or closing.",
        "",
        f"Source job: issue {format_issue_link(repo_url, job_issue)} ({format_pr_link(repo_url, job_pr)})",
        "",
        cleaned.get("summary", ""),
        "",
        "## Proposed Learnings & Evidence",
        "",
        "| # | Proposed Rule | Source Issue | Source PR | Commit SHA | Evidence Observed |",
        "|---|---|---|---|---|---|",
    ]
    for idx, item in enumerate(cleaned["proposed_learnings"], start=1):
        rule = item["rule"].replace("|", "\\|")
        ev = item["evidence_summary"].replace("|", "\\|")
        lines.append(
            f"| {idx} | {rule} | {format_issue_link(repo_url, item['evidence_issue'])} | "
            f"{format_pr_link(repo_url, item['evidence_pr'])} | `{item['evidence_sha'][:10]}` | {ev} |"
        )
    lines.extend(["", f"Refs #{job_issue}"])
    return "\n".join(lines) + "\n"

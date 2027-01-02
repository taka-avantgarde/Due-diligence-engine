"""Loosely-coupled, zero-dependency JSON bridge between Atlas DDE and LONGINUS.

Ingests deterministic LONGINUS Shield / Sovereign Update JSON reports without
coupling the two repositories or adding any runtime dependencies.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from due_diligence_engine.config import redact_secrets
from due_diligence_engine.ingest.secure_loader import (
    MAX_FILE_SIZE_BYTES,
    _read_regular_file_nofollow,
)
from due_diligence_engine.models import (
    AnalysisResult,
    LonginusBridgeSummary,
    LonginusStackScore,
    RedFlag,
    Severity,
)

_MAX_BRIDGE_FINDINGS = 50
_SIGNATURE_KEYS = frozenset({
    "overallDefenseScore",
    "craftProfile",
    "stackSummaries",
    "hygieneScore",
})


def _clamp_score(value: Any, default: float = 0.0) -> float:
    if value is None or isinstance(value, bool):
        return max(0.0, min(100.0, default))
    try:
        num = float(value)
    except (TypeError, ValueError, OverflowError):
        return max(0.0, min(100.0, default))
    if not math.isfinite(num):
        return max(0.0, min(100.0, default))
    return round(max(0.0, min(100.0, num)), 1)


def _safe_int(value: Any, default: int = 0) -> int:
    if value is None or isinstance(value, bool):
        return max(0, default)
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return max(0, default)


def _extract_dict(raw_text: str) -> dict[str, Any]:
    text = raw_text.strip()
    if not text:
        raise ValueError("Invalid LONGINUS report JSON: empty input")
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(text[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    raise ValueError("Invalid LONGINUS report JSON: root must be a JSON object")


def _load_raw_dict(source: str | Path | dict[str, Any]) -> dict[str, Any]:
    if isinstance(source, dict):
        return source
    if isinstance(source, Path):
        raw = _read_regular_file_nofollow(source, MAX_FILE_SIZE_BYTES)
        if raw is None:
            raise ValueError(
                f"LONGINUS JSON path is missing, unreadable, symlinked, non-regular, or exceeds {MAX_FILE_SIZE_BYTES} bytes: {source}"
            )
        return _extract_dict(raw.decode("utf-8", errors="replace"))
    s = str(source).strip()
    if not s:
        raise ValueError("Invalid LONGINUS report JSON: empty source")
    if s.startswith("{") or "\n{" in s:
        return _extract_dict(s)
    path = Path(s)
    raw = _read_regular_file_nofollow(path, MAX_FILE_SIZE_BYTES)
    if raw is None:
        raise ValueError(
            f"LONGINUS JSON path is missing, unreadable, symlinked, non-regular, or exceeds {MAX_FILE_SIZE_BYTES} bytes: {path}"
        )
    return _extract_dict(raw.decode("utf-8", errors="replace"))


def _map_severity(raw_severity: Any) -> Severity:
    val = str(raw_severity or "").strip().lower()
    if val in {"critical", "blocker"}:
        return Severity.CRITICAL
    if val == "high":
        return Severity.HIGH
    if val == "medium":
        return Severity.MEDIUM
    return Severity.LOW


def parse_longinus_payload(
    source: str | Path | dict[str, Any],
) -> tuple[LonginusBridgeSummary, list[RedFlag]]:
    """Parse and validate a LONGINUS JSON report into typed summary + RedFlags."""
    data = _load_raw_dict(source)
    has_sig = bool(_SIGNATURE_KEYS.intersection(data.keys())) or (
        "findings" in data and "auditId" in data
    )
    if not has_sig:
        raise ValueError("Invalid LONGINUS report JSON: missing required LONGINUS signature fields")

    craft = data.get("craftProfile") if isinstance(data.get("craftProfile"), dict) else {}
    dims = craft.get("dimensions") if isinstance(craft.get("dimensions"), dict) else {}

    stack_scores: list[LonginusStackScore] = []
    controls_seen: set[str] = set()
    verified_controls: list[str] = []
    raw_stacks = data.get("stackSummaries")
    if isinstance(raw_stacks, list):
        for entry in raw_stacks:
            if not isinstance(entry, dict) or not entry.get("evaluated"):
                continue
            stack_scores.append(
                LonginusStackScore(
                    stack=redact_secrets(str(entry.get("stack", "")))[:64],
                    label=redact_secrets(str(entry.get("label", entry.get("stack", ""))))[:96],
                    detected_files=_safe_int(entry.get("detectedFiles", 0)),
                    defense_score=_clamp_score(entry.get("defenseScore", 0.0)),
                    critical_count=_safe_int(entry.get("criticalCount", 0)),
                    high_count=_safe_int(entry.get("highCount", 0)),
                    medium_count=_safe_int(entry.get("mediumCount", 0)),
                    low_count=_safe_int(entry.get("lowCount", 0)),
                )
            )
            for ctrl in entry.get("verifiedControls") or []:
                ctrl_s = redact_secrets(str(ctrl)).strip()
                if ctrl_s and ctrl_s not in controls_seen:
                    controls_seen.add(ctrl_s)
                    verified_controls.append(ctrl_s)

    raw_findings = data.get("findings") if isinstance(data.get("findings"), list) else []
    red_flags: list[RedFlag] = []
    crit_c = high_c = med_c = low_c = 0
    for item in raw_findings[:_MAX_BRIDGE_FINDINGS]:
        if not isinstance(item, dict):
            continue
        sev = _map_severity(item.get("severity"))
        if sev == Severity.CRITICAL:
            crit_c += 1
        elif sev == Severity.HIGH:
            high_c += 1
        elif sev == Severity.MEDIUM:
            med_c += 1
        else:
            low_c += 1

        rule_id = redact_secrets(str(item.get("ruleId") or "LONGINUS")).strip()
        title_raw = str(item.get("title") or rule_id).strip()
        title = redact_secrets(title_raw)[:200]
        desc_parts: list[str] = []
        root_cause = item.get("rootCause") or item.get("description") or ""
        if root_cause:
            desc_parts.append(redact_secrets(str(root_cause)).strip())
        patch = item.get("defensivePatch") or item.get("remediation") or ""
        if patch:
            desc_parts.append(f"Remediation: {redact_secrets(str(patch)).strip()[:400]}")
        file_path_raw = item.get("filePath")
        file_path = redact_secrets(str(file_path_raw)).strip()[:300] if file_path_raw else None
        line_raw = item.get("line")
        line_num = _safe_int(line_raw) if isinstance(line_raw, (int, float, str)) and str(line_raw).isdigit() else None
        if line_num == 0:
            line_num = None
        evidence: list[str] = []
        snippet = item.get("snippetRedacted")
        if snippet:
            evidence.append(redact_secrets(str(snippet)).strip()[:240])
        if rule_id:
            evidence.append(f"rule:{rule_id}")

        red_flags.append(
            RedFlag(
                category=f"longinus_{rule_id.lower().replace('-', '_')}",
                title=title,
                description=" ".join(desc_parts) or f"LONGINUS static finding ({rule_id}).",
                severity=sev,
                evidence=evidence,
                file_path=file_path,
                line_number=line_num,
            )
        )

    dest_cert = (
        data.get("destructionCertificate")
        if isinstance(data.get("destructionCertificate"), dict)
        else {}
    )
    hygiene_raw = data.get("hygieneScore")
    hygiene_score = _clamp_score(hygiene_raw) if hygiene_raw is not None else None

    summary = LonginusBridgeSummary(
        audit_id=redact_secrets(str(data.get("auditId", "")))[:96],
        audited_at=redact_secrets(str(data.get("auditedAt", "")))[:64],
        scanned_files=_safe_int(data.get("scannedFiles", 0)),
        overall_defense_score=_clamp_score(data.get("overallDefenseScore", 0.0)),
        hygiene_score=hygiene_score,
        craft_archetype_id=redact_secrets(str(craft.get("archetypeId", "")))[:64],
        craft_archetype_label=redact_secrets(str(craft.get("archetypeLabel", "")))[:140],
        algorithmic_depth_score=_clamp_score(dims.get("algorithmicDepthScore", 0.0)),
        testability_score=_clamp_score(dims.get("testabilityScore", 0.0)),
        determinism_score=_clamp_score(dims.get("determinismScore", 0.0)),
        security_boundary_score=_clamp_score(dims.get("securityBoundaryScore", 0.0)),
        findings_count=len(red_flags),
        critical_count=crit_c,
        high_count=high_c,
        medium_count=med_c,
        low_count=low_c,
        stack_scores=stack_scores,
        verified_controls=verified_controls,
        destruction_certificate_id=redact_secrets(str(dest_cert.get("certificateId", "")))[:96],
        destruction_verified=bool(dest_cert.get("verified", False)),
    )
    return summary, red_flags


def apply_longinus_evidence(
    result: AnalysisResult,
    source: str | Path | dict[str, Any],
) -> LonginusBridgeSummary:
    """Attach LONGINUS summary & deduplicated RedFlags onto AnalysisResult and rescore."""
    from due_diligence_engine.score.scorer import Scorer

    summary, new_flags = parse_longinus_payload(source)
    result.longinus_summary = summary

    existing_keys = {
        (f.title, f.file_path, f.line_number) for f in result.code_analysis.red_flags
    }
    for flag in new_flags:
        key = (flag.title, flag.file_path, flag.line_number)
        if key not in existing_keys:
            existing_keys.add(key)
            result.code_analysis.red_flags.append(flag)

    result.score = Scorer().score(result)
    return summary

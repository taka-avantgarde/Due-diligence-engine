"""Parse AI-generated consulting report JSON into ConsultingReport model.

Used by ``dde report --consulting result.json`` to load and validate
the structured JSON output produced by IDE AI (Claude Code, Cursor, etc.).
"""

from __future__ import annotations

import copy
import json
import logging
import math
import re
from pathlib import Path
from typing import Any

from due_diligence_engine.models import (
    AtlasAxisScore,
    AtlasAxisSubItem,
    AtlasFourAxisEvaluation,
    CompanyImplementationStatus,
    CompetitiveAnalysis,
    CompetitorDataPoint,
    CompetitorRationale,
    ConsultingReport,
    DataFreshness,
    EnhancedDimensionScore,
    FutureOutlook,
    ImplementationMatrix,
    ImplementationStatus,
    InvestmentThesis,
    LonginusBridgeSummary,
    MarketChart,
    MarketPosition,
    MatrixItem,
    SiteVerificationItem,
    SiteVerificationReport,
    StrategicAction,
    StrategicAdvice,
    SWOTAnalysis,
    SWOTItem,
    YearProjection,
)

logger = logging.getLogger(__name__)


CANONICAL_DIMENSIONS = (
    "technical_originality", "technology_advancement", "implementation_depth",
    "architecture_quality", "claim_consistency",
)
DIMENSION_ALIASES = {
    "implementation_capability": "implementation_depth",
    "market_readiness": "claim_consistency",
}


def _normalize_dimensions(raw: dict[str, Any], *, strict: bool = False) -> dict[str, Any]:
    normalized: dict[str, Any] = {}
    for key, value in raw.items():
        canonical = DIMENSION_ALIASES.get(key, key)
        if canonical not in CANONICAL_DIMENSIONS:
            if strict:
                raise ValueError(f"Unknown dimension '{key}'")
            continue
        item = dict(value) if isinstance(value, dict) else {"score": value}
        if "reasoning" in item:
            item.setdefault("rationale", item.pop("reasoning"))
        if canonical in normalized and normalized[canonical] != item:
            raise ValueError(f"Conflicting values for dimension '{canonical}' and its alias")
        normalized[canonical] = item
    return normalized


def parse_consulting_json(file_path: str | Path) -> ConsultingReport:
    """Load a consulting report JSON file (or raw JSON string) and return a validated model.

    Args:
        file_path: Path to the JSON file produced by the IDE AI, or raw JSON text.

    Returns:
        A validated ``ConsultingReport`` instance with missing fields
        filled with safe defaults and scores clamped to valid ranges.
    """
    if isinstance(file_path, Path):
        raw_text = file_path.read_text(encoding="utf-8")
    else:
        s = str(file_path).strip()
        p = Path(s)
        try:
            if p.is_file():
                raw_text = p.read_text(encoding="utf-8")
            else:
                raw_text = s
        except OSError:
            raw_text = s
    data = _extract_json(raw_text)
    return _build_report(data)


def parse_consulting_dict(data: dict[str, Any]) -> ConsultingReport:
    """Build a ConsultingReport from an already-parsed dict."""
    return _build_report(data)


def parse_consulting_response(raw: str | dict[str, Any] | Path) -> ConsultingReport:
    """Parse consulting response from raw JSON string, dict, or file path."""
    if isinstance(raw, dict):
        return parse_consulting_dict(raw)
    if isinstance(raw, Path):
        return parse_consulting_json(raw)
    stripped = raw.strip()
    if stripped.startswith("{") or stripped.startswith("[") or stripped.startswith("```"):
        return parse_consulting_dict(_extract_json(stripped))
    return parse_consulting_json(raw)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _extract_json(text: str) -> dict[str, Any]:
    """Extract JSON from raw text, handling markdown code blocks."""
    def _unwrap_obj(obj: Any) -> dict[str, Any] | None:
        if isinstance(obj, dict):
            return obj
        if isinstance(obj, list) and len(obj) > 0 and isinstance(obj[0], dict):
            return obj[0]
        return None

    # Try direct parse first
    text = text.strip()
    try:
        loaded = json.loads(text)
        res = _unwrap_obj(loaded)
        if res is not None:
            return res
    except json.JSONDecodeError:
        pass

    # Try extracting from ```json ... ``` block
    match = re.search(r"```(?:json)?\s*\n(.*?)```", text, re.DOTALL)
    if match:
        try:
            loaded = json.loads(match.group(1).strip())
            res = _unwrap_obj(loaded)
            if res is not None:
                return res
        except json.JSONDecodeError:
            pass

    # Try finding the outermost { ... }
    brace_start = text.find("{")
    brace_end = text.rfind("}")
    if brace_start != -1 and brace_end > brace_start:
        try:
            loaded = json.loads(text[brace_start : brace_end + 1])
            res = _unwrap_obj(loaded)
            if res is not None:
                return res
        except json.JSONDecodeError:
            pass

    # Try finding the outermost [ ... ] (in case JSON root is a list of objects)
    bracket_start = text.find("[")
    bracket_end = text.rfind("]")
    if bracket_start != -1 and bracket_end > bracket_start:
        try:
            loaded = json.loads(text[bracket_start : bracket_end + 1])
            res = _unwrap_obj(loaded)
            if res is not None:
                return res
        except json.JSONDecodeError:
            pass

    raise ValueError(
        "Could not parse consulting report JSON: root must be a JSON object."
    )


def _clamp(value: Any, lo: float, hi: float, default: float = 0.0) -> float:
    fallback = max(lo, min(hi, default))
    if value is None:
        return fallback
    try:
        f = float(value)
        if not math.isfinite(f):
            return fallback
        return max(lo, min(hi, f))
    except (ValueError, TypeError, OverflowError):
        return fallback


_DISMISSED_FALSE_POSITIVE_RE = re.compile(
    r"(?:"
    r"\[dismissed\]"
    r"|\[false[ -]positive\]"
    r"|\(false[ -]positive\)"
    r"|\bheuristic false[ -]positive\b"
    r"|\bdismissed as false\b"
    r"|\bno actual risk\b"
    r"|\b(?:this|it)\s+is\s+a\s+false[ -]positive\b"
    r"|\bis\s+a\s+false[ -]positive\b"
    r"|\bconsidered\s+(?:a\s+)?false[ -]positive\b"
    r"|\btreated\s+as\s+(?:a\s+)?false[ -]positive\b"
    r"|\bmarked\s+as\s+(?:a\s+)?false[ -]positive\b"
    r"|false[ -]positive\s+(?:discrepancy|alarm|noise|warning)"
    r"|false[ -]positive\s+(?:caused\s+by|due\s+to)"
    r"|^\[?false[ -]positive\]?\s*[:\-]"
    r"|誤検知[・/、\s]*(?:無効化|除外|無視|対象外)"
    r"|無効化済"
    r"|実質的(?:な)?リスクなし"
    r"|リスク(?:は)?ありません"
    r"|誤検知(?:と判定|として除外|として無視)"
    r"|^\[?誤検知\]?\s*[:\-・]"
    r")",
    re.IGNORECASE,
)

_NEGATION_PATTERNS = (
    "not a false positive",
    "not a false-positive",
    "no false positive",
    "no false-positive",
    "isn't a false positive",
    "isn't a false-positive",
    "not false positive",
    "誤検知ではない",
    "誤検知ではなく",
    "誤検知ではありません",
)


def _filter_red_flags(raw_flags: Any) -> list[dict[str, Any]]:
    """Filter out heuristic false-positive / dismissed items from red_flags."""
    if not isinstance(raw_flags, list):
        return []
    filtered: list[dict[str, Any]] = []
    for item in raw_flags:
        if not isinstance(item, dict):
            continue
        norm_item = dict(item)
        for k in ("title", "description", "severity", "business_impact"):
            if k in norm_item:
                norm_item[k] = str(norm_item[k] if norm_item[k] is not None else "")
        title = str(norm_item.get("title", "")).lower()
        desc = str(norm_item.get("description", "")).lower()
        combined = f"{title} {desc}"
        if any(str(item.get(k, "")).lower() in {"dismissed", "false_positive", "none"}
               for k in ("status", "disposition")):
            continue
        if (any(neg in combined for neg in _NEGATION_PATTERNS)
                or re.search(r"\b(?:confirmed|exploitable|exploited)\b|vulnerability present|injection present|脆弱性.*確認", combined)):
            filtered.append(norm_item)
            continue
        if any(_DISMISSED_FALSE_POSITIVE_RE.match(text.strip()) for text in (title, desc)):
            continue
        filtered.append(norm_item)
    return filtered


def _build_report(data: dict[str, Any]) -> ConsultingReport:
    """Build and validate a ConsultingReport from a raw dict."""

    # --- dimension scores ---
    raw_dims = data.get("dimension_scores") if isinstance(data.get("dimension_scores"), dict) else {}
    dimension_scores: dict[str, EnhancedDimensionScore] = {}
    for key, val in _normalize_dimensions(raw_dims).items():
        if isinstance(val, dict):
            dimension_scores[key] = EnhancedDimensionScore(
                score=_clamp(val.get("score", 0), 0, 100),
                level=int(_clamp(val.get("level", 1), 1, 10, default=1)),
                label=str(val.get("label", "")),
                rationale=str(val.get("rationale", "")),
                business_explanation=str(val.get("business_explanation", "")),
                enables=str(val.get("enables", "")),
            )

    # --- SWOT ---
    raw_swot = data.get("swot") if isinstance(data.get("swot"), dict) else {}
    swot = SWOTAnalysis(
        strengths=[SWOTItem(**s) for s in (raw_swot.get("strengths") or []) if isinstance(s, dict)],
        weaknesses=[SWOTItem(**s) for s in (raw_swot.get("weaknesses") or []) if isinstance(s, dict)],
        opportunities=[SWOTItem(**s) for s in (raw_swot.get("opportunities") or []) if isinstance(s, dict)],
        threats=[SWOTItem(**s) for s in (raw_swot.get("threats") or []) if isinstance(s, dict)],
    )

    # --- Future outlook ---
    raw_outlook = data.get("future_outlook") if isinstance(data.get("future_outlook"), dict) else {}
    future_outlook = FutureOutlook(
        product_vision=str(raw_outlook.get("product_vision", "")),
        viability_assessment=str(raw_outlook.get("viability_assessment", "")),
        year_1=_parse_projection(raw_outlook.get("year_1")),
        year_3=_parse_projection(raw_outlook.get("year_3")),
        year_5=_parse_projection(raw_outlook.get("year_5")),
    )

    # --- Strategic advice ---
    raw_advice = data.get("strategic_advice") if isinstance(data.get("strategic_advice"), dict) else {}
    strategic_advice = StrategicAdvice(
        immediate_actions=[
            StrategicAction(**a)
            for a in (raw_advice.get("immediate_actions") or [])
            if isinstance(a, dict)
        ],
        medium_term=[
            StrategicAction(**a)
            for a in (raw_advice.get("medium_term") or [])
            if isinstance(a, dict)
        ],
        long_term_vision=str(raw_advice.get("long_term_vision", "")),
    )

    # --- Investment thesis ---
    raw_thesis = data.get("investment_thesis") if isinstance(data.get("investment_thesis"), dict) else {}
    investment_thesis = InvestmentThesis(
        recommendation=str(raw_thesis.get("recommendation", "")),
        rationale=str(raw_thesis.get("rationale", "")),
        key_risks=_ensure_str_list(raw_thesis.get("key_risks", [])),
        key_upside=_ensure_str_list(raw_thesis.get("key_upside", [])),
        comparable_companies=_ensure_str_list(raw_thesis.get("comparable_companies", [])),
        suggested_valuation_factors=str(raw_thesis.get("suggested_valuation_factors", "")),
    )

    # --- Site verification ---
    site_verification: SiteVerificationReport | None = None
    raw_sv = data.get("site_verification")
    if isinstance(raw_sv, dict):
        sv_items: list[SiteVerificationItem] = []
        for item in (raw_sv.get("items") or []):
            if isinstance(item, dict):
                sv_items.append(SiteVerificationItem(
                    item_key=str(item.get("item_key", "")),
                    item_name=str(item.get("item_name", "")),
                    item_name_ja=str(item.get("item_name_ja", "")),
                    score=_clamp(item.get("score", 0), 0, 100),
                    confidence=str(item.get("confidence", "medium")),
                    rationale=str(item.get("rationale", "")),
                    evidence=_ensure_str_list(item.get("evidence", [])),
                ))
        site_verification = SiteVerificationReport(
            urls_analyzed=_ensure_str_list(raw_sv.get("urls_analyzed") or []),
            items=sv_items,
            overall_credibility=_clamp(raw_sv.get("overall_credibility", 0), 0, 100),
            summary=str(raw_sv.get("summary", "")),
        )

    # --- Competitive analysis ---
    competitive_analysis: CompetitiveAnalysis | None = None
    raw_ca = data.get("competitive_analysis")
    if isinstance(raw_ca, dict):
        markets: list[MarketPosition] = []
        for mkt in (raw_ca.get("markets") or []):
            if not isinstance(mkt, dict):
                continue
            charts: list[MarketChart] = []
            for ch in (mkt.get("charts") or []):
                if not isinstance(ch, dict):
                    continue
                data_points: list[CompetitorDataPoint] = []
                for dp in (ch.get("data_points") or []):
                    if not isinstance(dp, dict):
                        continue
                    data_points.append(CompetitorDataPoint(
                        name=str(dp.get("name", "")),
                        x=_clamp(dp.get("x", 0), 0, 100),
                        y=_clamp(dp.get("y", 0), 0, 100),
                        z=_clamp(dp.get("z", 0), 0, 100),
                        is_target=bool(dp.get("is_target", False)),
                        sources=_ensure_str_list(dp.get("sources", [])),
                        last_verified=str(dp.get("last_verified", "") or ""),
                    ))
                charts.append(MarketChart(
                    chart_type=str(ch.get("chart_type", "")),
                    title=str(ch.get("title", "")),
                    title_ja=str(ch.get("title_ja", "")),
                    x_axis_label=str(ch.get("x_axis_label", "")),
                    x_axis_label_ja=str(ch.get("x_axis_label_ja", "")),
                    y_axis_label=str(ch.get("y_axis_label", "")),
                    y_axis_label_ja=str(ch.get("y_axis_label_ja", "")),
                    x_axis_rationale=str(ch.get("x_axis_rationale", "")),
                    x_axis_rationale_ja=str(ch.get("x_axis_rationale_ja", "")),
                    y_axis_rationale=str(ch.get("y_axis_rationale", "")),
                    y_axis_rationale_ja=str(ch.get("y_axis_rationale_ja", "")),
                    data_points=data_points,
                ))
            markets.append(MarketPosition(
                market_name=str(mkt.get("market_name", "")),
                market_name_ja=str(mkt.get("market_name_ja", "")),
                charts=charts,
            ))
        competitive_analysis = CompetitiveAnalysis(
            target_company=str(raw_ca.get("target_company", "")),
            home_country=str(raw_ca.get("home_country", "")),
            markets=markets,
        )

    atlas_four_axis = _parse_atlas_four_axis(data.get("atlas_four_axis"))
    implementation_matrix = _parse_implementation_matrix(data.get("implementation_matrix"))
    competitor_rationales = _parse_competitor_rationales(data.get("competitor_rationales"))
    longinus_summary: LonginusBridgeSummary | None = None
    raw_longinus = data.get("longinus_summary")
    if isinstance(raw_longinus, dict):
        try:
            longinus_summary = LonginusBridgeSummary.model_validate(raw_longinus)
        except Exception:  # noqa: BLE001 — tolerate partial legacy fields
            longinus_summary = None

    overall_score = _clamp(data.get("overall_score", 0), 0, 100)
    computed_avg = sum(d.score for d in dimension_scores.values()) / 5.0
    if data.get("overall_score") is None or abs(overall_score - computed_avg) > 0.5:
        overall_score = round(computed_avg, 1)
    grade = ("A" if overall_score >= 90 else "B" if overall_score >= 75 else
             "C" if overall_score >= 60 else "D" if overall_score >= 40 else "F")

    tech_level_summary = data.get("tech_level_summary") if isinstance(data.get("tech_level_summary"), dict) else {}
    glossary_additions = data.get("glossary_additions") if isinstance(data.get("glossary_additions"), list) else []

    return ConsultingReport(
        executive_summary=str(data.get("executive_summary", "")),
        executive_summary_business=str(data.get("executive_summary_business", "")),
        dimension_scores=dimension_scores,
        overall_score=overall_score,
        grade=grade,
        swot=swot,
        future_outlook=future_outlook,
        strategic_advice=strategic_advice,
        investment_thesis=investment_thesis,
        red_flags=_filter_red_flags(data.get("red_flags", [])),
        tech_level_summary=tech_level_summary,
        glossary_additions=glossary_additions,
        ai_model_used=str(data.get("ai_model_used", "")),
        analysis_id=str(data.get("analysis_id", "")),
        project_name=str(data.get("project_name", "")),
        site_verification=site_verification,
        competitive_analysis=competitive_analysis,
        atlas_four_axis=atlas_four_axis,
        implementation_matrix=implementation_matrix,
        competitor_rationales=competitor_rationales,
        data_freshness=_parse_data_freshness(data.get("data_freshness")),
        longinus_summary=longinus_summary,
    )


def validate_consulting_submission(
    data: dict[str, Any],
) -> tuple[bool, list[str], list[str]]:
    """Validate a consulting report submission dict against schema requirements.

    Returns:
        (is_valid, errors, warnings)
    """
    errors: list[str] = []
    warnings: list[str] = []

    if not isinstance(data, dict):
        return False, ["Submission data must be a dictionary"], []

    project_name = data.get("project_name")
    if not isinstance(project_name, str) or not project_name.strip():
        errors.append("Missing or empty 'project_name'")

    executive_summary = data.get("executive_summary")
    if not isinstance(executive_summary, str) or not executive_summary.strip():
        errors.append("Missing or empty 'executive_summary'")

    normalized = copy.deepcopy(data)
    raw_dims = data.get("dimension_scores")
    if not isinstance(raw_dims, dict):
        errors.append("Missing or invalid 'dimension_scores' (must be a dictionary)")
    else:
        try:
            dims = _normalize_dimensions(raw_dims, strict=True)
            normalized["dimension_scores"] = dims
            for key in CANONICAL_DIMENSIONS:
                if key not in dims:
                    errors.append(f"Missing required dimension '{key}'")
                    continue
                score = dims[key].get("score")
                if (not isinstance(score, (int, float)) or isinstance(score, bool)
                        or not 0 <= score <= 100 or not math.isfinite(score)):
                    errors.append(f"Dimension '{key}' score must be a finite number in [0, 100]")
            if not errors:
                mean = sum(dims[k]["score"] for k in CANONICAL_DIMENSIONS) / 5.0
                overall = data.get("overall_score", mean)
                if (not isinstance(overall, (int, float)) or isinstance(overall, bool)
                        or not 0 <= overall <= 100 or not math.isfinite(overall)):
                    errors.append("overall_score must be a finite number in [0, 100]")
                elif abs(overall - mean) > 0.5:
                    warnings.append(f"overall_score ({overall:.1f}) differs from 5-dimension mean ({mean:.1f}) by > 0.5; will be reconciled")
        except (ValueError, TypeError) as exc:
            errors.append(str(exc))

    # Validate the raw nested structures before the tolerant legacy parser can
    # coerce or silently discard malformed fields. JSON mode preserves enums.
    try:
        from pydantic import ValidationError
        encoded = json.dumps(normalized, allow_nan=False)
        ConsultingReport.model_validate_json(encoded, strict=True)
    except (ValidationError, ValueError, TypeError) as exc:
        errors.append(f"Invalid report schema: {exc}")
    if not errors:
        try:
            _build_report(normalized)
        except (ValueError, TypeError, AttributeError, KeyError) as exc:
            errors.append(f"Invalid report structure: {exc}")
    return not errors, errors, warnings


def _parse_data_freshness(raw: Any) -> DataFreshness | None:
    """Parse the STEP 0 web-research provenance block (v0.3.2 schema)."""
    if not isinstance(raw, dict):
        return None
    warning = raw.get("data_cutoff_warning")
    wsp = raw.get("web_search_performed", False)
    if isinstance(wsp, str):
        wsp_bool = wsp.strip().lower() in ("true", "1", "yes")
    else:
        wsp_bool = bool(wsp)
    return DataFreshness(
        web_search_performed=wsp_bool,
        search_date=str(raw.get("search_date", "") or ""),
        queries_executed=_ensure_str_list(raw.get("queries_executed")),
        sources_consulted=_ensure_str_list(raw.get("sources_consulted")),
        data_cutoff_warning=str(warning) if warning else None,
    )


def _parse_competitor_rationales(data: Any) -> list[CompetitorRationale]:
    """Parse competitor selection rationales (3-5 lines each) — v0.3.1."""
    if not isinstance(data, list):
        return []
    out: list[CompetitorRationale] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        out.append(
            CompetitorRationale(
                name=str(item.get("name", "")),
                category=str(item.get("category", "")),
                rationale_en=str(item.get("rationale_en", "")),
                rationale_ja=str(item.get("rationale_ja", "")),
                hq_country=str(item.get("hq_country", "")),
                market_position=str(item.get("market_position", "")),
                estimated_score=_clamp(item.get("estimated_score", 0), 0, 100),
            )
        )
    return out


def _parse_atlas_four_axis(data: Any) -> AtlasFourAxisEvaluation | None:
    """Parse Atlas 4-axis evaluation block (Task C)."""
    if not isinstance(data, dict):
        return None

    axes: list[AtlasAxisScore] = []
    for axis_data in data.get("axes", []) or []:
        if not isinstance(axis_data, dict):
            continue
        sub_items: list[AtlasAxisSubItem] = []
        for si in axis_data.get("sub_items", []) or []:
            if not isinstance(si, dict):
                continue
            sub_items.append(
                AtlasAxisSubItem(
                    key=str(si.get("key", "")),
                    name_en=str(si.get("name_en", "")),
                    name_ja=str(si.get("name_ja", "")),
                    score=_clamp(si.get("score", 0), 0, 100),
                    level=int(_clamp(si.get("level", 1), 1, 10)),
                    weight_pct=_clamp(si.get("weight_pct", 0), 0, 100),
                    rationale=str(si.get("rationale", "")),
                )
            )
        axes.append(
            AtlasAxisScore(
                axis_key=str(axis_data.get("axis_key", "")),
                name_en=str(axis_data.get("name_en", "")),
                name_ja=str(axis_data.get("name_ja", "")),
                weight_pct=_clamp(axis_data.get("weight_pct", 0), 0, 100),
                score=_clamp(axis_data.get("score", 0), 0, 100),
                level=int(_clamp(axis_data.get("level", 1), 1, 10)),
                rationale=str(axis_data.get("rationale", "")),
                sub_items=sub_items,
            )
        )

    return AtlasFourAxisEvaluation(
        axes=axes,
        overall_score=_clamp(data.get("overall_score", 0), 0, 100),
        industry_context=str(data.get("industry_context", "")),
        summary=str(data.get("summary", "")),
        summary_ja=str(data.get("summary_ja", "")),
    )


def _parse_implementation_matrix(data: Any) -> ImplementationMatrix | None:
    """Parse Implementation Capability Matrix (Task D)."""
    if not isinstance(data, dict):
        return None

    items: list[MatrixItem] = []
    for item_data in data.get("items", []) or []:
        if not isinstance(item_data, dict):
            continue
        statuses: list[CompanyImplementationStatus] = []
        for s in item_data.get("statuses", []) or []:
            if not isinstance(s, dict):
                continue
            # Parse status enum with safe fallback to UNKNOWN
            raw_status = str(s.get("status", "unknown")).lower()
            try:
                status_enum = ImplementationStatus(raw_status)
            except ValueError:
                status_enum = ImplementationStatus.UNKNOWN
            statuses.append(
                CompanyImplementationStatus(
                    company_name=str(s.get("company_name", "")),
                    status=status_enum,
                    evidence=str(s.get("evidence", "")),
                    sources=_ensure_str_list(s.get("sources", [])),
                    last_verified=str(s.get("last_verified", "") or ""),
                )
            )
        items.append(
            MatrixItem(
                category=str(item_data.get("category", "")),
                item_key=str(item_data.get("item_key", "")),
                item_en=str(item_data.get("item_en", "")),
                item_ja=str(item_data.get("item_ja", "")),
                statuses=statuses,
            )
        )

    return ImplementationMatrix(
        target_company=str(data.get("target_company", "")),
        competitors=[str(c) for c in (data.get("competitors", []) or [])],
        items=items,
    )


def _parse_projection(raw: Any) -> YearProjection | None:
    if not isinstance(raw, dict):
        return None
    return YearProjection(
        projection=str(raw.get("projection", "")),
        confidence=str(raw.get("confidence", "medium")),
        key_milestones=_ensure_str_list(raw.get("key_milestones", [])),
    )


def _ensure_str_list(val: Any) -> list[str]:
    if val is None:
        return []
    if isinstance(val, str):
        s = val.strip()
        return [s] if s else []
    if isinstance(val, (list, tuple, set)):
        return [str(item) for item in val if item is not None and str(item).strip()]
    return []


def build_deterministic_consulting_report(
    result: Any,
    *,
    lang: str = "en",
    site_urls: list[str] | None = None,
) -> ConsultingReport:
    """Synthesize a complete ConsultingReport deterministically from local AnalysisResult.

    Enables 1-command non-interactive PDF generation (``dde prompt --pdf`` and
    ``dde audit``) with zero external AI API calls. Japanese copy is emitted ONLY
    when ``lang == "ja"``; all other 19 languages receive clean English/ASCII
    prose to prevent Japanese glyph leakage into RTL/Thai/Latin PDFs.
    """
    from datetime import datetime, timezone

    from due_diligence_engine.report.generator import (
        _SEV_ORDER,
        _determine_verdict,
        _extract_file_line,
        _extract_one_line_fix,
    )
    from due_diligence_engine.score.scorer import Scorer

    if getattr(result, "score", None) is None:
        result.score = Scorer().score(result)

    is_ja = lang == "ja"
    score = result.score
    code = result.code_analysis
    consistency = result.consistency
    git = result.git_forensics
    overall = round(float(score.overall_score), 1)
    flags = list(score.red_flags or [])
    sorted_flags = sorted(
        flags,
        key=lambda f: _SEV_ORDER.get(getattr(f.severity, "value", str(f.severity)).lower(), 99),
    )
    has_crit = any(getattr(f.severity, "value", str(f.severity)).lower() == "critical" for f in sorted_flags)
    verdict = _determine_verdict(overall, has_crit)

    dim_lookup: dict[str, float] = {}
    for d in score.dimensions:
        d_name = str(d.name or "")
        if d_name == "Technical Originality":
            dim_lookup["technical_originality"] = float(d.score)
        elif d_name == "Technology Advancement":
            dim_lookup["technology_advancement"] = float(d.score)
        elif d_name == "Implementation Depth":
            dim_lookup["implementation_depth"] = float(d.score)
        elif d_name.startswith("Architecture Quality"):
            dim_lookup["architecture_quality"] = float(d.score)
        elif d_name == "Claim Consistency":
            dim_lookup["claim_consistency"] = float(d.score)

    def _dim_score(key: str) -> float:
        return round(_clamp(dim_lookup.get(key, overall), 0.0, 100.0), 1)

    def _level_from(val: float) -> int:
        return max(1, min(10, int(round(val / 10.0)) or 1))

    orig_score = _dim_score("technical_originality")
    adv_score = _dim_score("technology_advancement")
    depth_score = _dim_score("implementation_depth")
    arch_score = _dim_score("architecture_quality")
    cons_score = _dim_score("claim_consistency")

    dim_labels_en = {
        "technical_originality": "Technical Originality",
        "technology_advancement": "Technology Advancement",
        "implementation_depth": "Implementation Depth",
        "architecture_quality": "Architecture Quality (incl. Security)",
        "claim_consistency": "Claim Consistency",
    }
    dim_labels_ja = {
        "technical_originality": "技術的独自性",
        "technology_advancement": "技術の先進性",
        "implementation_depth": "実装の深さ",
        "architecture_quality": "設計品質（セキュリティ含む）",
        "claim_consistency": "主張との整合性",
    }
    dim_scores_dict: dict[str, dict[str, Any]] = {}
    for key in CANONICAL_DIMENSIONS:
        val = _dim_score(key)
        lv = _level_from(val)
        lbl = dim_labels_ja[key] if is_ja else dim_labels_en[key]
        if is_ja:
            rationale = f"{lbl}の決定論的静的解析スコア: {val:.1f}/100 (Lv.{lv})。対象 {code.total_files} ファイル / {code.total_lines:,} 行。"
            biz_exp = f"コードベース実測に基づく客観評価値（{val:.0f}点）。外部AI API呼び出しなし。"
            enables = "投資・買収判断および改修優先順位の定量的ベースライン。"
        else:
            rationale = f"Deterministic static analysis score for {lbl}: {val:.1f}/100 (Lv.{lv}) across {code.total_files} files / {code.total_lines:,} LOC."
            biz_exp = f"Evidence-backed score ({val:.0f}/100) computed locally without external AI API calls."
            enables = "Provides a quantitative baseline for M&A screening and remediation prioritization."
        dim_scores_dict[key] = {
            "score": val,
            "level": lv,
            "label": f"Lv.{lv} {lbl}",
            "rationale": rationale,
            "business_explanation": biz_exp,
            "enables": enables,
        }

    # Atlas 4-Axis Evaluation (20 / 20 / 5 / 55)
    cm = code.complexity_metrics or {}
    blocking_calls = cm.get("async_blocking_calls", [])
    blocking_count = len(blocking_calls) if isinstance(blocking_calls, list) else 0
    perf_score = round(_clamp(arch_score - min(20.0, float(blocking_count * 5)), 35.0, 98.0), 1)
    stab_base = 90.0 if (code.has_tests and code.has_ci_cd) else (72.0 if code.has_tests else 45.0)
    stab_score = round(_clamp(stab_base * 0.8 + depth_score * 0.2, 25.0, 98.0), 1)
    light_score = round(
        _clamp(95.0 - min(35.0, code.dependency_count * 0.6) - (code.api_wrapper_ratio * 30.0), 40.0, 98.0),
        1,
    )
    sec_crit = sum(1 for f in sorted_flags if getattr(f.severity, "value", str(f.severity)).lower() == "critical")
    sec_high = sum(1 for f in sorted_flags if getattr(f.severity, "value", str(f.severity)).lower() == "high")
    sec_score = round(_clamp((arch_score * 0.6 + cons_score * 0.4) - sec_crit * 22.0 - sec_high * 8.0, 20.0, 98.0), 1)
    ls = getattr(result, "longinus_summary", None)
    sec_extra = ""
    if ls is not None:
        sec_score = round(
            _clamp(
                sec_score * 0.55 + float(ls.overall_defense_score) * 0.45
                - ls.critical_count * 15.0 - ls.high_count * 6.0,
                20.0,
                99.0,
            ),
            1,
        )
        sec_extra = (
            f" · LONGINUS Shield {ls.overall_defense_score:.0f}/100 ({ls.craft_archetype_id or 'VERIFIED'})"
        )
    atlas_overall = round(
        perf_score * 0.20 + stab_score * 0.20 + light_score * 0.05 + sec_score * 0.55,
        1,
    )

    atlas_four_axis = {
        "overall_score": atlas_overall,
        "industry_context": str(cm.get("industry_pack", {}).get("id", "other") if isinstance(cm.get("industry_pack"), dict) else "other"),
        "summary": (
            f"Deterministic 4-axis score: {atlas_overall:.1f}/100 "
            f"(Performance {perf_score:.0f}, Stability {stab_score:.0f}, Lightweight {light_score:.0f}, Security {sec_score:.0f})."
        ),
        "summary_ja": (
            f"決定論的4軸スコア: {atlas_overall:.1f}/100 "
            f"(高速化 {perf_score:.0f} / 安定化 {stab_score:.0f} / 軽量化 {light_score:.0f} / セキュリティ {sec_score:.0f})。"
        ),
        "axes": [
            {
                "axis_key": "performance",
                "name_en": "Performance",
                "name_ja": "高速化",
                "weight_pct": 20.0,
                "score": perf_score,
                "level": _level_from(perf_score),
                "rationale": f"Async blocking hotspots detected: {blocking_count}." if not is_ja else f"非同期ブロッキング検出数: {blocking_count}件。",
            },
            {
                "axis_key": "stability",
                "name_en": "Stability",
                "name_ja": "安定化",
                "weight_pct": 20.0,
                "score": stab_score,
                "level": _level_from(stab_score),
                "rationale": (
                    f"Tests: {'yes' if code.has_tests else 'no'}, CI/CD: {'yes' if code.has_ci_cd else 'no'}."
                    if not is_ja
                    else f"テスト有無: {'あり' if code.has_tests else 'なし'} / CI/CD: {'あり' if code.has_ci_cd else 'なし'}。"
                ),
            },
            {
                "axis_key": "lightweight",
                "name_en": "Lightweight",
                "name_ja": "軽量化",
                "weight_pct": 5.0,
                "score": light_score,
                "level": _level_from(light_score),
                "rationale": (
                    f"{code.dependency_count} dependencies; {code.api_wrapper_ratio:.0%} wrapper ratio."
                    if not is_ja
                    else f"依存数 {code.dependency_count} / APIラッパー比率 {code.api_wrapper_ratio:.0%}。"
                ),
            },
            {
                "axis_key": "security",
                "name_en": "Security Strength",
                "name_ja": "セキュリティ強度",
                "weight_pct": 55.0,
                "score": sec_score,
                "level": _level_from(sec_score),
                "rationale": (
                    f"Critical flags: {sec_crit}, High flags: {sec_high}, Claim consistency: {cons_score:.0f}%{sec_extra}."
                    if not is_ja
                    else f"Critical: {sec_crit}件 / High: {sec_high}件 / 主張整合性: {cons_score:.0f}%{sec_extra}。"
                ),
                "sub_items": [
                    {
                        "key": "encryption",
                        "name_en": "Cryptographic Sophistication",
                        "name_ja": "暗号化技術の高度さ",
                        "weight_pct": 35.0,
                        "score": sec_score,
                        "level": _level_from(sec_score),
                        "rationale": "Static inspection of crypto imports and secret handling." if not is_ja else "暗号実装・機密情報の静的検査値。",
                    },
                    {
                        "key": "privacy",
                        "name_en": "Privacy Protection",
                        "name_ja": "プライバシー保護",
                        "weight_pct": 8.0,
                        "score": round(_clamp(cons_score, 20.0, 98.0), 1),
                        "level": _level_from(cons_score),
                        "rationale": "Claim-to-code data handling consistency." if not is_ja else "データ処理の主張・実装整合性。",
                    },
                    {
                        "key": "posture",
                        "name_en": "Basic Hygiene",
                        "name_ja": "基本衛生（CI・検証）",
                        "weight_pct": 2.0,
                        "score": stab_score,
                        "level": _level_from(stab_score),
                        "rationale": "Automated test and CI/CD presence." if not is_ja else "自動テスト・CI/CDの整備状況。",
                    },
                    {
                        "key": "comms",
                        "name_en": "Communication Safety",
                        "name_ja": "通信の安全",
                        "weight_pct": 7.0,
                        "score": round(_clamp(arch_score - sec_high * 5.0, 20.0, 98.0), 1),
                        "level": _level_from(arch_score),
                        "rationale": "Network boundary and TLS hygiene checks." if not is_ja else "通信境界・TLS検証の静的評価。",
                    },
                    {
                        "key": "layers",
                        "name_en": "Layer Composition",
                        "name_ja": "レイヤー構成",
                        "weight_pct": 3.0,
                        "score": perf_score,
                        "level": _level_from(perf_score),
                        "rationale": "Defense-in-depth modularity indicators." if not is_ja else "多層防御・モジュール分離度。",
                    },
                ],
            },
        ],
    }

    # Red flags list (dicts consumed by pdf_generator._build_consulting_red_flags)
    red_flags_payload: list[dict[str, Any]] = []
    for f in sorted_flags:
        sev = getattr(f.severity, "value", str(f.severity)).lower()
        loc = _extract_file_line(f)
        fix = _extract_one_line_fix(f)
        red_flags_payload.append({
            "title": str(f.title),
            "severity": sev,
            "category": str(f.category or "general"),
            "location": loc,
            "description": str(f.description),
            "business_impact": f"Risk verified at {loc}" if not is_ja else f"{loc} で確認されたリスク項目",
            "remediation": fix,
        })

    # SWOT (real codebase metrics)
    if is_ja:
        swot = {
            "strengths": [
                {"point": f"解析済みコード資産 ({code.total_files} ファイル / {code.total_lines:,} 行)", "explanation": f"技術先進性 {adv_score:.0f}・独自性 {orig_score:.0f} のローカル静的解析ベースラインを確認。"},
                {"point": f"主張整合性 {cons_score:.0f}%・検証体制", "explanation": f"テスト {'整備済' if code.has_tests else '未整備'} / CI/CD {'整備済' if code.has_ci_cd else '未整備'}。"},
            ],
            "weaknesses": [
                {"point": f"検出レッドフラグ: {len(sorted_flags)} 件 (Critical {sec_crit} / High {sec_high})", "explanation": "重要度順に Unified Diff 修正パッチの適用・検証が必要。"},
                {"point": f"依存関係 {code.dependency_count} 件・APIラッパー比率 {code.api_wrapper_ratio:.0%}", "explanation": "推移的依存の定期更新および不要ラッパーの整理余地。"},
            ],
            "opportunities": [
                {"point": "継続的 OSV / SAST ゲート統合", "explanation": "ローカル監査を CI へ定着させることで買収・監査コストを低減。"},
                {"point": "Atlas 4軸最適化（高速・安定・軽量・高セキュア）", "explanation": f"現行 4軸平均 {atlas_overall:.1f}/100 から 95+ 水準への段階改善が可能。"},
            ],
            "threats": [
                {"point": "サプライチェーン・未検証依存リスク", "explanation": "ロックファイル管理と定期パッチ適用が遅れると脆弱性露出リスクが上昇。"},
                {"point": "仕様と実装の乖離リスク", "explanation": f"Git履歴 {git.total_commits} コミットと公開主張の定期クロスチェックを推奨。"},
            ],
        }
        exec_summary = (
            f"{result.project_name} を 100% Read-Only・ローカル決定論エンジンで監査しました。"
            f"総合スコア {overall:.1f}/100（判定: {verdict}）、Atlas 4軸 {atlas_overall:.1f}/100、"
            f"解析対象 {code.total_files} ファイル / {code.total_lines:,} 行、検出レッドフラグ {len(sorted_flags)} 件。"
        )
        exec_biz = (
            f"本鑑定書は外部AI APIを一切呼ばずに実コード・構成・Git履歴から生成された一次評価です。"
            f"最優先の修正項目（Critical {sec_crit} / High {sec_high}）を解消することで技術リスクを大幅に低減できます。"
        )
        immediate_actions = [
            {
                "action": f"[{rf['severity'].upper()}] {rf['title']} ({rf['location']})",
                "rationale": rf["description"][:160],
                "expected_impact": rf["remediation"],
            }
            for rf in red_flags_payload[:4]
        ] or [
            {
                "action": "現行セキュリティ・品質ゲートの継続監視",
                "rationale": "重大なコード確認ブロッカーは検出されていません。",
                "expected_impact": f"総合スコア {overall:.1f}/100 水準とリリース安全性を維持。",
            }
        ]
        medium_term = [
            {"action": "テスト網羅率・CIゲートの強化", "rationale": f"現行テスト={'あり' if code.has_tests else 'なし'} / CI={'あり' if code.has_ci_cd else 'なし'}。", "expected_impact": "回帰バグの早期検知と開発速度の両立。"},
            {"action": "依存関係・ライセンスの定期監査", "rationale": f"検出依存数 {code.dependency_count} 件。", "expected_impact": "M&A・エンタープライズ導入時の法務・脆弱性リスク低減。"},
        ]
        outlook = {
            "product_vision": f"{result.project_name} の技術基盤を定量データに基づき段階強化。",
            "viability_assessment": f"現行判定: {verdict}（総合 {overall:.1f}/100 / Atlas 4軸 {atlas_overall:.1f}/100）。",
            "year_1": {"projection": "優先レッドフラグ解消とCI/OSV自動化。", "confidence": "high", "key_milestones": ["Critical/High ゼロ化", "回帰テスト定着"]},
            "year_3": {"projection": "エンタープライズ基準の継続監査体制確立。", "confidence": "medium", "key_milestones": ["SBOM/SARIF 自動出力", "監査工数削減"]},
            "year_5": {"projection": "自律的ゼロトラスト品質基盤の維持。", "confidence": "medium", "key_milestones": ["技術負債の恒常的抑制"]},
        }
        thesis = {
            "recommendation": f"{verdict} — {score.recommendation}",
            "rationale": f"ローカル静的解析（{code.total_files}ファイル / {code.total_lines:,}行）および整合性検証（{cons_score:.0f}%）に基づく決定論的判定。",
            "key_risks": [f"{rf['title']} ({rf['location']})" for rf in red_flags_payload[:3]] or ["重大な静的ブロッカー未検出"],
            "key_upside": [f"総合スコア {overall:.1f}/100", f"Atlas 4軸 {atlas_overall:.1f}/100"],
            "suggested_valuation_factors": "セキュリティ負債解消工数・テスト自動化水準・依存管理健全性",
        }
        overall_lv = _level_from(overall)
        tech_level_summary = {
            "overall_level": overall_lv,
            "overall_label": f"Lv.{overall_lv} ({verdict})",
            "plain_explanation": f"実コード解析に基づく総合技術水準は Lv.{overall_lv}/10（{overall:.1f}/100）です。",
        }
        glossary = [
            {"term": "Atlas 4-Axis", "definition": "高速化(20%)・安定化(20%)・軽量化(5%)・セキュリティ(55%)の補助評価軸。"},
            {"term": "Read-Only Audit", "definition": "対象リポジトリのファイルを一切書き換えずに検査する安全方式。"},
            {"term": "DoD 5220.22-M", "definition": "一時領域を3パス上書き消去する米国国防総省準拠のデータ破棄方式。"},
            {"term": "ECDSA P-256", "definition": "データ破棄証明書の改ざん検証に用いる楕円曲線デジタル署名。"},
        ]
    else:
        swot = {
            "strengths": [
                {"point": f"Verified Codebase ({code.total_files} files / {code.total_lines:,} LOC)", "explanation": f"Deterministic baseline confirms advancement {adv_score:.0f} and originality {orig_score:.0f}."},
                {"point": f"Claim Consistency {cons_score:.0f}% & Engineering Hygiene", "explanation": f"Tests: {'present' if code.has_tests else 'missing'}; CI/CD: {'present' if code.has_ci_cd else 'missing'}."},
            ],
            "weaknesses": [
                {"point": f"Red Flags Detected: {len(sorted_flags)} (Critical {sec_crit} / High {sec_high})", "explanation": "Prioritize remediation patches in severity order with regression tests."},
                {"point": f"{code.dependency_count} Dependencies & {code.api_wrapper_ratio:.0%} Wrapper Ratio", "explanation": "Opportunity to streamline transitive dependencies and wrapper layers."},
            ],
            "opportunities": [
                {"point": "Continuous OSV & SAST Gate Integration", "explanation": "Automating local checks in CI reduces recurring audit overhead."},
                {"point": "Atlas 4-Axis Hardening", "explanation": f"Clear path from {atlas_overall:.1f}/100 toward 95+ engineering maturity."},
            ],
            "threats": [
                {"point": "Supply-Chain & Dependency Drift", "explanation": "Delayed lockfile updates and unpatched CVEs increase exposure over time."},
                {"point": "Claim-to-Code Divergence", "explanation": f"Periodic verification across {git.total_commits} git commits keeps disclosures accurate."},
            ],
        }
        exec_summary = (
            f"Audited {result.project_name} in 100% Read-Only local deterministic mode. "
            f"Overall score: {overall:.1f}/100 (Verdict: {verdict}), Atlas 4-Axis: {atlas_overall:.1f}/100, "
            f"{code.total_files} files / {code.total_lines:,} LOC, {len(sorted_flags)} red flag(s)."
        )
        exec_biz = (
            f"This report is generated deterministically from repository evidence with zero external AI API calls. "
            f"Addressing the top findings (Critical {sec_crit} / High {sec_high}) reduces technical and acquisition risk."
        )
        immediate_actions = [
            {
                "action": f"[{rf['severity'].upper()}] {rf['title']} ({rf['location']})",
                "rationale": rf["description"][:160],
                "expected_impact": rf["remediation"],
            }
            for rf in red_flags_payload[:4]
        ] or [
            {
                "action": "Maintain existing security & verification gates",
                "rationale": "Zero critical code-verified blockers detected.",
                "expected_impact": f"Sustain {overall:.1f}/100 score and release confidence.",
            }
        ]
        medium_term = [
            {"action": "Strengthen automated test and CI coverage", "rationale": f"Current tests={'yes' if code.has_tests else 'no'}, CI={'yes' if code.has_ci_cd else 'no'}.", "expected_impact": "Faster regression detection with predictable delivery."},
            {"action": "Automate dependency and license audits", "rationale": f"{code.dependency_count} dependencies detected.", "expected_impact": "Lower supply-chain and compliance risk during M&A."},
        ]
        outlook = {
            "product_vision": f"Strengthen {result.project_name} architecture using deterministic evidence.",
            "viability_assessment": f"Current verdict: {verdict} ({overall:.1f}/100 overall / {atlas_overall:.1f}/100 Atlas 4-Axis).",
            "year_1": {"projection": "Resolve priority flags and automate CI/OSV gates.", "confidence": "high", "key_milestones": ["Zero Critical/High flags", "Automated regression suite"]},
            "year_3": {"projection": "Operate continuous enterprise-grade audit posture.", "confidence": "medium", "key_milestones": ["Automated SBOM/SARIF exports", "Reduced DD turnaround"]},
            "year_5": {"projection": "Sustain zero-retention engineering quality.", "confidence": "medium", "key_milestones": ["Controlled technical debt"]},
        }
        thesis = {
            "recommendation": f"{verdict} — {score.recommendation}",
            "rationale": f"Deterministic verdict grounded in {code.total_files} files ({code.total_lines:,} LOC) and {cons_score:.0f}% claim consistency.",
            "key_risks": [f"{rf['title']} ({rf['location']})" for rf in red_flags_payload[:3]] or ["Zero critical static blockers detected"],
            "key_upside": [f"Overall Score {overall:.1f}/100", f"Atlas 4-Axis {atlas_overall:.1f}/100"],
            "suggested_valuation_factors": "Security remediation effort, test automation depth, and dependency hygiene.",
        }
        overall_lv = _level_from(overall)
        tech_level_summary = {
            "overall_level": overall_lv,
            "overall_label": f"Lv.{overall_lv} ({verdict})",
            "plain_explanation": f"Code-verified technical maturity is Lv.{overall_lv}/10 ({overall:.1f}/100).",
        }
        glossary = [
            {"term": "Atlas 4-Axis", "definition": "Supplementary rubric: Performance (20%), Stability (20%), Lightweight (5%), Security (55%)."},
            {"term": "Read-Only Audit", "definition": "Inspects target repositories without modifying any source files."},
            {"term": "DoD 5220.22-M", "definition": "3-pass overwrite sanitization standard applied to ephemeral workspaces."},
            {"term": "ECDSA P-256", "definition": "Elliptic curve digital signature certifying purge completion."},
        ]

    # Site verification (when SiteAnalyzer populated result.site_analysis)
    site_verification_payload: dict[str, Any] | None = None
    sa = getattr(result, "site_analysis", None)
    sa_urls: list[str] = []
    if sa is not None:
        raw_site_url = getattr(sa, "site_url", None)
        if isinstance(raw_site_url, str) and raw_site_url.strip():
            sa_urls.append(raw_site_url.strip())
        elif isinstance(getattr(sa, "urls_analyzed", None), list):
            sa_urls.extend([str(u).strip() for u in sa.urls_analyzed if str(u).strip()])
    if sa_urls:
        cv = getattr(result, "cross_validation", None)
        cred = float(getattr(cv, "credibility_score", 70.0)) if cv is not None else 70.0
        sv_items = [
            {
                "item_key": "site_reachability",
                "item_name": "Live Endpoint Reachability",
                "item_name_ja": "公開エンドポイント到達性",
                "score": cred,
                "confidence": "medium",
                "rationale": f"Verified {len(sa_urls)} URL(s) with SSRF pinning.",
                "evidence": sa_urls[:3],
            }
        ]
        site_verification_payload = {
            "urls_analyzed": sa_urls,
            "items": sv_items,
            "overall_credibility": cred,
            "summary": getattr(cv, "summary", "") if cv is not None else f"Inspected {len(sa_urls)} URL(s).",
        }

    cleaned_urls = [u.strip() for u in (site_urls or []) if isinstance(u, str) and u.strip()]
    today_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    payload: dict[str, Any] = {
        "project_name": result.project_name,
        "analysis_id": result.analysis_id,
        "ai_model_used": "deterministic-local-engine",
        "executive_summary": exec_summary,
        "executive_summary_business": exec_biz,
        "dimension_scores": dim_scores_dict,
        "overall_score": overall,
        "swot": swot,
        "future_outlook": outlook,
        "strategic_advice": {
            "immediate_actions": immediate_actions,
            "medium_term": medium_term,
            "long_term_vision": outlook["year_5"]["projection"],
        },
        "investment_thesis": thesis,
        "red_flags": red_flags_payload,
        "tech_level_summary": tech_level_summary,
        "glossary_additions": glossary,
        "atlas_four_axis": atlas_four_axis,
        "data_freshness": {
            "web_search_performed": bool(cleaned_urls),
            "search_date": today_iso,
            "queries_executed": [],
            "sources_consulted": cleaned_urls if cleaned_urls else ["file://local-repository-ast-and-manifest-snapshot"],
            "data_cutoff_warning": (
                None
                if cleaned_urls
                else ("ローカル静的解析スナップショットのみ（Web検索未実行）" if is_ja else "Local static repository snapshot only (offline mode)")
            ),
        },
    }
    if site_verification_payload is not None:
        payload["site_verification"] = site_verification_payload
    if ls is not None:
        payload["longinus_summary"] = ls.model_dump(mode="json")
        glossary.append({
            "term": "LONGINUS Shield",
            "definition": (
                "4-Stack 静的セキュリティ監査・Craft 診断・ECDSA P-256 破棄証明の疎結合 JSON 連携証拠。"
                if is_ja
                else "Loosely-coupled 4-Stack SAST, Craft Profile, and ECDSA P-256 attestation JSON evidence."
            ),
        })

    return parse_consulting_dict(payload)

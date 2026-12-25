"""Cross-reference consistency checker between documentation claims and code."""

from __future__ import annotations

import re
from pathlib import PurePosixPath

from due_diligence_engine.models import (
    CodeAnalysisResult,
    ConsistencyResult,
    DocAnalysisResult,
    RedFlag,
    Severity,
)


_NEGATED_TECH_RE = re.compile(
    r"(?:\bno\b|\bnot\b|\bwithout\b|\black(?:s|ing)?\b|\bzero\b|\bmissing\b|\bnever\b|\bskip(?:s|ping)?\b)"
    r"[^.:\n]{0,30}\b(?:ci/cd|continuous\s+integration|github\s+actions|"
    r"unit\s+tests?|integration\s+tests?|tests?\s+suite|pytest|jest)\b",
    re.IGNORECASE,
)
_LEGAL_PATENT_BOILERPLATE_RE = re.compile(
    r"\b(?:patent\s+(?:license|litigation|claims|grant)|apache\s+license)\b",
    re.IGNORECASE,
)


class ConsistencyAnalyzer:
    """Cross-references documentation claims against code evidence."""

    def analyze(
        self,
        code_result: CodeAnalysisResult,
        doc_result: DocAnalysisResult,
    ) -> ConsistencyResult:
        """Check consistency between what docs claim and what code shows.

        Args:
            code_result: Results from code analysis.
            doc_result: Results from document analysis.

        Returns:
            ConsistencyResult with verified/unverified claims and contradictions.
        """
        result = ConsistencyResult()

        self._check_test_claims(code_result, doc_result, result)
        self._check_architecture_claims(code_result, doc_result, result)
        self._check_crypto_and_zk_claims(code_result, doc_result, result)
        self._check_ci_claims(code_result, doc_result, result)
        self._check_scale_claims(code_result, doc_result, result)
        self._check_proprietary_claims(code_result, doc_result, result)

        # Deduplicate while preserving order
        result.verified_claims = list(dict.fromkeys(result.verified_claims))
        result.unverified_claims = list(dict.fromkeys(result.unverified_claims))
        result.contradictions = list(dict.fromkeys(result.contradictions))

        # Compute consistency score
        total = (
            len(result.verified_claims)
            + len(result.unverified_claims)
            + len(result.contradictions)
        )
        if total > 0:
            result.consistency_score = (
                len(result.verified_claims) / total * 100
            )
        else:
            result.consistency_score = 85.0 if code_result.has_documentation else 50.0

        # Overall contradiction flag
        if len(result.contradictions) >= 3:
            result.red_flags.append(
                RedFlag(
                    category="consistency",
                    title="Multiple documentation contradictions",
                    description=(
                        f"Found {len(result.contradictions)} contradictions between "
                        f"documentation claims and actual codebase evidence."
                    ),
                    severity=Severity.CRITICAL,
                    evidence=result.contradictions[:5],
                )
            )

        return result

    def _check_test_claims(
        self,
        code: CodeAnalysisResult,
        docs: DocAnalysisResult,
        result: ConsistencyResult,
    ) -> None:
        """Verify claims about testing."""
        test_pattern = re.compile(
            r"\b(?:unit\s+test\w*|integration\s+test\w*|tests?\s+suite|tests?\s+coverage|pytest|jest|end-to-end\s+test\w*)\b",
            re.IGNORECASE,
        )
        test_claims = [
            c for c in docs.technical_claims
            if test_pattern.search(c) and not _NEGATED_TECH_RE.search(c)
        ]

        for claim in test_claims:
            if code.has_tests:
                result.verified_claims.append(f"Testing claim verified: {claim[:80]}")
            else:
                result.contradictions.append(
                    f"Claims testing but no tests found: {claim[:80]}"
                )
                result.red_flags.append(
                    RedFlag(
                        category="consistency",
                        title="Test claim contradicted by code",
                        description=f"Documentation claims testing capability but no test files exist.",
                        severity=Severity.HIGH,
                        evidence=[claim[:200]],
                    )
                )

    def _check_architecture_claims(
        self,
        code: CodeAnalysisResult,
        docs: DocAnalysisResult,
        result: ConsistencyResult,
    ) -> None:
        """Verify architecture-related claims."""
        microservice_claims = [
            c for c in docs.architecture_claims
            if re.search(r"microservice|distributed|scalable", c, re.IGNORECASE)
        ]

        for claim in microservice_claims:
            # If claiming microservices but only a few files, flag it
            if code.total_files < 20:
                result.contradictions.append(
                    f"Claims distributed architecture but codebase has only "
                    f"{code.total_files} files: {claim[:80]}"
                )
            else:
                result.unverified_claims.append(
                    f"Architecture claim needs manual verification: {claim[:80]}"
                )

    def _check_crypto_and_zk_claims(
        self,
        code: CodeAnalysisResult,
        docs: DocAnalysisResult,
        result: ConsistencyResult,
    ) -> None:
        """Cross-verify E2EE and zero-knowledge claims against AST-verified cryptographic primitives."""
        crypto_claim_re = re.compile(
            r"(?:end-to-end|E2E)\s+(?:encrypted|encryption)|(?:zero-knowledge|homomorphic)\s+(?:proof|encryption)",
            re.IGNORECASE,
        )
        matched_claims = [c for c in docs.architecture_claims if crypto_claim_re.search(c)]
        if not matched_claims:
            return
        crypto_signals = code.complexity_metrics.get("crypto_signals", [])
        for claim in matched_claims:
            if crypto_signals:
                result.verified_claims.append(f"Cryptographic claim backed by code primitives: {claim[:80]}")
            else:
                result.contradictions.append(
                    f"Claims E2EE/zero-knowledge cryptography but zero cryptographic primitives found in code: {claim[:80]}"
                )
                result.red_flags.append(
                    RedFlag(
                        category="consistency",
                        title="Cryptographic / E2EE claim contradicted by code",
                        description=(
                            "Documentation claims end-to-end encryption or zero-knowledge proofs, "
                            "but zero verified cryptographic primitives exist in non-comment source code."
                        ),
                        severity=Severity.CRITICAL,
                        evidence=[claim[:200]],
                    )
                )

    def _check_ci_claims(
        self,
        code: CodeAnalysisResult,
        docs: DocAnalysisResult,
        result: ConsistencyResult,
    ) -> None:
        """Verify CI/CD claims."""
        ci_pattern = re.compile(
            r"\b(?:ci/cd|continuous\s+integration|continuous\s+delivery|github\s+actions)\b",
            re.IGNORECASE,
        )
        ci_claims = [
            c for c in docs.technical_claims
            if ci_pattern.search(c) and not _NEGATED_TECH_RE.search(c)
        ]

        for claim in ci_claims:
            if code.has_ci_cd:
                result.verified_claims.append(f"CI/CD claim verified: {claim[:80]}")
            else:
                result.contradictions.append(
                    f"Claims CI/CD but no pipeline config found: {claim[:80]}"
                )

    def _check_scale_claims(
        self,
        code: CodeAnalysisResult,
        docs: DocAnalysisResult,
        result: ConsistencyResult,
    ) -> None:
        """Verify scalability claims against code evidence."""
        scale_claims = [
            c for c in docs.performance_claims
            if re.search(r"\d+[kKmM]\+?\s*(user|request|transaction)", c, re.IGNORECASE)
        ]

        deployment_pattern = re.compile(
            r"(?:^|[/.\s_-])(?:docker|dockerfile|compose|kubernetes|k8s|helm|"
            r"terraform|workflows?|ci|cd|deploy|deployment|fly|vercel|netlify|"
            r"procfile|cloudbuild|render|jenkinsfile|azure-pipelines|travis)"
            r"(?:$|[/.\s_-])",
            re.IGNORECASE,
        )
        files = code.complexity_metrics.get("files", [])
        infra_indicators = code.has_ci_cd
        if isinstance(files, list):
            for entry in files:
                if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
                    continue
                path = PurePosixPath(entry["path"].replace("\\", "/").lower())
                is_config = (
                    path.suffix in {".yaml", ".yml", ".json", ".toml", ".tf", ".tfvars", ".sh"}
                    or path.name in {"dockerfile", "procfile", "jenkinsfile"}
                    or path.name.startswith(("dockerfile.", "procfile."))
                )
                if is_config and (deployment_pattern.search(str(path)) or path.suffix in {".tf", ".tfvars"}):
                    infra_indicators = True
                    break

        for claim in scale_claims:
            if not infra_indicators:
                result.unverified_claims.append(
                    f"Scale claim unverifiable from code alone: {claim[:80]}"
                )

    def _check_proprietary_claims(
        self,
        code: CodeAnalysisResult,
        docs: DocAnalysisResult,
        result: ConsistencyResult,
    ) -> None:
        """Verify proprietary technology claims."""
        proprietary_claims = [
            c for c in docs.architecture_claims
            if re.search(r"proprietary|custom|novel|patent", c, re.IGNORECASE)
            and not _LEGAL_PATENT_BOILERPLATE_RE.search(c)
        ]

        for claim in proprietary_claims:
            if code.api_wrapper_ratio > 0.5:
                result.contradictions.append(
                    f"Claims proprietary tech but high API wrapper ratio "
                    f"({code.api_wrapper_ratio:.0%}): {claim[:80]}"
                )
                result.red_flags.append(
                    RedFlag(
                        category="consistency",
                        title="Proprietary claim vs API wrapper evidence",
                        description=(
                            f"Documentation claims proprietary technology, but "
                            f"{code.api_wrapper_ratio:.0%} of code files are API wrappers."
                        ),
                        severity=Severity.CRITICAL,
                        evidence=[claim[:200]],
                    )
                )
            else:
                result.unverified_claims.append(
                    f"Proprietary claim needs deeper review: {claim[:80]}"
                )

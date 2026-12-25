"""Document claim extraction and analysis."""

from __future__ import annotations

import re
from pathlib import PurePosixPath

from due_diligence_engine.config import detect_prompt_injection
from due_diligence_engine.ingest.secure_loader import SecureLoader
from due_diligence_engine.models import DocAnalysisResult, RedFlag, Severity


# Patterns for extracting specific types of claims
PERFORMANCE_CLAIM_PATTERNS = [
    r"\d+x\s+(faster|improvement|speedup|better)",
    r"\d+%\s+(faster|reduction|improvement|accuracy)",
    r"(sub-second|millisecond|real-time|instant)\s+(response|latency|processing)",
    r"(handles|processes|supports)\s+\d+[kKmMbB]?\+?\s+(requests|users|transactions)",
    r"\d+\.\d+%\s+accuracy",
]

ARCHITECTURE_CLAIM_PATTERNS = [
    r"(proprietary|custom|novel)\s+(algorithm|model|architecture|engine|framework)",
    r"\b(?:patented|patent-pending|patent\s+pending|proprietary\s+patent)\b",
    r"(end-to-end|E2E)\s+(encrypted|encryption)",
    r"(zero-knowledge|homomorphic|federated)\s+(proof|encryption|learning)",
    r"(microservice|serverless|distributed)\s+architecture",
]

BUZZWORD_PATTERNS = [
    r"\b(revolutionary|groundbreaking|disruptive|paradigm.shift|world.class)\b",
    r"\b(AI.powered|AI.driven|AI.native|AI.first)\b",
    r"\b(blockchain|web3|metaverse|quantum)\b",
]

_PROSE_DOC_EXTENSIONS = {".md", ".txt", ".rst", ".pdf", ".docx"}
_EXCLUDED_DOC_DIRS = {
    ".agents", ".claude", ".codex", ".gemini", ".github", ".circleci",
    "tests", "test", "fixtures", ".dde_handoff",
}
_EXCLUDED_DOC_PREFIXES = (
    "license", "notice", "copying", "patent", "patents", "third_party",
    "third-party", "changelog", "changes", "history", "contributing",
    "code_of_conduct", "code-of-conduct", "security", "agents", "claude", "atlas",
)
_BOX_ART_CHARS = ("│", "┌", "└", "├", "┏", "┗")
_LOCALIZED_README_RE = re.compile(r"^readme\.[a-z]{2}(?:-[a-z0-9]{2,4})?\.md$", re.IGNORECASE)


def _is_claim_source_doc(rel_path: str, lower_paths: set[str]) -> bool:
    """Return True if a doc file represents product prose rather than legal/meta/test files."""
    p = PurePosixPath(rel_path.replace("\\", "/"))
    if p.suffix.lower() not in _PROSE_DOC_EXTENSIONS:
        return False
    parts_lower = [part.lower() for part in p.parts]
    if any(seg in _EXCLUDED_DOC_DIRS for seg in parts_lower[:-1]):
        return False
    name_lower = p.name.lower()
    stem_lower = p.stem.lower()
    if stem_lower in _EXCLUDED_DOC_PREFIXES or any(
        name_lower.startswith((f"{pfx}.", f"{pfx}-", f"{pfx}_"))
        for pfx in _EXCLUDED_DOC_PREFIXES
    ):
        return False
    if _LOCALIZED_README_RE.match(name_lower):
        sibling_readme = (
            f"{'/'.join(parts_lower[:-1])}/readme.md" if len(parts_lower) > 1 else "readme.md"
        )
        if sibling_readme in lower_paths:
            return False
    return True


class DocAnalyzer:
    """Analyzes documentation and pitch materials for claims."""

    def __init__(self, loader: SecureLoader) -> None:
        self._loader = loader

    def analyze(self) -> DocAnalysisResult:
        """Extract and categorize claims from all documentation.

        Returns:
            DocAnalysisResult with categorized claims and red flags.
        """
        result = DocAnalysisResult()
        doc_files = self._loader.get_doc_files()
        lower_paths = {str(entry["path"]).replace("\\", "/").lower() for entry in doc_files}
        total_prose_chars = 0

        for entry in doc_files:
            try:
                content = self._loader.read_file(entry["path"])
            except (FileNotFoundError, UnicodeDecodeError):
                continue

            # Mossad Counter-Deception: scan ALL doc files (including LICENSE/AGENTS/tests)
            # for adversarial indirect prompt injection.
            pi_hits = detect_prompt_injection(content)
            if pi_hits:
                result.red_flags.append(
                    RedFlag(
                        category="adversarial_prompt_injection",
                        title=f"Adversarial prompt-injection directive in {entry['path']}",
                        description=(
                            f"Documentation file {entry['path']} contains instructions attempting to override "
                            f"due diligence rubrics or force synthetic verdicts."
                        ),
                        severity=Severity.CRITICAL,
                        file_path=str(entry["path"]),
                        evidence=pi_hits[:5],
                    )
                )

            if _is_claim_source_doc(str(entry["path"]), lower_paths):
                total_prose_chars += len(content.strip())
                self._extract_claims(content, entry["path"], result)

        self._generate_red_flags(result, has_prose_docs=(total_prose_chars >= 50))
        return result

    def _extract_claims(
        self, content: str, path: str, result: DocAnalysisResult
    ) -> None:
        """Extract technical, performance, and architecture claims from text."""
        lines = content.splitlines()
        in_fence = False
        seen_perf = {c.lower() for c in result.performance_claims}
        seen_arch = {c.lower() for c in result.architecture_claims}
        seen_tech = {c.lower() for c in result.technical_claims}

        for i, line in enumerate(lines):
            line_stripped = line.strip()
            if not line_stripped:
                continue

            if line_stripped.startswith(("```", "~~~")):
                in_fence = not in_fence
                continue
            if in_fence or any(ch in line_stripped for ch in _BOX_ART_CHARS):
                continue
            if line_stripped.startswith(("> $", "> #", "$ ")):
                continue

            norm = re.sub(r"\s+", " ", line_stripped).lower()

            # Performance claims
            for pattern in PERFORMANCE_CLAIM_PATTERNS:
                if re.search(pattern, line_stripped, re.IGNORECASE):
                    if norm not in seen_perf:
                        seen_perf.add(norm)
                        result.performance_claims.append(line_stripped)
                        result.claims.append({
                            "type": "performance",
                            "text": line_stripped,
                            "source": f"{path}:{i + 1}",
                        })
                    break

            # Architecture claims
            for pattern in ARCHITECTURE_CLAIM_PATTERNS:
                if re.search(pattern, line_stripped, re.IGNORECASE):
                    if norm not in seen_arch:
                        seen_arch.add(norm)
                        result.architecture_claims.append(line_stripped)
                        result.claims.append({
                            "type": "architecture",
                            "text": line_stripped,
                            "source": f"{path}:{i + 1}",
                        })
                    break

            # General technical claims (sentences with technical keywords)
            if _is_technical_claim(line_stripped):
                if norm not in seen_tech:
                    seen_tech.add(norm)
                    result.technical_claims.append(line_stripped)
                    result.claims.append({
                        "type": "technical",
                        "text": line_stripped,
                        "source": f"{path}:{i + 1}",
                    })

    def _generate_red_flags(
        self,
        result: DocAnalysisResult,
        *,
        has_prose_docs: bool = True,
    ) -> None:
        """Generate red flags from document analysis."""
        # Excessive buzzwords
        all_text = " ".join(c["text"] for c in result.claims)
        buzzword_count = sum(
            len(re.findall(p, all_text, re.IGNORECASE))
            for p in BUZZWORD_PATTERNS
        )
        if buzzword_count > 10:
            result.findings.append(
                f"Found {buzzword_count} marketing/buzzword terms across documentation (informational only)."
            )

        # Unsubstantiated performance claims
        unquantified = [
            c for c in result.performance_claims
            if not re.search(r"\d", c)
        ]
        if len(unquantified) > 3:
            result.red_flags.append(
                RedFlag(
                    category="documentation",
                    title="Unquantified performance claims",
                    description=(
                        f"{len(unquantified)} performance claims lack specific numbers "
                        f"or benchmarks."
                    ),
                    severity=Severity.MEDIUM,
                    evidence=unquantified[:5],
                )
            )

        # Proprietary tech claims without evidence
        proprietary_claims = [
            c for c in result.architecture_claims
            if re.search(r"proprietary|custom|novel", c, re.IGNORECASE)
        ]
        if len(proprietary_claims) > 0:
            result.findings.append(
                f"Found {len(proprietary_claims)} proprietary technology claims "
                f"that should be verified against codebase."
            )

        # No documentation at all
        if len(result.claims) == 0 and not has_prose_docs:
            result.red_flags.append(
                RedFlag(
                    category="documentation",
                    title="No meaningful documentation",
                    description="No technical claims or documentation found to analyze.",
                    severity=Severity.HIGH,
                )
            )


def _is_technical_claim(text: str) -> bool:
    """Heuristic: determine if a line contains a technical claim."""
    technical_keywords = [
        "algorithm", "model", "architecture", "pipeline", "engine",
        "framework", "protocol", "encryption", "latency", "throughput",
        "scalable", "distributed", "real-time", "ml", "machine learning",
        "neural", "transformer", "inference", "training",
    ]
    text_lower = text.lower()
    keyword_hits = sum(1 for kw in technical_keywords if kw in text_lower)
    # Must have at least 2 keywords and be a reasonably long sentence
    return keyword_hits >= 2 and len(text) > 30

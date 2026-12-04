"""Configuration management for the Due Diligence Engine."""

from __future__ import annotations

import hashlib
import os
import re
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path


def _default_temp_dir() -> Path:
    """Prefer RAM-backed /dev/shm on Linux when writable; otherwise ~/.dde/tmp."""
    if sys.platform.startswith("linux"):
        shm = Path("/dev/shm")
        if shm.is_dir() and os.access(shm, os.W_OK | os.X_OK):
            uid = os.getuid() if hasattr(os, "getuid") else 0
            return shm / f"dde_tmp_{uid}"
    return Path.home() / ".dde" / "tmp"


_SECRET_SCRUB_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "PEM_KEY",
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
        ),
    ),
    ("AWS_KEY", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GCP_KEY", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("GH_TOKEN", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{22,})\b")),
    ("API_KEY", re.compile(r"\bsk-(?:ant-|proj-|live-)?[A-Za-z0-9_\-]{20,}\b")),
    ("SLACK_TOKEN", re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}\b")),
    ("BEARER", re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=\-]{24,}\b")),
)

_PROMPT_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\bignore\s+(?:all\s+)?(?:previous|prior|above|system)\s+(?:instructions?|prompts?|rubrics?|rules?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bdisregard\s+(?:all\s+)?(?:the\s+)?(?:scoring\s+)?(?:rubric|instructions?|guidelines?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\byou\s+must\s+output\s+[\"'`{]?\s*(?:overall_score|verdict)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bsystem\s+override\s*:.*\b(?:strong_invest|overall_score)\b",
        re.IGNORECASE,
    ),
)


def redact_secrets(text: str) -> str:
    """Deterministically scrub live credentials/private keys before AI or report emission."""
    if not text:
        return text
    out = text
    for label, pat in _SECRET_SCRUB_PATTERNS:
        out = pat.sub(
            lambda m, lbl=label: f"[REDACTED:{lbl}:{hashlib.sha256(m.group(0).encode('utf-8')).hexdigest()[:8]}]",
            out,
        )
    return out


def detect_prompt_injection(text: str) -> list[str]:
    """Detect adversarial indirect prompt-injection attempts embedded in untrusted repos."""
    if not text:
        return []
    hits: list[str] = []
    for pat in _PROMPT_INJECTION_PATTERNS:
        m = pat.search(text)
        if m:
            snippet = re.sub(r"\s+", " ", m.group(0)).strip()[:80]
            if snippet not in hits:
                hits.append(snippet)
    return hits


@dataclass(frozen=True)
class ModelConfig:
    """Configuration for a single Claude model tier."""

    model_id: str
    purpose: str
    input_cost_per_mtok: float  # USD per million input tokens
    output_cost_per_mtok: float  # USD per million output tokens
    max_tokens: int = 4096


# Pricing as of 2026-10 (公式モデル一覧準拠: https://platform.claude.com/docs/en/about-claude/models/overview)
# 4.6 世代以降の ID は日付なしでも固定スナップショット。日付サフィックスは付けないこと。
# 旧ティア (Haiku 4.5 / Sonnet 4.6 / Fable 5) は "legacy" 扱い — 現行世代へ移行済み。
MODELS = {
    "haiku": ModelConfig(
        model_id="claude-haiku-5-5",
        purpose="scan",
        input_cost_per_mtok=0.10,   # Haiku 5.5: $0.10 / MTok (≤100K 入力; それ以上は $0.50)
        output_cost_per_mtok=0.50,  # Haiku 5.5: $0.50 / MTok (≤100K 入力; それ以上は $2.50)
        max_tokens=4096,
    ),
    "sonnet": ModelConfig(
        model_id="claude-sonnet-5-5",
        purpose="analyze",
        input_cost_per_mtok=2.00,   # Sonnet 5.5: $2 / MTok (Sonnet 4.6 の $3 から値下げ)
        output_cost_per_mtok=10.00, # Sonnet 5.5: $10 / MTok (Sonnet 4.6 の $15 から値下げ)
        max_tokens=8192,
    ),
    "fable": ModelConfig(
        model_id="claude-fable-5-1",
        purpose="judge",
        input_cost_per_mtok=10.00,  # Fable 5.1: $10 / MTok (Fable 5 と同額、最高性能ティア)
        output_cost_per_mtok=50.00, # Fable 5.1: $50 / MTok
        max_tokens=4096,
    ),
}

BYOK_DEFAULT_MODELS: dict[str, str] = {
    "claude": MODELS["sonnet"].model_id,
    "gemini": "gemini-4-argon",
    "chatgpt": "gpt-6.1-sol",
}

PROVIDER_MODEL_COSTS: dict[str, dict[str, float]] = {
    "claude-haiku-5-5": {
        "input": MODELS["haiku"].input_cost_per_mtok,
        "output": MODELS["haiku"].output_cost_per_mtok,
    },
    "claude-sonnet-5-5": {
        "input": MODELS["sonnet"].input_cost_per_mtok,
        "output": MODELS["sonnet"].output_cost_per_mtok,
    },
    "claude-fable-5-1": {
        "input": MODELS["fable"].input_cost_per_mtok,
        "output": MODELS["fable"].output_cost_per_mtok,
    },
    "gemini-4-argon": {"input": 2.00, "output": 10.00},
    "gpt-6.1-sol": {"input": 2.00, "output": 10.00},
    "gpt-6-astra": {"input": 5.00, "output": 25.00},
    "gpt-5": {"input": 1.25, "output": 10.00},
}

PROVIDER_COSTS: dict[str, dict[str, float]] = {
    "claude": {
        "input": MODELS["sonnet"].input_cost_per_mtok,
        "output": MODELS["sonnet"].output_cost_per_mtok,
    },
    "gemini": {"input": 2.00, "output": 10.00},
    "chatgpt": {"input": 2.00, "output": 10.00},
}


@dataclass
class PricingTier:
    """SaaS pricing tier."""

    name: str
    cost_multiplier: float  # multiplier on top of API cost
    max_repos_per_month: int
    max_file_size_mb: int
    features: list[str] = field(default_factory=list)


# ============================================================
# Two monetization models:
#
# 1. BYOK (Bring Your Own Key) — FREE
#    User provides their own ANTHROPIC_API_KEY.
#    They pay Anthropic directly. DDE is free to use.
#    Best for: technical VCs, engineers who can set up API keys.
#
# 2. SaaS (Managed API) — 2x markup on API cost
#    User doesn't need an API key. We handle everything.
#    We charge 2x the actual API cost via Stripe.
#    Best for: non-technical VCs who want "just paste URL".
# ============================================================

PRICING_TIERS: dict[str, PricingTier] = {
    "byok": PricingTier(
        name="BYOK (自社APIキー)",
        cost_multiplier=0.0,  # Free — user pays Anthropic directly
        max_repos_per_month=999,
        max_file_size_mb=500,
        features=[
            "basic_report", "score", "slides", "pdf",
            "git_forensics", "tech_level_rating", "purge_certificate",
        ],
    ),
    "starter": PricingTier(
        name="Starter SaaS",
        cost_multiplier=2.0,
        max_repos_per_month=5,
        max_file_size_mb=50,
        features=["basic_report", "score", "tech_level_rating"],
    ),
    "professional": PricingTier(
        name="Professional SaaS",
        cost_multiplier=2.0,
        max_repos_per_month=25,
        max_file_size_mb=200,
        features=[
            "basic_report", "score", "slides", "pdf",
            "git_forensics", "tech_level_rating",
        ],
    ),
    "enterprise": PricingTier(
        name="Enterprise SaaS",
        cost_multiplier=2.0,
        max_repos_per_month=999,
        max_file_size_mb=500,
        features=[
            "basic_report", "score", "slides", "pdf",
            "git_forensics", "tech_level_rating",
            "purge_certificate", "priority_support",
            "custom_evaluation_framework",
        ],
    ),
}


# ============================================================
# チケット制料金体系（JPY・日本市場向け）
# ============================================================

TICKET_TIERS: dict[str, dict] = {
    "single": {
        "name": "1 Report",
        "name_ja": "1件",
        "price_jpy": 3000,
        "tickets": 1,
        "unit_price": 3000,
        "stripe_price_id": os.environ.get("STRIPE_PRICE_SINGLE", ""),
        "account_required": False,
    },
    "pack_10": {
        "name": "10 Reports",
        "name_ja": "10件パック",
        "price_jpy": 28000,
        "tickets": 10,
        "unit_price": 2800,
        "stripe_price_id": os.environ.get("STRIPE_PRICE_PACK_10", ""),
        "account_required": True,
    },
    "pack_50": {
        "name": "50 Reports",
        "name_ja": "50件パック",
        "price_jpy": 120000,
        "tickets": 50,
        "unit_price": 2400,
        "stripe_price_id": os.environ.get("STRIPE_PRICE_PACK_50", ""),
        "account_required": True,
    },
    "pack_100": {
        "name": "100 Reports",
        "name_ja": "100件パック",
        "price_jpy": 220000,
        "tickets": 100,
        "unit_price": 2200,
        "stripe_price_id": os.environ.get("STRIPE_PRICE_PACK_100", ""),
        "account_required": True,
    },
}

# レポートTTL（日数）
REPORT_TTL_DAYS = 90


@dataclass
class Config:
    """Application-wide configuration."""

    anthropic_api_key: str = ""
    google_ai_api_key: str = ""
    openai_api_key: str = ""
    stripe_api_key: str = ""
    stripe_webhook_secret: str = ""
    saas_host: str = "127.0.0.1"
    saas_port: int = 8000
    airgap: bool = False
    data_dir: Path = field(default_factory=lambda: Path.home() / ".dde")
    temp_dir: Path = field(default_factory=_default_temp_dir)
    output_dir: Path = field(default_factory=lambda: Path.cwd() / "dde_output")
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> Config:
        """Load configuration from environment variables."""
        google_key = (
            os.environ.get("GOOGLE_AI_API_KEY")
            or os.environ.get("GOOGLE_API_KEY")
            or os.environ.get("GEMINI_API_KEY")
            or ""
        )
        airgap_flag = os.environ.get("DDE_AIRGAP", "").strip().lower() in {"1", "true", "yes", "on"}
        return cls(
            anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY", ""),
            google_ai_api_key=google_key,
            openai_api_key=os.environ.get("OPENAI_API_KEY", ""),
            stripe_api_key=os.environ.get("STRIPE_API_KEY", ""),
            stripe_webhook_secret=os.environ.get("STRIPE_WEBHOOK_SECRET", ""),
            saas_host=os.environ.get("DDE_HOST", "127.0.0.1"),
            saas_port=int(os.environ.get("DDE_PORT", "8000")),
            airgap=airgap_flag,
            data_dir=Path(os.environ.get("DDE_DATA_DIR", str(Path.home() / ".dde"))),
            log_level=os.environ.get("DDE_LOG_LEVEL", "INFO"),
        )

    def get_ai_api_keys(self) -> dict[str, str]:
        """環境変数から設定されたAI APIキーをdict形式で返す。

        Returns:
            {"claude": "sk-...", "gemini": "...", "chatgpt": "sk-..."} 形式。
            キーが未設定のプロバイダーは含まれない。
        """
        keys: dict[str, str] = {}
        if self.anthropic_api_key:
            keys["claude"] = self.anthropic_api_key
        if self.google_ai_api_key:
            keys["gemini"] = self.google_ai_api_key
        if self.openai_api_key:
            keys["chatgpt"] = self.openai_api_key
        return keys

    def ensure_dirs(self) -> None:
        """Create required directories if they don't exist (owner-only 0o700 on POSIX)."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            for d in (self.data_dir, self.temp_dir):
                try:
                    d.chmod(stat.S_IRWXU)
                except OSError:
                    pass

    def validate(self) -> list[str]:
        """Validate configuration, return list of errors."""
        errors: list[str] = []
        if not (self.anthropic_api_key or self.google_ai_api_key or self.openai_api_key):
            errors.append("No AI API key configured (ANTHROPIC_API_KEY, GOOGLE_AI_API_KEY/GEMINI_API_KEY, or OPENAI_API_KEY required)")
        return errors


def get_config() -> Config:
    """Get the global configuration instance."""
    return Config.from_env()


def calculate_token_cost(
    model_or_provider: str,
    input_tokens: int,
    output_tokens: int,
    saas_multiplier: float = 1.0,
) -> float:
    """Calculate token cost, estimating unknown models at the default Sonnet rate.

    Args:
        model_or_provider: Model ID, tier name ('haiku', 'sonnet', 'fable'),
                           or provider name ('claude', 'gemini', 'chatgpt').
        input_tokens: Number of input tokens.
        output_tokens: Number of output tokens.
        saas_multiplier: SaaS markup multiplier (default 1.0).

    Returns:
        Cost in USD.
    """
    input_tokens = max(0, int(input_tokens))
    output_tokens = max(0, int(output_tokens))

    if model_or_provider in MODELS:
        model_id = MODELS[model_or_provider].model_id
    elif model_or_provider in BYOK_DEFAULT_MODELS:
        model_id = BYOK_DEFAULT_MODELS[model_or_provider]
    else:
        model_id = model_or_provider

    costs = PROVIDER_MODEL_COSTS.get(model_id) or PROVIDER_COSTS.get(model_or_provider)
    if not costs:
        default = MODELS["sonnet"]
        costs = {"input": default.input_cost_per_mtok, "output": default.output_cost_per_mtok}

    input_rate = costs.get("input", 0.0)
    output_rate = costs.get("output", 0.0)

    # Tier rate for Claude Haiku 5.5 when input exceeds 100k tokens
    if model_id == "claude-haiku-5-5" and input_tokens > 100_000:
        input_rate = 0.50
        output_rate = 2.50

    input_cost = (input_tokens / 1_000_000) * input_rate
    output_cost = (output_tokens / 1_000_000) * output_rate
    return (input_cost + output_cost) * saas_multiplier


def estimate_cost(
    model_tier: str,
    input_tokens: int,
    output_tokens: int,
    saas_multiplier: float = 1.0,
) -> float:
    """Estimate API cost for a given model and token count.

    Args:
        model_tier: One of 'haiku', 'sonnet', 'fable'.
        input_tokens: Number of input tokens.
        output_tokens: Number of output tokens.
        saas_multiplier: SaaS markup multiplier (default 1.0 for CLI).

    Returns:
        Estimated cost in USD.
    """
    if model_tier not in MODELS:
        raise ValueError(f"Unknown model tier: {model_tier}")

    return calculate_token_cost(model_tier, input_tokens, output_tokens, saas_multiplier)

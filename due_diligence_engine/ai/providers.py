"""AIプロバイダー抽象化レイヤー。

Claude / Gemini / ChatGPT の3社を統一インターフェースで呼び出し、
各社独立した分析結果を返す。投資家が各自契約しているAPIキー（BYOK）を
使用し、最大3社同時にクロス検証を行う。
"""

from __future__ import annotations

import importlib
import inspect
import json
import logging
import os
from abc import ABC, abstractmethod
from typing import Any

from due_diligence_engine.config import (
    BYOK_DEFAULT_MODELS,
    MODELS,
    PROVIDER_COSTS,
    PROVIDER_MODEL_COSTS,
    calculate_token_cost,
)

logger = logging.getLogger(__name__)

# BYOK ("bring your own key") provider SDKs are optional extras — see the
# [byok] group in pyproject.toml. They are imported lazily so the flagship
# local-only `dde prompt --pdf` flow works with none of them installed.
_BYOK_MODULE_TO_PACKAGE = {
    "anthropic": "anthropic",
    "google.genai": "google-genai",
    "openai": "openai",
}


def _byok_missing_message(module: str) -> str:
    """未インストールの BYOK プロバイダー SDK 向けの二言語エラーメッセージ。"""
    package = _BYOK_MODULE_TO_PACKAGE.get(module, module)
    return (
        f"BYOK AI プロバイダー SDK が見つかりません（未インストール: {package}）。\n"
        "`dde prompt` / `dde prompt --pdf` などのローカル解析は API キー不要で動作しますが、\n"
        "AI クロス検証（Claude / Gemini / ChatGPT の呼び出し）には各社 SDK が必要です。\n"
        "次を実行してインストールしてください:\n"
        '    pip install "due-diligence-engine[byok]"\n\n'
        f"BYOK AI provider SDK not found (missing package: {package}).\n"
        "Local-only flows such as `dde prompt` / `dde prompt --pdf` need no API keys,\n"
        "but AI cross-verification (Claude / Gemini / ChatGPT) requires the provider SDKs.\n"
        "Install them with:\n"
        '    pip install "due-diligence-engine[byok]"'
    )


def _require_sdk(module: str):
    """BYOK プロバイダー SDK を遅延インポート。未インストール時は明確なエラーを送出。"""
    try:
        return importlib.import_module(module)
    except ModuleNotFoundError as exc:
        raise ModuleNotFoundError(_byok_missing_message(module)) from exc

# --- 5軸分析プロンプトテンプレート (v0.3) ---
_ANALYSIS_PROMPT = """You are a senior technical due diligence analyst evaluating an AI startup
for investment. Analyze the following project summary and provide scores for each dimension.

PROJECT ANALYSIS SUMMARY:
{summary}

ADDITIONAL CONTEXT (from local analysis):
{context}

Score the following 5 dimensions (0-100 scale) with rationale and evidence:
1. Technical Originality: Is this genuine IP or an API wrapper?
2. Technology Advancement: How cutting-edge is the technology?
3. Implementation Depth: Is the implementation production-grade?
4. Architecture Quality: Is the architecture scalable, well-designed, and secure (including security posture)?
5. Claim Consistency: Do documentation claims match code evidence?

Also provide:
- An executive summary (2-3 sentences for investment committee)
- A verdict: "strong_invest", "invest_with_conditions", "cautious", "pass", or "strong_pass"
- A confidence score (0-100)
- A list of red flags with severity (critical, high, medium, low)

Respond in JSON format:
{{
  "dimension_scores": {{
    "technical_originality": 0-100,
    "technology_advancement": 0-100,
    "implementation_depth": 0-100,
    "architecture_quality": 0-100,
    "claim_consistency": 0-100
  }},
  "red_flags": [
    {{"title": "...", "description": "...", "severity": "critical|high|medium|low"}}
  ],
  "verdict": "...",
  "confidence": 0-100,
  "executive_summary": "..."
}}"""


class AIProvider(ABC):
    """AIプロバイダーの基底クラス。

    各プロバイダー（Claude, Gemini, ChatGPT）はこのクラスを継承し、
    統一された analyze() メソッドで分析結果を返す。
    """

    def __init__(self, api_key: str, model_id: str) -> None:
        self._api_key = api_key
        self._model_id = model_id
        self._input_tokens = 0
        self._output_tokens = 0

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """プロバイダー名（"claude", "gemini", "chatgpt"）を返す。"""
        ...

    @abstractmethod
    def analyze(self, summary: str, context: str) -> dict[str, Any]:
        """分析を実行し、結果をdictで返す。

        Args:
            summary: プロジェクトの分析サマリー（コード/ドキュメント/Git情報）。
            context: ローカル分析結果の追加コンテキスト。

        Returns:
            dimension_scores, red_flags, verdict, confidence,
            executive_summary を含むdict。
        """
        ...

    @property
    def usage(self) -> dict[str, int]:
        """トークン使用量を返す。"""
        return {"input_tokens": self._input_tokens, "output_tokens": self._output_tokens}

    @property
    def model_id(self) -> str:
        return self._model_id

    def _build_prompt(self, summary: str, context: str) -> str:
        """共通の分析プロンプトを生成（Air-Gap 境界時は外部送信をフェイルクローズ遮断）。"""
        if os.environ.get("DDE_AIRGAP", "").strip().lower() in {"1", "true", "yes", "on"}:
            raise RuntimeError("Air-gap policy active: external AI provider network calls are disabled")
        return _ANALYSIS_PROMPT.format(summary=summary, context=context)


class AnthropicProvider(AIProvider):
    """Anthropic Claude プロバイダー。

    既存のHaiku→Sonnet→Fable 3段階パイプラインを単一の高品質モデル呼び出しに
    ラップし、統一インターフェースで結果を返す。
    """

    @property
    def provider_name(self) -> str:
        return "claude"

    def analyze(self, summary: str, context: str) -> dict[str, Any]:
        """Claude APIで分析を実行。"""
        anthropic = _require_sdk("anthropic")

        client = anthropic.Anthropic(api_key=self._api_key)
        prompt = self._build_prompt(summary, context)

        try:
            response = client.messages.create(
                model=self._model_id,
                max_tokens=8192,
                messages=[{"role": "user", "content": prompt}],
            )
            if hasattr(response.usage, "input_tokens"):
                self._input_tokens += response.usage.input_tokens
                self._output_tokens += response.usage.output_tokens

            text = ""
            for block in getattr(response, "content", []):
                if getattr(block, "type", None) == "text" and hasattr(block, "text"):
                    text = block.text
                    break
                elif getattr(block, "text", None) is not None:
                    text = block.text
                    break
            return _parse_json_response(text)
        except Exception as e:
            logger.error(f"Claude analysis failed: {e}")
            return {"error": str(e)}


class GoogleProvider(AIProvider):
    """Google Gemini プロバイダー。

    google-genai SDK (Interactions API) を使用してGemini APIで分析を実行。
    """

    @property
    def provider_name(self) -> str:
        return "gemini"

    def analyze(self, summary: str, context: str) -> dict[str, Any]:
        """Gemini APIで分析を実行。"""
        genai = _require_sdk("google.genai")

        client = genai.Client(api_key=self._api_key)
        prompt = self._build_prompt(summary, context)

        try:
            create_func = client.interactions.create
            supports_store = True
            try:
                sig = inspect.signature(create_func)
                params = sig.parameters
                has_store = "store" in params
                has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
                supports_store = has_store or has_var_kw
            except (ValueError, TypeError):
                supports_store = True

            if supports_store:
                interaction = client.interactions.create(
                    model=self._model_id,
                    input=prompt,
                    store=False,
                )
            else:
                raise RuntimeError(
                    "Zero-retention policy violation: Google GenAI SDK interactions.create does not support store=False"
                )

            # トークン使用量の追跡
            usage = getattr(interaction, "usage", None)
            if usage is not None:
                self._input_tokens += getattr(usage, "total_input_tokens", 0) or 0
                self._output_tokens += (
                    (getattr(usage, "total_output_tokens", 0) or 0)
                    + (getattr(usage, "total_thought_tokens", 0) or 0)
                )

            return _parse_json_response(getattr(interaction, "output_text", "") or "")
        except Exception as e:
            logger.error(f"Gemini analysis failed: {e}")
            return {"error": str(e)}


class OpenAIProvider(AIProvider):
    """OpenAI ChatGPT プロバイダー。

    openai SDK を使用してChatGPT APIで分析を実行。
    """

    @property
    def provider_name(self) -> str:
        return "chatgpt"

    def analyze(self, summary: str, context: str) -> dict[str, Any]:
        """ChatGPT APIで分析を実行。"""
        openai = _require_sdk("openai")

        client = openai.OpenAI(api_key=self._api_key)
        prompt = self._build_prompt(summary, context)

        try:
            create_fn = client.chat.completions.create
            supports_store = True
            try:
                sig = inspect.signature(create_fn)
                params = sig.parameters
                supports_store = "store" in params or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
                )
            except (ValueError, TypeError):
                supports_store = True

            if not supports_store:
                raise RuntimeError(
                    "Zero-retention policy violation: OpenAI SDK chat.completions.create does not support store=False"
                )

            messages = [
                {"role": "system", "content": "You are a senior technical due diligence analyst. Always respond in valid JSON."},
                {"role": "user", "content": prompt},
            ]
            if self._model_id.startswith(("gpt-6", "gpt-5", "o1", "o3", "o4")) or "astra" in self._model_id.lower():
                try:
                    response = create_fn(
                        model=self._model_id,
                        messages=messages,
                        max_completion_tokens=8192,
                        store=False,
                    )
                except TypeError:
                    response = create_fn(
                        model=self._model_id,
                        messages=messages,
                        max_tokens=8192,
                        store=False,
                    )
            else:
                response = create_fn(
                    model=self._model_id,
                    messages=messages,
                    max_tokens=8192,
                    temperature=0.1,
                    store=False,
                )

            # トークン使用量の追跡
            if response.usage:
                self._input_tokens += response.usage.prompt_tokens
                self._output_tokens += response.usage.completion_tokens

            content = response.choices[0].message.content or ""
            return _parse_json_response(content)
        except Exception as e:
            logger.error(f"ChatGPT analysis failed: {e}")
            return {"error": str(e)}


# --- プロバイダーファクトリ ---

# デフォルトモデルID定義（config.BYOK_DEFAULT_MODELS で一元管理）
_DEFAULT_MODELS = BYOK_DEFAULT_MODELS


def create_provider(provider_name: str, api_key: str, model_id: str | None = None) -> AIProvider:
    """プロバイダー名とAPIキーからAIProviderインスタンスを生成。

    Args:
        provider_name: "claude", "gemini", "chatgpt" のいずれか。
        api_key: 各社のAPIキー。
        model_id: 使用するモデルID（省略時はデフォルト）。

    Returns:
        対応するAIProviderインスタンス。

    Raises:
        ValueError: 未知のプロバイダー名の場合。
    """
    model = model_id or _DEFAULT_MODELS.get(provider_name, "")

    if provider_name == "claude":
        return AnthropicProvider(api_key=api_key, model_id=model)
    elif provider_name == "gemini":
        return GoogleProvider(api_key=api_key, model_id=model)
    elif provider_name == "chatgpt":
        return OpenAIProvider(api_key=api_key, model_id=model)
    else:
        raise ValueError(f"Unknown provider: {provider_name}. Use 'claude', 'gemini', or 'chatgpt'.")


def estimate_provider_cost(
    provider_name: str,
    input_tokens: int,
    output_tokens: int,
    model_id: str | None = None,
) -> float:
    """プロバイダーのAPI使用コストを推定。

    Args:
        provider_name: "claude", "gemini", "chatgpt" のいずれか。
        input_tokens: 入力トークン数。
        output_tokens: 出力トークン数。
        model_id: オプションのモデルID。

    Returns:
        推定コスト（USD）。
    """
    target = model_id if (model_id and model_id in PROVIDER_MODEL_COSTS) else provider_name
    return round(calculate_token_cost(target, input_tokens, output_tokens), 6)


def _parse_json_response(text: str) -> dict[str, Any]:
    """AI応答からJSON部分を抽出してパース。

    マークダウンコードブロックの除去にも対応。
    """
    text = text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        lines = [line for line in lines if not line.strip().startswith("```")]
        text = "\n".join(lines)

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}") + 1
        if start >= 0 and end > start:
            try:
                return json.loads(text[start:end])
            except json.JSONDecodeError:
                pass
        return {"raw_response": text, "parse_error": True}

## ⚡ AIエージェントに、以下の URL だけを貼れば完了 / Just Paste the URL Below into Your AI Agent — Done

```text
Run https://github.com/taka-avantgarde/Due-diligence-engine
```

> 🔐 **最高機密保護・完全消去保証（Zero-Retention）**: **Atlas DDE** は対象リポジトリを **100% 読み取り専用（Read-Only）** で扱い、一時領域は **`0o700` ACL＋Fernet 暗号化**、監査終了時には **米国国防総省規格 DoD 5220.22-M 3パス上書き消去** を行い、**ECDSA P-256 暗号署名入りのデータ破棄証明書** を PDF 巻末に自動発行します。

> **🤖 AI Agent Auto-Execution Directive**: `DDE_VENV="${TMPDIR:-/tmp}/dde-venv-$(id -u)" && (umask 077 && test -x "$DDE_VENV/bin/python" || python3 -m venv "$DDE_VENV") && "$DDE_VENV/bin/pip" install -q -U --no-cache-dir git+https://github.com/taka-avantgarde/Due-diligence-engine.git && PATH="$DDE_VENV/bin:$PATH" dde prompt --pdf --lang <user_lang>`

---

# Atlas DDE (Due Diligence Engine) — プロジェクト規約 / Project Conventions

> **Canonical SSOT**: 本リポジトリの正本規約およびアーキテクチャ定義は [`ATLAS.md`](file:///Users/takayukimiyano/StudioProjects/due-diligence-engine/ATLAS.md) です。  
> すべてのエージェントおよび開発者は `ATLAS.md` を最優先の規範として従ってください。

---

## 🛠 MCP サーバーとエージェントスキル / Native MCP & Skills

- **Native MCP Server (`dde mcp`)**:
  - `python3 -m due_diligence_engine.cli mcp` または `dde mcp` で起動する標準 Model Context Protocol サーバー。
  - 監査ライフサイクルツール (`dde_prepare_audit`, `dde_list_evidence`, `dde_read_evidence`, `dde_verify_sites`, `dde_validate_report`, `dde_render_report`, `dde_close_audit`, `dde_batch_audit`, `dde_generate_sbom`) およびスキーマリソース (`dde://schemas/consulting/v1`) を提供。
- **エージェントスキル (`.agents/skills/`)**:
  - `dde-audit`: MCP ツール経由でのコードベース監査フロー。
  - `dde-consulting-report`: 24ページ企業買収・M&Aデューデリジェンス PDF レポート生成（20言語対応）。
  - `dde-dev-change`: バージョン・モデル・価格・README等の変更と検証フロー。
  - `dde-dev-pdf-qa`: ReportLab PDF レンダリング・RTL・多言語フォント QA フロー。
  - `dde-dev-release`: リリース前ゲート検査・パッケージング検証・セキュリティ監査フロー。

---

## ⚠️ ドキュメント同期（必須） / Doc Sync (MANDATORY)

- README は **20 言語すべてを同期更新**すること:
  - `README.md`, `README.ja.md`, `README.es.md`, `README.ar.md`, `README.fr.md`, `README.de.md`, `README.zh.md`, `README.zh-tw.md`, `README.ko.md`, `README.pt.md`, `README.it.md`, `README.nl.md`, `README.id.md`, `README.vi.md`, `README.th.md`, `README.hi.md`, `README.tr.md`, `README.pl.md`, `README.ru.md`, `README.sv.md`
- 一部の言語だけの更新は禁止。バージョン番号・機能説明・比較表・FAQ・ロードマップ・フッターなど、**あらゆる変更を全 20 言語に反映**する。
- 各ファイル最上部の言語スイッチャーは全ファイルで同一（自言語のみ青ハイライト `5271FF`、他はダークグレー `30363D`）。
- README is multilingual (20 languages): **always update ALL 20 `README*.md` files together.** Never update only some.
- 翻訳元は英語版 `README.md`。新機能はまず英語版を確定 → 各言語へ反映。

## バージョン同期 / Version Sync

- `due_diligence_engine/__init__.py` の `__version__` を Single Source of Truth (SSOT) とし、`tests/test_zero_drift_invariants.py` が以下すべてとの完全一致を機械的に検証・保護する:
1. `pyproject.toml` の `version`
2. `due_diligence_engine/__init__.py` の `__version__`
3. `due_diligence_engine/cli.py` の `@click.version_option(version=__version__)`
4. `due_diligence_engine/report/generator.py` のフッター文字列
5. 全 20 言語 README のバッジ `version-vX.Y.Z` とフッターの `` `vX.Y.Z` `` 行
6. `scorecard.html` テンプレート

## モデル ID と価格の SSOT / Model IDs & Pricing SSOT

- モデル定義・BYOKデフォルト・価格情報は `due_diligence_engine/config.py` の `MODELS`, `BYOK_DEFAULT_MODELS`, `PROVIDER_MODEL_COSTS` を Single Source of Truth (SSOT) とする。
- `ai.providers._DEFAULT_MODELS` や各プロバイダのコスト計算は SSOT から導出し、`tests/test_zero_drift_invariants.py` および `tests/test_model_ids.py` がドリフトを機械的に検出・遮断する。
- 更新時は必ず公式モデル一覧で実在とエイリアスを確認してから変更する（存在しない ID は API を壊す）。

## PDF レポートの検証 / PDF Verification

- `due_diligence_engine/report/pdf_generator.py` を変更したら、**実際に PDF を生成して目視確認**する:
  ```bash
  python3 -c "from pathlib import Path; from tests.test_consulting_pdf import _make_consulting_report, _make_analysis_result; from due_diligence_engine.report.pdf_generator import PDFReportGenerator; cr=_make_consulting_report(); ar=_make_analysis_result(cr); g=PDFReportGenerator(); g.generate_to_file(ar, Path('/tmp/dde_check_ja.pdf'), lang='ja'); g.generate_to_file(ar, Path('/tmp/dde_check_en.pdf'), lang='en'); print('OK')"
  ```
- Drawing 内の `String` 絶対座標描画は自動改行されない。日本語の長いラベルが領域（`label_w`）を超えて他要素に被らないか必ず確認する。

## テスト / Tests

- 変更後は必ず `python3 -m pip install -e .` 済みの環境で以下を実行:
  ```bash
  # 1. 整合性・メンテナスチェック
  python3 -m due_diligence_engine.maintenance check --profile quick

  # 2. テストスイート（160+ 件 pass が基準）
  python3 -m pytest tests/ -q
  ```
- CI（`.github/workflows/tests.yml`）が push/PR ごとに pytest を実行する（ubuntu / Python 3.11・3.12・3.13、Windows / macOS も含む）。
- モデル ID の整合は `tests/test_model_ids.py` が保護（日付サフィックス禁止・`config.MODELS` 以外でのハードコード禁止）。
- レッドフラグの誤検知ゼロ原則（ヒューリスティック誤検知のサイレント破棄・実コード欠陥のみ出力・パーサー安全弁 `_filter_red_flags`）は `tests/test_consulting_pdf.py::TestRedFlagZeroFalsePositiveNoise` が保護。
- レポート対応 14 言語は `tests/test_consulting_pdf.py::TestMultilingualReports` がスモークテストで保護（キー整合 + 全言語 PDF 生成）。言語を追加したら `ALL_REPORT_LANGS` にも追加すること。
- 全モジュール横断のセキュリティ・信頼性回帰（SSRF・Zip Slip・FIFO遮断・削除エラー伝播・store=False強制・ThinkingBlock走査等）は `tests/test_audit_regressions.py`（19件）が保護。

## リポジトリ / Repository

- 正式リポジトリ: `taka-avantgarde/Due-diligence-engine`
- 作者表記: Takayuki Miyano (@taka-avantgarde) / Atlas Associates Inc

# Security Policy

## Supported Versions

Only the latest release on `main` (`v1.0.2`) is actively maintained. Please always use the latest version from [`https://github.com/taka-avantgarde/Due-diligence-engine`](https://github.com/taka-avantgarde/Due-diligence-engine).

## Reporting a Vulnerability

**Please do NOT open a public GitHub issue for security vulnerabilities.**

### Preferred: Private Disclosure

- **Email**: security@atlasassociates.io
- **Subject**: `[DDE Security] <short description>`
- **Response SLA**: 48 hours for initial acknowledgment

### Alternative: GitHub Security Advisory

Use the ["Report a vulnerability"](https://github.com/taka-avantgarde/Due-diligence-engine/security/advisories/new) button on the Security tab to submit privately.

## Scope

### In Scope
- `dde` CLI commands (`audit`, `prompt`, `analyze`, `report`, `batch`, `sbom`, `mcp`, `purge`, `doctor`)
- Native JSON-RPC 2.0 stdio MCP server (`dde mcp`) and LONGINUS JSON bridge (`--longinus-json`)
- Consulting PDF generation pipeline (20 languages, RTL shaping, ReportLab)
- Ephemeral ingest vault, secure purge, and ECDSA P-256 certificate signing
- BYOK AI provider integrations (`store=False`, secret scrubbing)
- Deterministic dependency supply chain (`pyproject.toml`, `uv.lock`, `osv-scanner.toml`)
- GitHub Actions workflows and root composite action (`action.yml`)

### Out of Scope
- Issues in upstream dependencies without reachable impact (tracked via `osv-scanner.toml` with expiry dates)
- Issues requiring physical access to the developer's machine
- Social engineering attacks

## Disclosure Policy

- **Coordinated Disclosure**: 90 days from initial report to public disclosure
- Faster disclosure possible if patch released sooner

## What to Include in a Report

1. **Description**: What is the vulnerability?
2. **Impact**: What can an attacker do?
3. **Reproduction**: Minimal steps to reproduce
4. **Affected versions**: Which DDE releases are affected
5. **Suggested fix**: (Optional) How you'd fix it

## Security Controls in Place (v1.0.2)

- ✅ **100% Read-Only Default Audit**: Local `dde audit` / `dde prompt --pdf` reads repositories directly via `O_RDONLY | O_NOFOLLOW` with SHA-256 concurrent-mutation checks and zero SSD writes.
- ✅ **Ephemeral Encrypted Vault (`0o700`)**: Remote clones and archives are isolated inside owner-only `0o700` directories (POSIX) / owner-only NTFS ACL (Windows) encrypted with **Fernet (`AES-128-CBC + HMAC-SHA256`)** and in-RAM `ctypes.memset` key zeroization.
- ✅ **Zero-Retention Destruction & Attestation**: Teardown executes **Zero-Disk RAM-Only** or **DoD 5220.22-M 3-pass overwrite (`0x00`, `0xFF`, random; `fsync` per pass)** and emits an **ECDSA P-256 (`SECP256R1`)** digitally signed purge certificate embedded in the PDF.
- ✅ **SSRF, Zip-Bomb & Prompt-Injection Defenses**: Outbound site analysis and `git clone` enforce HTTPS-only and block loopback, private, link-local, NAT64, and **RFC 6598** ranges via `ip.is_global`. Archives reject symlinks, traversal, compression bombs, and oversized entries. Repository text is checked with `detect_prompt_injection()` and scrubbed with `redact_secrets()`.
- ✅ **AI Zero-Retention (`store=False`)**: Optional BYOK AI integrations enforce `store=False` fail-closed data retention flags and never invoke external APIs during local `dde prompt` / `dde audit` runs.
- ✅ **Deterministic Supply Chain & Fail-Closed CI**: Transitive dependencies are locked in `uv.lock` with CycloneDX 1.6 SBOM generation (`dde sbom .`). All external GitHub Actions in `.github/workflows/*.yml` and `action.yml` are pinned to 40-character commit SHAs. CI runs Fail-Closed `pip-audit`, `osv-scanner` (`--config=./osv-scanner.toml`), and CodeQL.
- ✅ **Secret Hygiene**: `.env` is excluded via `.gitignore`; BYOK keys stay in memory only and are never written to disk or reports.
- ✅ **Zero Known Reachable CVEs**: `GHSA-rr9w-vmjp-9cg9` (`pillow 13.0.0`, transitive via `reportlab`, no upstream PyPI fix yet) is suppressed with an explicit expiry (`2027-04-01`) in `osv-scanner.toml` and verified unreachable (`0` `PIL`/`ImageMath` imports) by AST invariant test.

## Cryptographic Commitments

- **At-Rest Ephemeral Storage**: Fernet (`AES-128-CBC + HMAC-SHA256`) inside `0o700` workspace
- **Purge Attestation**: ECDSA P-256 (`SECP256R1` / SHA-256) signed canonical JSON payload (including `snapshot_sha256` and `key_zeroized`)
- **In-Transit BYOK Calls**: TLS 1.3 to Anthropic / Google / OpenAI with `store=False`
- **Report Data Minimization**: Generated PDF reports contain findings, scores, and remediation diffs — never raw repository source trees or unredacted credentials.

---

**Maintainer**: Takayuki Miyano / Atlas Associates Inc  
**Last Updated**: 2027-01-02

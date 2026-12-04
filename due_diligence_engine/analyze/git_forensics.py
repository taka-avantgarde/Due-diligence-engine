"""Git history analysis for detecting rush commits, fake history, and patterns."""

from __future__ import annotations

import re
import subprocess
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from due_diligence_engine.models import GitForensicsResult, RedFlag, Severity


class GitForensicsAnalyzer:
    """Analyzes git repository history for suspicious patterns."""

    def __init__(self, repo_path: Path) -> None:
        self._repo_path = repo_path

    def analyze(self) -> GitForensicsResult:
        """Run full git forensics analysis.

        Returns:
            GitForensicsResult with commit patterns and red flags.
        """
        result = GitForensicsResult()

        if not (self._repo_path / ".git").exists():
            result.findings.append("No .git directory found.")
            result.red_flags.append(
                RedFlag(
                    category="git",
                    title="No git history",
                    description=(
                        "Repository has no git history. Cannot verify development timeline."
                    ),
                    severity=Severity.HIGH,
                )
            )
            return result

        commits = self._get_commit_log()
        if not commits:
            result.findings.append("Empty git history.")
            return result

        result.total_commits = len(commits)
        try:
            shallow = subprocess.run(
                ["git", "rev-parse", "--is-shallow-repository"],
                cwd=str(self._repo_path), capture_output=True, text=True, timeout=30,
            )
        except (subprocess.TimeoutExpired, FileNotFoundError):
            result.findings.append("Could not determine whether the inspected history is shallow.")
        else:
            if shallow.returncode != 0:
                result.findings.append("Could not determine whether the inspected history is shallow.")
            elif shallow.stdout.strip() == "true":
                result.findings.append(
                    "Shallow clone: inspected history is incomplete; commit patterns "
                    "may not represent the full development timeline."
                )
        if len(commits) <= 50:
            result.findings.append(
                f"Limited history sample ({len(commits)} commits inspected); "
                "timing patterns alone are inconclusive."
            )
        authors = set()
        dates: list[datetime] = []
        hour_counter: Counter[int] = Counter()
        day_counter: Counter[str] = Counter()
        message_lengths: list[int] = []
        signed_count = 0
        committer_mismatch_count = 0
        date_tampered_count = 0

        for commit in commits:
            authors.add(commit["author"])
            dt = commit["date"]
            dates.append(dt)
            hour_counter[dt.hour] += 1
            day_counter[dt.strftime("%A")] += 1
            message_lengths.append(len(commit["message"]))
            if commit.get("sig_status") in {"G", "U"}:
                signed_count += 1
            if commit.get("committer_mismatch"):
                committer_mismatch_count += 1
            if commit.get("date_diff_hours", 0.0) > 24.0:
                date_tampered_count += 1

        result.unique_authors = len(authors)
        result.first_commit_date = min(dates).isoformat() if dates else None
        result.last_commit_date = max(dates).isoformat() if dates else None
        result.commit_frequency = {str(k): v for k, v in sorted(hour_counter.items())}
        sig_ratio = signed_count / len(commits)
        result.findings.append(
            f"Cryptographic commit provenance: {signed_count}/{len(commits)} ({sig_ratio:.0%}) signed commits."
        )
        if committer_mismatch_count > 0:
            result.findings.append(
                f"Author/committer identity divergence in {committer_mismatch_count}/{len(commits)} commits."
            )
        if date_tampered_count > 5:
            result.findings.append(
                f"{date_tampered_count} commits have author/commit date differences >24h "
                f"(common with git rebase or cherry-pick; informational only)."
            )

        # Analyze patterns
        self._detect_rush_commits(commits, dates, result)
        self._detect_fake_history(commits, dates, result)
        self._detect_suspicious_messages(commits, message_lengths, result)
        self._detect_single_author_risk(result)

        return result

    def _get_commit_log(self) -> list[dict]:
        """Parse git log (including %G? signature status & committer timestamps) in a single subprocess call."""
        try:
            output = subprocess.run(
                [
                    "git",
                    "-c", "core.hooksPath=/dev/null",
                    "log",
                    "--format=%H|%G?|%an|%ae|%cn|%ce|%aI|%cI|%s",
                    "--no-merges",
                ],
                cwd=str(self._repo_path),
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return []

        if output.returncode != 0:
            return []

        commits = []
        for line in output.stdout.strip().splitlines():
            parts = line.split("|", 8)
            if len(parts) < 9:
                continue
            try:
                author_dt = datetime.fromisoformat(parts[6])
                commit_dt = datetime.fromisoformat(parts[7])
            except ValueError:
                continue
            a_utc = author_dt.replace(tzinfo=timezone.utc) if author_dt.tzinfo is None else author_dt
            c_utc = commit_dt.replace(tzinfo=timezone.utc) if commit_dt.tzinfo is None else commit_dt
            diff_hours = abs((a_utc - c_utc).total_seconds()) / 3600.0
            author_email = parts[3].strip().lower()
            committer_email = parts[5].strip().lower()
            is_mismatch = bool(
                author_email
                and committer_email
                and author_email != committer_email
                and committer_email != "noreply@github.com"
            )
            commits.append({
                "hash": parts[0],
                "sig_status": parts[1],
                "author": parts[2],
                "email": parts[3],
                "committer": parts[4],
                "committer_email": parts[5],
                "date": author_dt,
                "commit_date": commit_dt,
                "date_diff_hours": diff_hours,
                "committer_mismatch": is_mismatch,
                "message": parts[8],
            })
        return commits

    def _detect_rush_commits(
        self,
        commits: list[dict],
        dates: list[datetime],
        result: GitForensicsResult,
    ) -> None:
        """Measure high-velocity commit windows (informational only, NOT a red flag).

        AIDD (AI-Driven Development) era: high-frequency commits are NORMAL and
        typically reflect rapid iteration enabled by AI. Commit density/frequency
        is measured for completeness but MUST NOT affect scoring or produce red flags.
        """
        if len(dates) < 5:
            return

        # Sort dates and find clusters
        sorted_dates = sorted(dates)
        dates_aware = [
            d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d
            for d in sorted_dates
        ]
        rush_windows: list[tuple[datetime, datetime, int]] = []

        # O(n) two-pointer sliding window: find 24-hour windows with high commit density
        right = 0
        n = len(dates_aware)
        for left in range(n):
            while right < n and (dates_aware[right] - dates_aware[left]).total_seconds() <= 86400:
                right += 1
            count = right - left
            if count >= 20:
                rush_windows.append((sorted_dates[left], sorted_dates[right - 1], count))

        if rush_windows:
            # Record metric but DO NOT flag as red — AIDD high-velocity is expected
            result.rush_commit_ratio = len(rush_windows) / max(len(dates), 1)
            # No red flag: commit velocity is not a quality signal in the AI era.
            # No suspicious_patterns entry either — it's just high-velocity development.

    def _detect_fake_history(
        self,
        commits: list[dict],
        dates: list[datetime],
        result: GitForensicsResult,
    ) -> None:
        """Detect signs of fabricated git history."""
        if len(commits) < 2:
            return

        # Check for perfectly uniform commit intervals (bot-like)
        sorted_dates = sorted(dates)
        intervals = []
        for i in range(1, len(sorted_dates)):
            d1 = sorted_dates[i - 1]
            d2 = sorted_dates[i]
            d1_aware = d1.replace(tzinfo=timezone.utc) if d1.tzinfo is None else d1
            d2_aware = d2.replace(tzinfo=timezone.utc) if d2.tzinfo is None else d2
            intervals.append((d2_aware - d1_aware).total_seconds())

        if intervals:
            avg_interval = sum(intervals) / len(intervals)
            if avg_interval > 0:
                variance = sum((i - avg_interval) ** 2 for i in intervals) / len(intervals)
                cv = (variance ** 0.5) / avg_interval if avg_interval > 0 else 0

                if cv < 0.1 and len(intervals) > 20:
                    result.suspicious_patterns.append(
                        "Uniform commit intervals (may reflect automated CI/release workflows)"
                    )
                    result.red_flags.append(
                        RedFlag(
                            category="git",
                            title="Suspiciously uniform commit intervals",
                            description=(
                                f"Commit interval coefficient of variation is {cv:.3f} "
                                f"(near-zero variance). Automated CI/release workflows can "
                                f"produce this pattern; timing alone does not establish "
                                f"fabricated history."
                            ),
                            severity=Severity.MEDIUM,
                        )
                    )

    def _check_date_tampering(self, result: GitForensicsResult) -> None:
        """Check if author dates differ significantly from commit dates."""
        try:
            output = subprocess.run(
                ["git", "log", "--format=%aI|%cI", "--no-merges"],
                cwd=str(self._repo_path),
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return

        if output.returncode != 0:
            return

        tampered_count = 0
        for line in output.stdout.strip().splitlines():
            parts = line.split("|")
            if len(parts) != 2:
                continue
            try:
                author_date = datetime.fromisoformat(parts[0])
                commit_date = datetime.fromisoformat(parts[1])
                a = author_date.replace(tzinfo=timezone.utc) if author_date.tzinfo is None else author_date
                c = commit_date.replace(tzinfo=timezone.utc) if commit_date.tzinfo is None else commit_date
                diff_hours = abs((a - c).total_seconds()) / 3600
                if diff_hours > 24:
                    tampered_count += 1
            except ValueError:
                continue

        if tampered_count > 5:
            result.findings.append(
                f"{tampered_count} commits have author/commit date differences >24h "
                f"(common with git rebase or cherry-pick; informational only)."
            )

    def _detect_suspicious_messages(
        self,
        commits: list[dict],
        message_lengths: list[int],
        result: GitForensicsResult,
    ) -> None:
        """Detect suspicious commit message patterns."""
        # Check for generic/placeholder messages
        generic_patterns = [
            r"^(update|fix|change|commit|wip|tmp|test|asdf|xxx)$",
            r"^initial commit$",
            r"^\.+$",
        ]
        generic_count = sum(
            1
            for c in commits
            if any(re.match(p, c["message"].strip(), re.IGNORECASE) for p in generic_patterns)
        )

        if generic_count > len(commits) * 0.5 and len(commits) > 10:
            result.red_flags.append(
                RedFlag(
                    category="git",
                    title="Low-quality commit messages",
                    description=(
                        f"{generic_count}/{len(commits)} commits have generic or "
                        f"meaningless messages, indicating poor development practices."
                    ),
                    severity=Severity.LOW,
                )
            )

    def _detect_single_author_risk(self, result: GitForensicsResult) -> None:
        """Flag bus-factor risk from single-author repositories."""
        if result.unique_authors == 1 and result.total_commits > 50:
            result.red_flags.append(
                RedFlag(
                    category="team",
                    title="Single-author repository",
                    description=(
                        f"All {result.total_commits} commits are from a single author. "
                        f"This represents a significant bus-factor risk."
                    ),
                    severity=Severity.MEDIUM,
                )
            )

"""GitHub Releases update checker (stdlib only)."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

APP_VERSION = "1.0.0"
DEFAULT_GITHUB_REPO = "ismimberkay/whisper-easy"

_REQUEST_TIMEOUT_SEC = 8
_MAX_RESPONSE_BYTES = 512 * 1024

_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_SEMVER_RE = re.compile(
    r"^[vV]?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$"
)


def _is_valid_repo(repo: str) -> bool:
    return (
        isinstance(repo, str)
        and ".." not in repo
        and _REPO_RE.fullmatch(repo) is not None
    )


def parse_semver(raw: str) -> tuple[int, int, int, str] | None:
    """Parse a semver string into (major, minor, patch, prerelease) or None."""
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    match = _SEMVER_RE.fullmatch(text)
    if not match:
        return None
    major, minor, patch = int(match.group(1)), int(match.group(2)), int(match.group(3))
    prerelease = match.group(4) or ""
    if prerelease and any(part == "" for part in prerelease.split(".")):
        return None
    return (major, minor, patch, prerelease)


def _compare_prerelease(cur_pre: str, latest_pre: str) -> int:
    """Return -1 if cur_pre < latest_pre, 0 if equal, 1 if cur_pre > latest_pre."""
    if cur_pre == latest_pre:
        return 0
    if not cur_pre:
        return 1
    if not latest_pre:
        return -1

    cur_parts = cur_pre.split(".")
    latest_parts = latest_pre.split(".")
    for c_part, l_part in zip(cur_parts, latest_parts):
        if c_part == l_part:
            continue
        c_num = c_part.isdigit()
        l_num = l_part.isdigit()
        if c_num and l_num:
            return -1 if int(c_part) < int(l_part) else 1
        if c_num != l_num:
            return -1 if c_num else 1
        return -1 if c_part < l_part else 1

    if len(cur_parts) == len(latest_parts):
        return 0
    return -1 if len(cur_parts) < len(latest_parts) else 1


def is_newer_version(current: str, latest: str) -> bool:
    """Return True if latest is strictly newer than current per SemVer 2.0."""
    cur_parsed = parse_semver(current)
    lat_parsed = parse_semver(latest)
    if cur_parsed is None or lat_parsed is None:
        return False
    cur_core = cur_parsed[:3]
    lat_core = lat_parsed[:3]
    if lat_core != cur_core:
        return lat_core > cur_core
    return _compare_prerelease(cur_parsed[3], lat_parsed[3]) < 0


def sanitize_release_url(url: str | None, repo: str = DEFAULT_GITHUB_REPO) -> str | None:
    """Allow only strict GitHub Releases URLs for the configured repository."""
    if not isinstance(url, str) or not url:
        return None
    if not _is_valid_repo(repo):
        return None
    if any(ch.isspace() or ord(ch) <= 0x1F or ord(ch) == 0x7F for ch in url):
        return None
    if ".." in url or "\\" in url or "@" in url:
        return None

    pattern = (
        rf"^https://github\.com/{re.escape(repo)}/releases/"
        r"(?:latest|tag/[A-Za-z0-9._+-]+|download/[A-Za-z0-9._+-]+/[A-Za-z0-9._+-]+)$"
    )
    if re.fullmatch(pattern, url) is None:
        return None
    return url


def _result(
    status: str,
    current_version: str,
    *,
    latest_version: str | None = None,
    release_url: str | None = None,
    published_at: str | None = None,
    message: str = "",
) -> dict:
    return {
        "status": status,
        "currentVersion": current_version,
        "latestVersion": latest_version,
        "releaseUrl": release_url,
        "publishedAt": published_at,
        "message": message,
    }


def check_for_updates(
    current_version: str = APP_VERSION,
    repo: str = DEFAULT_GITHUB_REPO,
) -> dict:
    """Query GitHub Releases API for the latest release of repo."""
    if not _is_valid_repo(repo):
        return _result("error", current_version, message="Invalid repository name.")

    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(
        api_url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"WhisperEasy/{current_version}",
        },
        method="GET",
    )

    try:
        with urllib.request.urlopen(req, timeout=_REQUEST_TIMEOUT_SEC) as resp:
            raw = resp.read(_MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return _result("no_release", current_version, message="No release published yet.")
        if exc.code in (403, 429):
            return _result("error", current_version, message="GitHub API rate limit reached.")
        return _result("error", current_version, message=f"GitHub returned HTTP {exc.code}.")
    except (urllib.error.URLError, TimeoutError, OSError):
        return _result("error", current_version, message="Network error while checking for updates.")
    except Exception as exc:
        return _result("error", current_version, message=str(exc) or "Update check failed.")

    if len(raw) > _MAX_RESPONSE_BYTES:
        return _result("error", current_version, message="Response exceeded size limit.")

    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return _result("error", current_version, message="Invalid response from GitHub.")

    if not isinstance(payload, dict):
        return _result("error", current_version, message="Invalid response from GitHub.")

    tag_name = payload.get("tag_name")
    if not isinstance(tag_name, str) or parse_semver(tag_name) is None:
        return _result("error", current_version, message="Invalid release version tag.")

    published_raw = payload.get("published_at")
    published_at = published_raw if isinstance(published_raw, str) and published_raw else None
    release_url = sanitize_release_url(payload.get("html_url"), repo=repo)

    if is_newer_version(current_version, tag_name):
        return _result(
            "update_available",
            current_version,
            latest_version=tag_name,
            release_url=release_url,
            published_at=published_at,
            message=f"Update available: {tag_name}",
        )

    return _result(
        "up_to_date",
        current_version,
        latest_version=tag_name,
        release_url=release_url,
        published_at=published_at,
        message="You are up to date.",
    )

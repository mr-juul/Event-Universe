"""Check for and install updates from GitHub releases."""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

import urllib.request
import urllib.error

logger = logging.getLogger(__name__)

GITHUB_OWNER = "firstserved"
GITHUB_REPO = "event-universe"
GITHUB_API_URL = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}"


class Release(NamedTuple):
    """Release information from GitHub."""
    tag: str
    name: str
    published_at: str
    is_prerelease: bool
    is_draft: bool
    download_url: str
    changelog: str


class UpdateError(Exception):
    """Update operation failed."""
    pass


def _fetch_json(url: str) -> dict:
    """Fetch and parse JSON from URL."""
    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            return json.loads(response.read().decode('utf-8'))
    except (urllib.error.URLError, json.JSONDecodeError) as e:
        raise UpdateError(f"Failed to fetch {url}: {e}") from e


def latest_release() -> Release | None:
    """Fetch latest release from GitHub. Returns None if no releases found."""
    try:
        releases = _fetch_json(f"{GITHUB_API_URL}/releases")
        if not releases:
            return None
        
        # Find first non-draft release
        for rel in releases:
            if not rel.get("draft", False):
                return Release(
                    tag=rel["tag_name"],
                    name=rel.get("name", rel["tag_name"]),
                    published_at=rel["published_at"],
                    is_prerelease=rel.get("prerelease", False),
                    is_draft=rel.get("draft", False),
                    download_url=f"{GITHUB_API_URL}/zipball/{rel['tag_name']}",
                    changelog=rel.get("body", "")
                )
        return None
    except UpdateError as e:
        logger.warning(f"Cannot check for updates: {e}")
        return None


def current_version() -> str:
    """Get current version from __init__.py."""
    from . import __version__
    return __version__


def has_update() -> bool:
    """Check if a newer version is available on GitHub."""
    try:
        latest = latest_release()
        if not latest:
            return False
        
        current = current_version()
        # Simple version comparison (assumes semantic versioning)
        # For now, just check if the tags are different
        return latest.tag != f"v{current}" and latest.tag != current
    except Exception as e:
        logger.error(f"Error checking for updates: {e}")
        return False


def download_and_extract(release: Release) -> Path:
    """Download and extract release archive. Returns path to extracted directory."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmpdir = Path(tmpdir)
        archive_path = tmpdir / "release.zip"
        
        try:
            logger.info(f"Downloading {release.tag}...")
            urllib.request.urlretrieve(release.download_url, archive_path)
            
            logger.info(f"Extracting {release.tag}...")
            extract_dir = tmpdir / "extracted"
            extract_dir.mkdir()
            
            # On Windows, use built-in zipfile; on Unix, use unzip if available
            if sys.platform == "win32":
                import zipfile
                with zipfile.ZipFile(archive_path, 'r') as z:
                    z.extractall(extract_dir)
            else:
                subprocess.run(['unzip', '-q', str(archive_path), '-d', str(extract_dir)], 
                             check=True)
            
            # GitHub zipball extracts to owner-repo-commit/ directory
            extracted_items = list(extract_dir.glob("*"))
            if len(extracted_items) == 1 and extracted_items[0].is_dir():
                return extracted_items[0]
            return extract_dir
        except Exception as e:
            raise UpdateError(f"Failed to download/extract release: {e}") from e


def install_update(release: Release) -> str:
    """Download and install a release. Returns confirmation message."""
    # Check if we're in a git repo
    repo_root = _find_repo_root()
    if not repo_root:
        raise UpdateError("Not running from a git repository. Cannot install updates.")
    
    try:
        # Fetch the latest commit for this release
        logger.info(f"Fetching {release.tag} from GitHub...")
        
        # Use git directly (requires git to be installed and credentials set up)
        result = subprocess.run(
            ['git', 'fetch', 'origin', f'{release.tag}:refs/remotes/origin/{release.tag}'],
            cwd=repo_root,
            capture_output=True,
            text=True,
            timeout=30
        )
        
        if result.returncode != 0:
            raise UpdateError(f"git fetch failed: {result.stderr}")
        
        # Checkout the tag
        logger.info(f"Checking out {release.tag}...")
        result = subprocess.run(
            ['git', 'checkout', release.tag],
            cwd=repo_root,
            capture_output=True,
            text=True,
            timeout=30
        )
        
        if result.returncode != 0:
            raise UpdateError(f"git checkout failed: {result.stderr}")
        
        logger.info(f"Successfully updated to {release.tag}")
        return f"Updated to {release.tag}. Server restart required."
    except subprocess.TimeoutExpired:
        raise UpdateError("Update download timed out")
    except Exception as e:
        raise UpdateError(f"Installation failed: {e}") from e


def _find_repo_root() -> Path | None:
    """Find the git repository root."""
    path = Path.cwd()
    for _ in range(10):  # Search up to 10 levels
        if (path / ".git").exists():
            return path
        path = path.parent
        if path == path.parent:  # Reached filesystem root
            break
    return None


def update_info() -> dict:
    """Get information about current version and available updates."""
    current = current_version()
    latest = latest_release()
    
    has_update_available = False
    if latest:
        has_update_available = latest.tag != f"v{current}" and latest.tag != current
    
    return {
        "current": current,
        "latest": {
            "tag": latest.tag,
            "name": latest.name,
            "published_at": latest.published_at,
            "is_prerelease": latest.is_prerelease,
            "changelog": latest.changelog
        } if latest else None,
        "has_update": has_update_available,
        "repo": f"{GITHUB_OWNER}/{GITHUB_REPO}",
        "last_checked": datetime.utcnow().isoformat()
    }

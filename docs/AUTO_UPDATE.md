# Event Universe Auto-Update System

## Overview

Event Universe now has built-in support for checking and installing updates directly from GitHub releases. This allows you to push new versions to your GitHub repository and install them through the web interface.

## How It Works

1. **Version Management**: The current version is defined in `src/event_universe/__init__.py` as `__version__`
2. **GitHub Integration**: The system checks for releases on GitHub at `https://api.github.com/repos/{owner}/{repo}/releases`
3. **Git-Based Installation**: Updates are installed by checking out a git tag, so your repository must be properly configured

## Setup Requirements

Before using the auto-update feature, ensure:

1. **Git is installed** and available in your PATH
2. **Repository is cloned with git**: The Event Universe directory must be a git repository with a configured remote
3. **GitHub credentials** (optional): If the repository is private, you'll need SSH keys or credentials configured for git
4. **Admin access**: Only users with the "admin" role can install updates

## Usage

### For Developers (Pushing Updates)

1. **Update the version** in `src/event_universe/__init__.py`:
   ```python
   __version__ = "0.2.0"
   ```

2. **Commit and tag**:
   ```bash
   git add src/event_universe/__init__.py
   git commit -m "Release version 0.2.0"
   git tag v0.2.0  # or just 0.2.0
   ```

3. **Push to GitHub**:
   ```bash
   git push origin main --tags
   ```

4. **Create a GitHub Release** (optional but recommended):
   - Go to your GitHub repository
   - Create a new release from the tag
   - Add changelog/release notes in the description
   - Publish the release

### For Administrators (Installing Updates)

1. **Navigate to Settings > Updates** in the Event Universe Control Center
2. **Check Current Version**: The page displays your current version and latest available version
3. **View Changelog**: If available, the changelog from GitHub is displayed
4. **Install Update**: Click "Install update" to download and install the latest version
5. **Restart Server**: The system will prompt you to restart after installation

The update process will:
- Fetch the latest release tag from GitHub
- Check it out using git
- Reload the Python code

**Note**: You may need to manually restart the Python server after installation, depending on your deployment setup.

## Configuration

The system uses these defaults:
- **GitHub Owner**: `firstserved`
- **GitHub Repository**: `event-universe`

To customize this, edit `src/event_universe/update.py`:

```python
GITHUB_OWNER = "your-github-org"
GITHUB_REPO = "your-repo-name"
```

## Troubleshooting

### "No releases found"
- Ensure releases are created on GitHub (not just tags)
- Check that the repository is public or credentials are configured
- Release must not be marked as draft

### "git checkout failed"
- Ensure git is installed: `git --version`
- Ensure the repository is initialized: `ls -la .git`
- Check git remote: `git remote -v`

### "Cannot fetch from GitHub"
- Check internet connectivity
- If the repository is private, configure git credentials or SSH keys
- Check firewall/proxy settings

### "Update installed but server not restarting"
- The update system does not automatically restart Python
- You'll need to restart manually using your deployment method:
  - Systemd: `systemctl restart event-universe`
  - Docker: `docker restart event-universe`
  - Manual: Stop the Python process and start it again

## Implementation Details

### Key Files

- **`src/event_universe/update.py`**: Core update logic
  - `latest_release()`: Fetch latest release from GitHub
  - `has_update()`: Check if a newer version is available
  - `install_update()`: Download and install a release
  - `update_info()`: Get detailed update information

- **`src/event_universe/web/views_ops.py`**: Web interface
  - `settings_updates()`: Display updates page
  - `settings_updates_post()`: Handle installation requests

- **`src/event_universe/web/app.py`**: Route registration
  - GET `/settings/updates`: Show updates page
  - POST `/settings/updates`: Install update (admin only)

- **`src/event_universe/web/ui.py`**: Navigation
  - Added "Updates" link to PLATFORM section

### Version Comparison

The system uses simple tag comparison:
- Checks if latest tag differs from current version
- Assumes semantic versioning (v0.2.0, 0.2.0, etc.)
- Future versions could implement full semantic version comparison

### Security

- Update installation requires admin role
- All git operations use the same user permissions as the Event Universe process
- GitHub API calls use public endpoint (no authentication needed for public repos)
- No secrets are stored in the web code

## Example Workflow

```bash
# 1. Make changes and test locally
# ... development work ...

# 2. Update version
echo '__version__ = "0.2.0"' > src/event_universe/__init__.py

# 3. Commit and tag
git add -A
git commit -m "Release version 0.2.0 - Add OSM tiles to coverage dashboard"
git tag v0.2.0

# 4. Push to GitHub
git push origin main --tags

# 5. Create release on GitHub (optional)
# Go to GitHub > Releases > Draft new release
# Select tag v0.2.0
# Add changelog in description
# Publish

# 6. Install in Control Center
# Navigate to Settings > Updates
# Click "Install update"
# Server automatically checks out v0.2.0 and reloads
```

## Future Enhancements

Potential improvements to the update system:

1. **Auto-restart**: Automatically restart the Python server after installation
2. **Update notifications**: Show badge/notification when updates are available
3. **Rollback support**: Easy rollback to previous version
4. **Pre-release opt-in**: Option to install pre-release versions
5. **Update schedule**: Option to schedule updates for off-peak times
6. **Health check**: Verify server health after update before marking as complete

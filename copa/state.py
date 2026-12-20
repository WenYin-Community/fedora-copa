"""State management - track Copr/OBS repo enable status"""

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

STATE_DIR = Path.home() / ".local" / "share" / "copa"
STATE_FILE = STATE_DIR / "state.json"


@dataclass
class CoprState:
    """State of a single Copr repo"""
    owner: str
    project: str
    repo_id: str
    enabled_by_copa: bool
    enabled_at: str  # ISO format
    installed_packages: list[str] = field(default_factory=list)
    chroot: str = ""


@dataclass
class OBSState:
    """State of a single OBS repo"""
    project: str
    repository: str
    repo_file_name: str
    enabled_by_copa: bool
    enabled_at: str  # ISO format
    installed_packages: list[str] = field(default_factory=list)
    fedora_version: str = ""


@dataclass
class AppState:
    """Application state"""
    copr_repos: list[CoprState] = field(default_factory=list)
    obs_repos: list[OBSState] = field(default_factory=list)
    last_updated: str = ""  # ISO format

    @classmethod
    def load(cls, path: Path | None = None) -> "AppState":
        """Load state file"""
        state_path = path or STATE_FILE

        if not state_path.exists():
            return cls()

        try:
            with open(state_path, encoding="utf-8") as f:
                data = json.load(f)

            state = cls()
            state.last_updated = data.get("last_updated", "")

            # Skip individual malformed entries instead of discarding all state
            for repo_data in data.get("copr_repos", []):
                try:
                    state.copr_repos.append(CoprState(**repo_data))
                except TypeError:
                    continue

            for repo_data in data.get("obs_repos", []):
                try:
                    state.obs_repos.append(OBSState(**repo_data))
                except TypeError:
                    continue

            return state
        except (OSError, json.JSONDecodeError, TypeError, AttributeError):
            return cls()

    def save(self, path: Path | None = None) -> None:
        """Save state file (atomic: write temp file, then rename)"""
        import os
        import tempfile

        state_path = path or STATE_FILE
        state_path.parent.mkdir(parents=True, exist_ok=True)

        self.last_updated = datetime.now().isoformat()

        data = {
            "copr_repos": [asdict(repo) for repo in self.copr_repos],
            "obs_repos": [asdict(repo) for repo in self.obs_repos],
            "last_updated": self.last_updated,
        }

        fd, tmp_path = tempfile.mkstemp(
            dir=state_path.parent, prefix=".state-", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            os.replace(tmp_path, state_path)
        except OSError:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise

    def add_copr_repo(
        self,
        owner: str,
        project: str,
        repo_id: str,
        chroot: str,
        enabled_by_copa: bool = True,
    ) -> None:
        """Add Copr repo state"""
        # Check if already exists
        for repo in self.copr_repos:
            if repo.owner == owner and repo.project == project:
                # Update existing record
                repo.repo_id = repo_id
                repo.chroot = chroot
                repo.enabled_by_copa = enabled_by_copa
                return

        # Add new record
        self.copr_repos.append(CoprState(
            owner=owner,
            project=project,
            repo_id=repo_id,
            enabled_by_copa=enabled_by_copa,
            enabled_at=datetime.now().isoformat(),
            chroot=chroot,
        ))

    def get_copr_repo(self, owner: str, project: str) -> CoprState | None:
        """Get Copr repo state"""
        for repo in self.copr_repos:
            if repo.owner == owner and repo.project == project:
                return repo
        return None

    def remove_copr_repo(self, owner: str, project: str) -> bool:
        """Remove Copr repo state"""
        for i, repo in enumerate(self.copr_repos):
            if repo.owner == owner and repo.project == project:
                self.copr_repos.pop(i)
                return True
        return False

    def was_enabled_by_copa(self, owner: str, project: str) -> bool:
        """Check if enabled by copa"""
        repo = self.get_copr_repo(owner, project)
        return repo.enabled_by_copa if repo else False

    def set_copr_enabled(self, owner: str, project: str, enabled: bool) -> bool:
        """Update the enabled flag for a managed Copr repo."""
        repo = self.get_copr_repo(owner, project)
        if repo is None:
            return False
        repo.enabled_by_copa = enabled
        return True

    def add_obs_repo(
        self,
        project: str,
        repository: str,
        repo_file_name: str,
        fedora_version: str,
        enabled_by_copa: bool = True,
    ) -> None:
        """Add OBS repo state"""
        # Check if already exists
        for repo in self.obs_repos:
            if repo.project == project:
                # Update existing record
                repo.repository = repository
                repo.repo_file_name = repo_file_name
                repo.fedora_version = fedora_version
                repo.enabled_by_copa = enabled_by_copa
                return

        # Add new record
        self.obs_repos.append(OBSState(
            project=project,
            repository=repository,
            repo_file_name=repo_file_name,
            enabled_by_copa=enabled_by_copa,
            enabled_at=datetime.now().isoformat(),
            fedora_version=fedora_version,
        ))

    def get_obs_repo(self, project: str) -> OBSState | None:
        """Get OBS repo state"""
        for repo in self.obs_repos:
            if repo.project == project:
                return repo
        return None

    def remove_obs_repo(self, project: str) -> bool:
        """Remove OBS repo state"""
        for i, repo in enumerate(self.obs_repos):
            if repo.project == project:
                self.obs_repos.pop(i)
                return True
        return False

    def was_obs_enabled_by_copa(self, project: str) -> bool:
        """Check if OBS repo was enabled by copa"""
        repo = self.get_obs_repo(project)
        return repo.enabled_by_copa if repo else False

    def set_obs_enabled(self, project: str, enabled: bool) -> bool:
        """Update the enabled flag for a managed OBS repo."""
        repo = self.get_obs_repo(project)
        if repo is None:
            return False
        repo.enabled_by_copa = enabled
        return True

    def remove_installed_package(self, package_name: str) -> bool:
        """Remove *package_name* from every managed repo's package list."""
        changed = False
        for repo in self.copr_repos:
            if package_name in repo.installed_packages:
                repo.installed_packages.remove(package_name)
                changed = True
        for obs_repo in self.obs_repos:
            if package_name in obs_repo.installed_packages:
                obs_repo.installed_packages.remove(package_name)
                changed = True
        return changed

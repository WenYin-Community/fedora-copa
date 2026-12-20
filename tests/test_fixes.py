"""Regression tests for the 0.9.15 hardening pass."""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from copr.v3.exceptions import CoprConfigException

from copa.cli import create_parser, main
from copa.commands.admin import cmd_audit, cmd_doctor, cmd_remove
from copa.commands.info import cmd_info
from copa.commands.install import cmd_install
from copa.commands.list import cmd_list
from copa.commands.query import cmd_provides, cmd_repoquery
from copa.commands.search import cmd_search
from copa.config import Config
from copa.copr_backend import CoprBackend
from copa.dnf_backend import DnfBackend, Package
from copa.obs_backend import OBSBackend


def make_package(name="vim", evr="0:9.2-1.fc45"):
    return Package(
        name=name,
        version="9.2",
        release="1.fc45",
        arch="x86_64",
        summary="test package",
        repo="fedora",
        evr=evr,
    )


def test_package_nevra_strips_zero_epoch():
    assert make_package().nevra == "vim-9.2-1.fc45.x86_64"
    assert make_package(evr="2:9.2-1.fc45").nevra == "vim-2:9.2-1.fc45.x86_64"


def test_parse_repolist_three_column_output():
    backend = DnfBackend(binary="dnf5")
    repos = backend._parse_repolist(
        "repo id    repo name    status\n"
        "fedora     Fedora 45     enabled\n"
        "myrepo     My Repo       disabled\n"
    )
    assert [(r.id, r.name, r.enabled) for r in repos] == [
        ("fedora", "Fedora 45", True),
        ("myrepo", "My Repo", False),
    ]


def test_query_requires_falls_back_to_installed():
    backend = DnfBackend(binary="dnf5")
    backend._run = MagicMock(side_effect=[
        SimpleNamespace(returncode=0, stdout="", stderr=""),
        SimpleNamespace(returncode=0, stdout="libc.so.6\n", stderr=""),
    ])
    assert backend.query_requires("cc-switch") == ["libc.so.6"]
    assert backend._run.call_args_list[1].args[0] == [
        "repoquery", "--requires", "cc-switch", "--installed"
    ]


def test_copr_backend_bad_config_is_graceful(monkeypatch, capsys):
    monkeypatch.setattr(
        "copa.copr_backend.Client.create_from_config_file",
        MagicMock(side_effect=CoprConfigException("bad copr_url")),
    )
    backend = CoprBackend()
    assert backend.client is None
    assert backend.search_projects("vim") == []
    assert backend.get_project("user", "project") is None
    assert "Invalid Copr configuration" in capsys.readouterr().err


def test_copr_search_unexpected_error_returns_empty(monkeypatch, capsys):
    backend = CoprBackend.__new__(CoprBackend)
    proxy = MagicMock()
    proxy.search.side_effect = RuntimeError("unexpected")
    backend.client = SimpleNamespace(project_proxy=proxy)
    assert backend.search_projects("vim") == []
    assert "Copr search error" in capsys.readouterr().err


def test_obs_remove_repo_file_only_removes_exact_path(tmp_path, monkeypatch):
    monkeypatch.setattr("copa.obs_backend.OBS_REPO_DIR", tmp_path)
    backend = OBSBackend()
    with patch("subprocess.run") as run:
        run.return_value = MagicMock(returncode=0)
        assert backend.remove_repo_file("home:user:my_project") is True
    run.assert_called_once_with(
        ["sudo", "rm", "-f", str(tmp_path / "home:user:my_project.repo")]
    )
    backend.close()


def test_search_json_conflict_output(capsys):
    args = create_parser().parse_args(
        ["search", "--obs-only", "--no-obs", "--json", "vim"]
    )
    args.config = Config()
    assert cmd_search(args) == 1
    assert "error" in json.loads(capsys.readouterr().out)


def test_list_without_packages_does_not_construct_copr(monkeypatch):
    monkeypatch.setattr(
        "copa.state.AppState.load",
        lambda: SimpleNamespace(copr_repos=[], obs_repos=[]),
    )
    monkeypatch.setattr(
        "copa.copr_backend.CoprBackend",
        lambda: (_ for _ in ()).throw(AssertionError("must not construct CoprBackend")),
    )
    args = create_parser().parse_args(["list", "--json"])
    assert cmd_list(args) == 0


def test_remove_updates_managed_state(monkeypatch):
    class Dnf:
        def search_installed(self, keyword):
            return [make_package()]

        def remove(self, package):
            return True

    class State:
        def __init__(self):
            self.removed = []

        def remove_installed_package(self, package):
            self.removed.append(package)
            return True

        def save(self):
            pass

    state = State()
    monkeypatch.setattr("copa.dnf_backend.DnfBackend", lambda **kw: Dnf())
    monkeypatch.setattr("copa.state.AppState.load", lambda: state)
    args = create_parser().parse_args(["remove", "-y", "vim"])
    args.config = Config()
    assert cmd_remove(args) == 0
    assert state.removed == ["vim"]


def test_repoquery_reaches_command(monkeypatch):
    class Dnf:
        def query_requires(self, package):
            return ["libc.so.6"]

    monkeypatch.setattr("copa.commands.query._make_dnf", lambda args: Dnf())
    args = create_parser().parse_args(["repoquery", "vim", "--requires", "--json"])
    args.config = Config()
    assert cmd_repoquery(args) == 0


def test_provides_reaches_command(monkeypatch):
    class Dnf:
        def search_providers(self, path):
            return ["vim-enhanced-9.2-1.fc45.x86_64"]

    monkeypatch.setattr("copa.commands.query._make_dnf", lambda args: Dnf())
    args = create_parser().parse_args(["provides", "/usr/bin/vim", "--json"])
    args.config = Config()
    assert cmd_provides(args) == 0


def test_info_falls_back_to_installed(monkeypatch):
    class Dnf:
        binary = "dnf5"

        def get_enabled_repos(self, **kwargs):
            return {"fedora": [], "rpmfusion": [], "terra": []}

        def search_installed(self, package):
            return [make_package()]

    class Copr:
        def search_projects(self, package):
            return []

    monkeypatch.setattr("copa.commands.info._make_dnf", lambda args: Dnf())
    monkeypatch.setattr("copa.copr_backend.CoprBackend", lambda: Copr())
    monkeypatch.setattr("copa.commands.info._search_obs_packages", lambda dnf, pkg: [])
    args = create_parser().parse_args(["info", "vim", "--json"])
    args.config = Config()
    assert cmd_info(args) == 0


def test_audit_includes_system_copr_repo(monkeypatch):
    class Dnf:
        binary = "dnf5"

        def get_fedora_version(self):
            return 45

        def get_chroot(self):
            return "fedora-45-x86_64"

        def is_fedora(self):
            return True

        def get_enabled_repos(self, **kwargs):
            return {
                "copr": ["copr:copr.fedorainfracloud.org:user:project"],
                "fedora": [],
                "rpmfusion": [],
                "terra": [],
            }

    class Copr:
        def get_project(self, owner, project):
            return None

    class ObsCtx:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def installed_repo_ids(self):
            return set()

    monkeypatch.setattr("copa.commands.admin._make_dnf", lambda args: Dnf())
    monkeypatch.setattr("copa.copr_backend.CoprBackend", lambda: Copr())
    monkeypatch.setattr("copa.obs_backend.OBSBackend", ObsCtx)
    monkeypatch.setattr(
        "copa.state.AppState.load",
        lambda: SimpleNamespace(copr_repos=[], obs_repos=[]),
    )
    args = SimpleNamespace(config=Config(), json=True)
    assert cmd_audit(args) == 1


def test_install_local_uses_nevra(monkeypatch):
    class Dnf:
        binary = "dnf5"

        def __init__(self):
            self.installed = []

        def get_enabled_repos(self, **kwargs):
            return {"fedora": ["fedora"], "rpmfusion": [], "terra": []}

        def get_fedora_version(self):
            return 45

        def search_in_repos(self, keyword, repo_ids):
            return [make_package()]

        def install(self, package, repo=None):
            self.installed.append(package)
            return True

    class ObsCtx:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    dnf = Dnf()
    monkeypatch.setattr("copa.commands.install._make_dnf", lambda args: dnf)
    monkeypatch.setattr("copa.obs_backend.OBSBackend", ObsCtx)
    monkeypatch.setattr(
        "copa.state.AppState.load",
        lambda: SimpleNamespace(),
    )
    args = create_parser().parse_args(["install", "--official-only", "-y", "vim"])
    args.config = Config()
    assert cmd_install(args) == 0
    assert dnf.installed == ["vim-9.2-1.fc45.x86_64"]


def test_doctor_json_does_not_require_copr_network(monkeypatch, capsys):
    class Response:
        status_code = 200

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        def head(self, *args, **kwargs):
            return Response()

        def close(self):
            pass

    monkeypatch.setattr("copa.utils.check_command_exists", lambda command: command == "dnf5")
    monkeypatch.setattr(
        "subprocess.run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=0, stdout="dnf5 5.0\n", stderr=""
        ),
    )
    monkeypatch.setattr("httpx.Client", Client)
    args = SimpleNamespace(json=True)
    assert cmd_doctor(args) == 0
    assert json.loads(capsys.readouterr().out)["ready"] is True


def test_main_rejects_json_for_install(capsys):
    assert main(["--json", "install", "vim"]) == 1
    assert "--json" in capsys.readouterr().err

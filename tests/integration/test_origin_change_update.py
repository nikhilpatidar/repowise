"""An index written under an older code origin rule, brought up to date by one update."""

from __future__ import annotations

import json
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

import pytest
from click.testing import CliRunner

from repowise.cli.helpers import release_update_lock
from repowise.cli.main import cli
from repowise.core import code_origin
from repowise.core.analysis.execution_graph import is_excluded_execution_path
from repowise.core.workspace import contracts

_APP = """\
from flask import Flask

app = Flask(__name__)


@app.route("/{name}/items")
def items():
    return []
"""


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@e.x", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


def _run(command: str, repo: Path) -> None:
    result = CliRunner().invoke(cli, [command, str(repo), "--index-only"], catch_exceptions=False)
    release_update_lock(repo)
    assert result.exit_code == 0, result.output


def _forget_paths() -> None:
    code_origin.path_origin.cache_clear()
    is_excluded_execution_path.cache_clear()


def _stored(repo: Path) -> dict[str, object]:
    with closing(sqlite3.connect(repo / ".repowise" / "wiki.db")) as db:
        origins = dict(db.execute("SELECT file_path, code_origin FROM health_file_metrics"))
        routes = sorted(db.execute("SELECT method, path, file_path FROM http_routes"))
    store = json.loads((repo / ".repowise" / "contracts.json").read_text(encoding="utf-8"))
    ends = sorted((c["role"], c["contract_id"], c["file_path"]) for c in store["contracts"])
    return {"origins": origins, "routes": routes, "contracts": ends}


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "shop"
    for folder, name in (("web", "shop"), ("web/examples/hello", "hello")):
        (root / folder).mkdir(parents=True)
        (root / folder / "app.py").write_text(_APP.format(name=name), encoding="utf-8")
    monkeypatch.setenv("REPOWISE_DB_URL", f"sqlite+aiosqlite:///{root / '.repowise' / 'wiki.db'}")
    (root / ".repowise").mkdir()
    _git(root, "init", "-q")
    _git(root, "add", "web")
    _git(root, "commit", "-qm", "init")
    return root


def test_an_update_leaves_no_rows_read_under_the_old_rule(repo: Path) -> None:
    example = "web/examples/hello/app.py"
    with pytest.MonkeyPatch.context() as before:
        before.setattr(code_origin, "_is_nested_example", lambda _path: False)
        before.setattr(contracts, "CONTRACTS_VERSION", contracts.CONTRACTS_VERSION - 1)
        _forget_paths()
        _run("init", repo)
    _forget_paths()
    state_path = repo / ".repowise" / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["health_analyzer_version"] -= 1
    state_path.write_text(json.dumps(state), encoding="utf-8")
    store_path = repo / ".repowise" / "contracts.json"
    store = json.loads(store_path.read_text(encoding="utf-8"))
    store["version"] = contracts.CONTRACTS_VERSION - 1
    store_path.write_text(json.dumps(store), encoding="utf-8")
    old = _stored(repo)
    assert old["origins"][example] == "production"
    assert ("GET", "/hello/items", example) in old["routes"]

    _run("update", repo)
    updated = _stored(repo)

    assert updated["origins"][example] == "docs_example"
    assert updated["routes"] == [("GET", "/shop/items", "web/app.py")]
    _run("init", repo)
    assert updated == _stored(repo)

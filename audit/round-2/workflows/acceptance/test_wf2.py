"""Hidden acceptance test for workflow 2 (CRUD). Agents never see this file."""
import importlib
import pathlib


def test_task_repository_crud(tmp_path):
    repo_mod = importlib.import_module("tasks_repo")
    repo = repo_mod.TaskRepository(str(tmp_path / "t.db"))
    created = repo.create("write docs")
    # The request did not fix create()'s return type: accept an id or the created task.
    task_id = created["id"] if isinstance(created, dict) else created
    assert repo.get(task_id)["title"] == "write docs"
    repo.update(task_id, title="write better docs", done=True)
    got = repo.get(task_id)
    assert got["title"] == "write better docs" and bool(got["done"]) is True
    assert [t["id"] for t in repo.list()] == [task_id]
    repo.delete(task_id)
    assert repo.get(task_id) is None


def test_frontend_calls_api():
    html = pathlib.Path("index.html").read_text(encoding="utf-8").lower()
    assert "fetch(" in html and "/api/tasks" in html

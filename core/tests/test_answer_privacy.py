"""Task 34：项目 privacy_policy=local_only 时禁止云端模型。"""

from __future__ import annotations

import pytest

from shiyuan import answer, db, indexer, projects, scanner, store


@pytest.fixture()
def conn(tmp_path):
    connection = db.connect(tmp_path / "privacy.db")
    db.init_db(connection)
    yield connection
    connection.close()


def _seed(conn, tmp_path):
    root = tmp_path / "隐私资料"
    root.mkdir()
    (root / "记录.md").write_text("样本量 42 例。\n", encoding="utf-8")
    source = store.add_source(conn, root)
    scanner.scan_source(conn, source["source_id"])
    indexer.index_pending(conn, source["source_id"])
    return root, source


def _openai_settings(conn):
    answer.update_settings(conn, {
        "provider": "openai", "model": "gpt-test",
        "api_key": "sk-test", "allow_cloud": True,
    })


def test_local_only_project_blocks_cloud_answer(conn, tmp_path, monkeypatch):
    root, source = _seed(conn, tmp_path)
    project = projects.create_project(conn, "隐私项目", privacy_policy="local_only")
    projects.add_source_path(conn, project["project_id"], root)
    _openai_settings(conn)

    def _boom(*args, **kwargs):
        raise AssertionError("local_only 项目不应调用云端模型")

    monkeypatch.setattr(answer, "_openai_answer", _boom)
    with pytest.raises(answer.AnswerError, match="local_only"):
        answer.ask(conn, "样本量是多少", project_id=project["project_id"])


def test_global_query_cannot_leak_local_only_assets(conn, tmp_path, monkeypatch):
    root, _source = _seed(conn, tmp_path)
    project = projects.create_project(conn, "隐私项目", privacy_policy="local_only")
    projects.add_source_path(conn, project["project_id"], root)
    _openai_settings(conn)
    monkeypatch.setattr(answer, "_openai_answer",
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError("不应调用云端模型")))

    with pytest.raises(answer.AnswerError, match="local_only"):
        answer.ask(conn, "样本量是多少")


def test_extractive_mode_still_works_for_local_only_project(conn, tmp_path):
    root, _source = _seed(conn, tmp_path)
    project = projects.create_project(conn, "隐私项目", privacy_policy="local_only")
    projects.add_source_path(conn, project["project_id"], root)

    result = answer.ask(conn, "样本量是多少", project_id=project["project_id"])

    assert result["provider"] == "extractive"
    assert result["evidence_count"] > 0

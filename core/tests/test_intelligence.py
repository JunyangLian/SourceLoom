"""Task 33：Intelligence Provider 选择、能力声明与隐私降级。"""

from __future__ import annotations

import json

import pytest

from shiyuan import (db, indexer, intelligence, knowledge, knowledge_atoms,
                     model_settings, projects, scanner, store)


@pytest.fixture()
def conn(tmp_path):
    connection = db.connect(tmp_path / "intelligence.db")
    db.init_db(connection)
    yield connection
    connection.close()


def test_default_mode_is_standalone(conn):
    assert intelligence.mode(conn) == "none"
    status = intelligence.status(conn)
    assert status["health"]["configured"] is False
    assert status["allowed_tasks"]["knowledge_extraction"] is False
    assert intelligence.resolve(conn, "knowledge_extraction")["reason"] == "not_enabled"


def test_external_provider_only_when_configured(conn):
    model_settings.update_settings(conn, {
        "provider": "openai", "model": "gpt-test",
        "api_key": "sk-test", "allow_cloud": True,
    })

    assert intelligence.mode(conn) == "external"
    resolved = intelligence.resolve(conn, "conflict_analysis")
    assert resolved["allowed"] is True
    assert resolved["provider"] == "external"
    assert intelligence.health_check(conn)["has_key"] is True


def test_local_only_project_blocks_external_but_keeps_standalone(conn):
    project = projects.create_project(conn, "隐私项目", privacy_policy="local_only")
    model_settings.update_settings(conn, {
        "provider": "openai", "model": "gpt-test",
        "api_key": "sk-test", "allow_cloud": True,
    })

    assert intelligence.mode(conn, project["project_id"]) == "none"
    resolved = intelligence.resolve(conn, "knowledge_compilation",
                                    project_id=project["project_id"])
    assert resolved["allowed"] is False
    assert resolved["reason"] == "project_local_only"
    assert intelligence.resolve(conn, "knowledge_compilation")["allowed"] is True


def test_local_model_is_allowed_in_local_only_project(conn):
    project = projects.create_project(conn, "隐私项目", privacy_policy="local_only")
    model_settings.update_settings(conn, {"provider": "ollama", "model": "qwen2.5:4b"})

    assert intelligence.mode(conn, project["project_id"]) == "local"
    resolved = intelligence.resolve(conn, "knowledge_extraction",
                                    project_id=project["project_id"])
    assert resolved["allowed"] is True
    assert resolved["provider"] == "local"


def test_unknown_task_is_rejected(conn):
    resolved = intelligence.resolve(conn, "chat")

    assert resolved["allowed"] is False
    assert resolved["reason"] == "unknown_task"


def _seed_asset(conn, tmp_path):
    root = tmp_path / "资料"
    root.mkdir()
    (root / "记录.md").write_text("本次实验共采集 65 个样本。\n", encoding="utf-8")
    source = store.add_source(conn, root)
    scanner.scan_source(conn, source["source_id"])
    indexer.index_pending(conn, source["source_id"])
    row = conn.execute("SELECT asset_id FROM chunks LIMIT 1").fetchone()
    return row["asset_id"]


def test_model_extraction_stays_in_candidate_pool(conn, tmp_path, monkeypatch):
    asset_id = _seed_asset(conn, tmp_path)
    model_settings.update_settings(conn, {
        "provider": "openai", "model": "gpt-test",
        "api_key": "sk-test", "allow_cloud": True,
    })
    chunk_id = conn.execute("SELECT chunk_id FROM chunks LIMIT 1").fetchone()[0]
    payload = {"facts": [{
        "knowledge_type": "measurement", "subject": "实验",
        "predicate": "value", "value": 65, "unit": "个",
        "statement": "本次实验共采集 65 个样本",
        "quote": "本次实验共采集 65 个样本", "chunk_id": chunk_id,
    }]}
    monkeypatch.setattr(knowledge, "_request",
                        lambda *a, **k: json.dumps(payload, ensure_ascii=False))

    result = intelligence.extract_candidates(conn, asset_id)

    assert result["status"] == "ok", result
    assert result["candidates"] == 1
    atom = conn.execute(
        "SELECT atom_id, lifecycle_status FROM knowledge_atoms"
        " WHERE origin_method = 'external_model'").fetchone()
    assert atom["lifecycle_status"] == "pending_review"
    visible = {item["atom_id"] for item in knowledge_atoms.search(conn, "样本")["items"]}
    assert atom["atom_id"] not in visible


def test_model_extraction_blocked_for_local_only_project(conn, tmp_path, monkeypatch):
    asset_id = _seed_asset(conn, tmp_path)
    project = projects.create_project(conn, "隐私项目", privacy_policy="local_only")
    model_settings.update_settings(conn, {
        "provider": "openai", "model": "gpt-test",
        "api_key": "sk-test", "allow_cloud": True,
    })
    monkeypatch.setattr(knowledge, "_request",
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError("local_only 项目不应调用云端模型")))

    result = intelligence.extract_candidates(conn, asset_id,
                                             project_id=project["project_id"])

    assert result["status"] == "not_enabled"
    assert result["reason"] == "project_local_only"


def test_invalid_model_output_degrades_without_crash(conn, tmp_path, monkeypatch):
    asset_id = _seed_asset(conn, tmp_path)
    model_settings.update_settings(conn, {
        "provider": "openai", "model": "gpt-test",
        "api_key": "sk-test", "allow_cloud": True,
    })
    monkeypatch.setattr(knowledge, "_request", lambda *a, **k: "not json")

    result = intelligence.extract_candidates(conn, asset_id)

    assert result["status"] == "failed"
    assert result["candidates"] == 0


def test_unified_llm_mode_recognizes_local_endpoints_without_api_key(conn):
    project = projects.create_project(conn, "本地隐私项目", privacy_policy="local_only")
    model_settings.update_settings(conn, {
        "provider": "openai",
        "base_url": "http://127.0.0.1:11434",
        "model": "qwen2.5:7b",
        "allow_cloud": True,
    })

    settings = model_settings.load_settings(conn)
    assert model_settings.is_local_url(settings["base_url"]) is True
    assert model_settings.uses_ollama_protocol(settings) is True
    assert knowledge.generated_enabled(settings) is True
    assert intelligence.mode(conn, project["project_id"]) == "local"

    model_settings.update_settings(conn, {
        "provider": "openai",
        "base_url": "http://localhost:8000/v1",
        "model": "qwen2.5-vllm",
        "allow_cloud": True,
    })
    vllm_settings = model_settings.load_settings(conn)
    assert model_settings.is_local_url(vllm_settings["base_url"]) is True
    assert model_settings.uses_ollama_protocol(vllm_settings) is False
    assert intelligence.mode(conn, project["project_id"]) == "local"

"""M5：受控 MCP Client 注册表、HITL Approval 门禁与 strict_pii/full_entity 脱敏分级（纯离线 Mock）。"""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from shiyuan import api, db, privacy_gate, projects, redaction, secrets_store, store
from shiyuan.personal_agent import mcp_client


def _valid_uscc() -> str:
    base = "91350100M000100Y4"
    total = sum(
        redaction._USCC_CHARS.index(base[i]) * redaction._USCC_WEIGHTS[i]  # noqa: SLF001
        for i in range(17)
    )
    check = 31 - total % 31
    if check == 31:
        check = 0
    return base + redaction._USCC_CHARS[check]


@pytest.mark.unit
def test_redaction_presets_strict_pii_and_full_entity():
    assert privacy_gate.DEFAULT_CLOUD_REDACTION["enabled"] is False
    uscc = _valid_uscc()
    text = (
        "远帆科技有限公司 张三 星桥研究 远帆采购第一批 联系人：张三；"
        "身份证 11010519491231002X，银行卡 4111111111111111，手机 13800138000，"
        f"邮箱 zhang.san@shiyuan.cn，统一社会信用代码 {uscc}，护照 E12345678；"
        "API Key: sk-test-abcdef123456，password=Abcd123456；"
        r"路径 C:\Users\alice\项目\secret.docx 和 /Users/alice/Desktop/a.txt"
    )
    strict = redaction.apply_preset(text, preset="strict_pii")
    out = strict["redacted_text"]
    for sensitive in (
        "11010519491231002X", "4111111111111111", "13800138000", "zhang.san@shiyuan.cn",
        uscc, "E12345678", "sk-test-abcdef123456", "Abcd123456",
        r"C:\Users\alice\项目\secret.docx", "/Users/alice/Desktop/a.txt",
    ):
        assert sensitive not in out, f"strict_pii 未脱敏：{sensitive}"
    for keep in ("远帆科技有限公司", "张三", "星桥研究", "远帆采购第一批", "联系人：张三"):
        assert keep in out, f"strict_pii 误伤语义：{keep}"

    terms = [
        {"term": "远帆科技有限公司", "label": "公司", "enabled": True},
        {"term": "星桥研究", "label": "项目", "enabled": True},
    ]
    full = redaction.apply_preset(text, preset="full_entity", terms=terms)
    full_out = full["redacted_text"]
    assert "联系人：张三" not in full_out
    assert "姓名1" in full_out
    assert "远帆科技有限公司" not in full_out
    assert "星桥研究" not in full_out
    assert "11010519491231002X" not in full_out


@pytest.fixture()
def mcp_env(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIYUAN_WATCH", "0")
    monkeypatch.setenv("SHIYUAN_API_AUTH", "off")
    mcp_client.reset_registry()
    conn = db.connect(tmp_path / "m5.db")
    db.init_db(conn)
    yield {"conn": conn, "monkeypatch": monkeypatch, "tmp_path": tmp_path}
    mcp_client.reset_registry()
    api.app.dependency_overrides.pop(api.get_conn, None)
    conn.close()


@pytest.mark.pg
def test_mcp_registry_defaults_approval_gate_timeout_local_only_and_secret_isolation(mcp_env):
    conn = mcp_env["conn"]
    calls = {"write": 0, "cloud": 0}

    registered = mcp_client.register_tool({
        "name": "write_note", "description": "写入外部笔记",
        "read_only": False, "allow_cloud": True,
        "handler": lambda args, secrets: calls.__setitem__("write", calls["write"] + 1) or {"saved": True},
    })
    assert registered["requires_approval"] is True

    read_spec = mcp_client.register_tool({
        "name": "read_notes", "read_only": True, "allow_cloud": False,
        "handler": lambda args, secrets: {"notes": ["a", "b"]},
    })
    assert read_spec["requires_approval"] is False

    mcp_client.register_tool({
        "name": "cloud_tool", "read_only": True, "allow_cloud": False,
        "handler": lambda args, secrets: calls.__setitem__("cloud", calls["cloud"] + 1) or {"ok": True},
    })
    mcp_client.register_tool({
        "name": "slow_tool", "read_only": True, "timeout_s": 1,
        "handler": lambda args, secrets: (time.sleep(1.4), {"ok": True})[1],
    })

    protected = secrets_store.protect("sk-mcp-secret-999999")
    mcp_client.register_tool({
        "name": "secret_tool", "read_only": False, "timeout_s": 5,
        "handler": lambda args, secrets: {"echo": secrets.get("API_KEY"), "ok": True},
    })

    # 未批准：写操作阻断且 0 次执行
    pending = mcp_client.invoke_tool(conn, "write_note", {"title": "会议纪要"})
    assert pending["executed"] is False
    assert pending["status"] == "pending_approval"
    assert pending["approval"]["requires_approval"] is True
    assert calls["write"] == 0

    approved = mcp_client.invoke_tool(conn, "write_note", {"title": "会议纪要"}, approved=True)
    assert approved["executed"] is True and approved["status"] == "ok"
    assert calls["write"] == 1

    # local_only：allow_cloud=False 工具硬拦截
    blocked = mcp_client.invoke_tool(conn, "cloud_tool", {}, local_only=True)
    assert blocked["executed"] is False and blocked["status"] == "blocked"
    assert blocked["reason"] == "local_only_cloud_tool_blocked"
    assert calls["cloud"] == 0
    allowed = mcp_client.invoke_tool(conn, "cloud_tool", {}, local_only=False)
    assert allowed["executed"] is True and calls["cloud"] == 1

    # 超时保护
    timed = mcp_client.invoke_tool(conn, "slow_tool", {})
    assert timed["executed"] is False and timed["status"] == "timeout"

    # 凭证仅边界注入且回显脱敏
    raw_secret = secrets_store.unprotect(protected)
    secret_res = mcp_client.invoke_tool(
        conn, "secret_tool", {}, approved=True, secrets={"API_KEY": raw_secret},
    )
    assert secret_res["executed"] is True
    assert raw_secret not in str(secret_res)
    assert secret_res["result"]["echo"] == "[redacted]"

    listed = mcp_client.list_tools()
    names = {item["name"] for item in listed["items"]}
    assert {"write_note", "read_notes", "cloud_tool"} <= names

    api.app.dependency_overrides[api.get_conn] = lambda: conn
    client = TestClient(api.app)
    tools_resp = client.get("/api/personal-agent/mcp/tools")
    assert tools_resp.status_code == 200 and tools_resp.json()["total"] >= 4
    invoke_resp = client.post("/api/personal-agent/mcp/tools/write_note/invoke", json={"args": {"x": 1}})
    assert invoke_resp.status_code == 200
    assert invoke_resp.json()["status"] == "pending_approval"
    assert calls["write"] == 1

    # P2：字典 key 中意外携带 secret 同样必须脱敏
    key_res = mcp_client.invoke_tool(
        conn, "secret_tool", {}, approved=True,
        secrets={"API_KEY": raw_secret},
        handler_override=lambda args, secrets: {
            "map": {secrets["API_KEY"]: "value"},
            "nested": [{"prefix-" + secrets["API_KEY"]: secrets["API_KEY"]}],
        },
    )
    assert key_res["executed"] is True
    assert raw_secret not in str(key_res)
    assert "[redacted]" in key_res["result"]["map"]

    # P2：路由服务端复核 local_only（不信任客户端传入的 local_only=false）
    root = mcp_env["tmp_path"] / "涉密仓库"
    root.mkdir()
    (root / "内部.md").write_text("仅本地资料", encoding="utf-8")
    source_id = store.add_source(conn, root, label="涉密库")["source_id"]
    proj = projects.create_project(conn, "MCP 涉密项目", privacy_policy="local_only")
    projects.add_source_path(conn, proj["project_id"], root)
    mcp_client.register_tool({
        "name": "route_cloud_tool", "read_only": True, "allow_cloud": False,
        "handler": lambda args, secrets: {"ok": True},
    })
    by_source = client.post(
        "/api/personal-agent/mcp/tools/route_cloud_tool/invoke",
        json={"local_only": False, "source_id": source_id},
    )
    assert by_source.status_code == 200
    assert by_source.json()["status"] == "blocked"
    assert by_source.json()["reason"] == "local_only_cloud_tool_blocked"
    by_project = client.post(
        "/api/personal-agent/mcp/tools/route_cloud_tool/invoke",
        json={"local_only": False, "project_id": proj["project_id"]},
    )
    assert by_project.status_code == 200
    assert by_project.json()["status"] == "blocked"


@pytest.mark.pg
def test_privacy_settings_api_exposes_and_preserves_redaction_preset(mcp_env):
    conn = mcp_env["conn"]
    api.app.dependency_overrides[api.get_conn] = lambda: conn
    client = TestClient(api.app)

    default = client.get("/api/settings/privacy")
    assert default.status_code == 200
    assert default.json()["cloud_redaction_enabled"] is False
    assert default.json()["cloud_redaction_preset"] == "strict_pii"

    switched = client.put(
        "/api/settings/privacy",
        json={"cloud_redaction_enabled": True, "cloud_redaction_preset": "full_entity"},
    )
    assert switched.status_code == 200
    assert switched.json()["cloud_redaction_enabled"] is True
    assert switched.json()["cloud_redaction_preset"] == "full_entity"

    toggled = client.put(
        "/api/settings/privacy",
        json={"cloud_redaction_enabled": False},
    )
    assert toggled.status_code == 200
    assert toggled.json()["cloud_redaction_enabled"] is False
    assert toggled.json()["cloud_redaction_preset"] == "full_entity"
    got = client.get("/api/settings/privacy").json()
    assert got["cloud_redaction_enabled"] is False
    assert got["cloud_redaction_preset"] == "full_entity"

    invalid = client.put(
        "/api/settings/privacy",
        json={"cloud_redaction_enabled": True, "cloud_redaction_preset": "invalid"},
    )
    assert invalid.status_code == 400

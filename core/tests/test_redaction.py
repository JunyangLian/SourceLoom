"""脱敏引擎与接口测试。"""

from __future__ import annotations

from shiyuan import db, redaction

ID_CARD = "110105199001010010"
USCC = "91350211M000100Y46"
BANK = "4111111111111111"


def _open(tmp_path):
    conn = db.connect(tmp_path / "redaction.db")
    db.init_db(conn)
    return conn


def _terms(*items):
    return [
        {"term": term, "label": label, "case_sensitive": case, "enabled": True}
        for term, label, case in items
    ]


def test_checksums_accept_and_reject():
    assert redaction.valid_id_card(ID_CARD)
    assert not redaction.valid_id_card("110105199001010011")
    assert redaction.valid_id_card("110105900101001")
    # 省份码不合法（25）的 15 位数字不算身份证。
    assert not redaction.valid_id_card("259828350708233")

    assert redaction.luhn(BANK)
    assert not redaction.luhn("4111111111111112")

    assert redaction.valid_uscc(USCC)
    assert not redaction.valid_uscc("91350211M000100Y47")


def test_detects_builtin_entities():
    text = (
        f"联系人：张三，电话 13812345678，邮箱 zhang@lab.cn。"
        f"身份证 {ID_CARD}，银行卡 {BANK}，统一社会信用代码 {USCC}。"
    )
    result = redaction.apply(text)
    assert "张三" not in result["redacted_text"]
    assert "13812345678" not in result["redacted_text"]
    assert "zhang@lab.cn" not in result["redacted_text"]
    assert ID_CARD not in result["redacted_text"]
    assert BANK not in result["redacted_text"]
    assert USCC not in result["redacted_text"]
    types = {item["type"] for item in result["stats"]}
    assert {"姓名", "手机号", "邮箱", "身份证", "银行卡", "统一社会信用代码"} <= types
    assert result["total"] == len(result["mapping"])


def test_invalid_id_card_is_not_treated_as_identity():
    # 校验位错误时，18 位数字既不是身份证，也不该被当成银行卡（Luhn 不过）。
    result = redaction.apply("编号 110105199001010011 结束")
    assert result["total"] == 0


def test_name_modes():
    settings = dict(redaction.DEFAULT_SETTINGS)
    settings["detectors"] = dict(settings["detectors"])

    conservative = dict(settings, name_mode="conservative")
    result = redaction.apply("张三在报告中指出样本不足。", settings=conservative)
    assert result["total"] == 0
    result = redaction.apply("负责人：李四。", settings=conservative)
    assert result["redacted_text"].startswith("负责人：【姓名1】")

    standard = dict(settings, name_mode="standard")
    result = redaction.apply("张三在报告中指出样本不足。", settings=standard)
    assert "【姓名1】" in result["redacted_text"]

    manual = dict(settings, name_mode="manual")
    result = redaction.apply("张三在报告中指出样本不足。", settings=manual)
    assert result["total"] == 0


def test_standard_mode_does_not_redact_common_domain_words():
    settings = dict(redaction.DEFAULT_SETTINGS,
                    detectors=dict(redaction.DEFAULT_SETTINGS["detectors"]),
                    name_mode="standard")
    text = ("罗非鱼与蓝子鱼属于白名单工具调用，连接池和荣誉信息都要保留；"
            "许可、王朝、宁可、叶子都不是人名；109 项中 108 通过。")
    result = redaction.apply(text, settings=settings)
    assert result["total"] == 0
    assert result["redacted_text"] == text


def test_standard_mode_detects_standalone_name_line():
    settings = dict(redaction.DEFAULT_SETTINGS,
                    detectors=dict(redaction.DEFAULT_SETTINGS["detectors"]),
                    name_mode="standard")
    result = redaction.apply("连峻洋\n求职意向：后端开发\n", settings=settings)
    assert "连峻洋" not in result["redacted_text"]
    assert "【姓名1】" in result["redacted_text"]


def test_standard_mode_requires_person_context_for_oov_names():
    settings = dict(redaction.DEFAULT_SETTINGS,
                    detectors=dict(redaction.DEFAULT_SETTINGS["detectors"]),
                    name_mode="standard")
    spoken = redaction.apply("面试官您好，我叫连俊阳，来自汕头大学。", settings=settings)
    assert "连俊阳" not in spoken["redacted_text"]

    no_context = redaction.apply("通过隐藏输入向子进程提供密钥；全力向老师争取试点。",
                                 settings=settings)
    assert no_context["total"] == 0

    company = redaction.apply("| 宁德时代 | Ai大模型应用开发 |", settings=settings)
    assert company["total"] == 0

    brand_list = redaction.apply("联想\n荣耀\n端侧大模型\n小鹏汽车", settings=settings)
    assert brand_list["total"] == 0


def test_email_ignores_ssh_addresses_and_example_domains():
    text = ("git clone git@github.com:owner/repo.git；"
            "示例 alex@example.com；真实 zhang@lab.cn。")
    result = redaction.apply(text)
    assert "git@github.com" in result["redacted_text"]
    assert "alex@example.com" in result["redacted_text"]
    assert "zhang@lab.cn" not in result["redacted_text"]
    assert "【邮箱1】" in result["redacted_text"]


def test_same_value_reuses_placeholder():
    result = redaction.apply("张三说：请张三负责。", terms=[])
    entries = [item for item in result["mapping"] if item["value"] == "张三"]
    assert len(entries) == 1
    assert entries[0]["count"] == 2
    assert result["redacted_text"].count("【姓名1】") == 2


def test_bank_card_skips_doi_suffix():
    # 这个 DOI 后缀能通过 Luhn，但不是银行卡。
    text = "参考文献 https://doi.org/10.1080/02687039608248419 结束"
    result = redaction.apply(text)
    assert "银行卡" not in {item["type"] for item in result["stats"]}
    assert "02687039608248419" in result["redacted_text"]

    real = redaction.apply(f"卡号 {BANK}。")
    assert "【银行卡1】" in real["redacted_text"]


def test_decimal_fractions_are_not_phone_or_bank_card():
    text = '"p95": 154194.19999999995, "list_count": 1.4753419673439991'
    result = redaction.apply(text)
    assert result["total"] == 0


def test_bank_card_requires_known_bin_prefix():
    for value in ("1775114444370051582", "20250307131627121",
                  "600699981666109248", "729379744944060672"):
        result = redaction.apply(f"编号 {value}")
        assert "银行卡" not in {item["type"] for item in result["stats"]}


def test_decimal_id_fragment_is_not_identity():
    text = '"bleu_score": 7.259828350708233'
    result = redaction.apply(text)
    assert "身份证" not in {item["type"] for item in result["stats"]}


def test_uscc_requires_valid_registration_prefix():
    assert not redaction.valid_uscc("576460739249514012")
    assert redaction.valid_uscc(USCC)


def test_terms_longest_first_and_ascii_boundary():
    terms = _terms(("AI", "缩写", False), ("AI Lab", "公司", False),
                   ("华为技术有限公司", "公司", False))
    text = "AI Lab 与 AI 都是缩写；MAIL 不算；华为技术有限公司在深圳。"
    result = redaction.apply(text, terms=terms)
    assert "AI Lab" not in result["redacted_text"]
    assert "MAIL" in result["redacted_text"]
    assert "华为技术有限公司" not in result["redacted_text"]
    labels = [item["type"] for item in result["mapping"]]
    assert labels.count("公司") == 2
    assert "缩写" in labels


def test_restore_roundtrip_and_number_boundary():
    mapping = [
        {"placeholder": "【姓名1】", "value": "张三", "type": "姓名", "number": 1, "count": 1},
        {"placeholder": "【姓名10】", "value": "李四", "type": "姓名", "number": 10, "count": 1},
    ]
    result = redaction.restore_text("【姓名10】与【姓名1】", mapping, "bracket")
    assert result["restored_text"] == "李四与张三"
    assert result["replaced"] == 2

    plain = redaction.restore_text("姓名10 与 姓名1", mapping, "plain")
    assert plain["restored_text"] == "李四 与 张三"


def test_restore_tolerates_spaces_and_missing_brackets():
    mapping = [
        {"placeholder": "【姓名1】", "value": "张三", "type": "姓名", "number": 1, "count": 1},
    ]
    spaced = redaction.restore_text("【 姓名 1 】发言", mapping, "bracket")
    assert spaced["restored_text"] == "张三发言"
    stripped = redaction.restore_text("姓名1 发言", mapping, "bracket")
    assert stripped["restored_text"] == "张三 发言"


def test_conflict_numbering_and_unknown_placeholders():
    text = "原文已经出现【姓名1】；姓名：张三。"
    result = redaction.apply(text)
    assert "【姓名2】" in result["redacted_text"]
    assert any("后移" in item for item in result["warnings"])

    mapping = [{"placeholder": "【姓名2】", "value": "张三", "type": "姓名",
                "number": 2, "count": 1}]
    restored = redaction.restore_text("【姓名2】与【姓名9】", mapping, "bracket")
    assert restored["restored_text"] == "张三与【姓名9】"
    assert restored["unknown_placeholders"] == ["【姓名9】"]


def test_redaction_keeps_markdown_structure():
    text = "# 标题\n\n- 项目：**重点**\n\n```python\nprint('hello')\n```\n"
    result = redaction.apply(text)
    assert result["redacted_text"] == text


def test_api_flow(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from shiyuan.api import app

    monkeypatch.setenv("SHIYUAN_HOME", str(tmp_path / "apphome"))
    monkeypatch.setenv("SHIYUAN_WATCH", "0")
    monkeypatch.setenv("SHIYUAN_ORIGIN_POLL_SECONDS", "0")

    with TestClient(app) as client:
        settings = client.get("/api/settings/redaction").json()
        assert settings["placeholder_style"] == "bracket"
        updated = client.put("/api/settings/redaction",
                             json={"name_mode": "manual",
                                   "detectors": {"name": True}}).json()
        assert updated["name_mode"] == "manual"

        added = client.post("/api/redaction/terms", json={"items": [
            {"term": "华为技术有限公司", "label": "公司"},
        ]})
        assert added.status_code == 201
        assert added.json()["count"] == 1
        term_id = added.json()["added"][0]["term_id"]

        bad = client.post("/api/redaction/terms",
                          json={"items": [{"term": "x", "label": "公司/厂"}]})
        assert bad.status_code == 400

        text = f"作者：张三，手机 13812345678，身份证 {ID_CARD}，单位：华为技术有限公司。"
        redacted = client.post("/api/redaction/redact", json={"text": text})
        assert redacted.status_code == 200
        payload = redacted.json()
        assert payload["session_id"].startswith("rsn_")
        assert "【公司1】" in payload["redacted_text"]
        assert "【手机号1】" in payload["redacted_text"]
        assert "姓名1" not in payload["prompt"].replace("【姓名1】", "")  # 提示词不含真实姓名
        assert "张三" not in payload["prompt"]

        restored = client.post("/api/redaction/restore",
                               json={"session_id": payload["session_id"],
                                     "text": payload["redacted_text"]})
        assert restored.status_code == 200
        assert restored.json()["restored_text"] == text

        sessions = client.get("/api/redaction/sessions").json()["items"]
        assert len(sessions) == 1 and sessions[0]["item_count"] == len(payload["mapping"])

        assert client.delete(
            f"/api/redaction/sessions/{payload['session_id']}").status_code == 200
        assert client.get("/api/redaction/sessions").json()["items"] == []

        assert client.delete(f"/api/redaction/terms/{term_id}").status_code == 200
        assert client.get("/api/redaction/terms").json()["items"] == []

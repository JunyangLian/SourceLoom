import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from shiyuan import (api, db, indexer, knowledge, model_settings, scanner, smart_intent,
                     smart_model, smart_search, store)

QUESTION = "帮我找到2023年以后发表的，同时研究碳排放和数字经济，并且使用双重差分法的论文。"


@pytest.fixture()
def corpus(tmp_path):
    conn = db.connect()
    db.init_db(conn)
    sources = []
    for directory, files in [
        ("研究", {
            "完整.md": "发表时间：2024年\n摘要：本文研究碳排放。" + "附录说明。" * 600 +
                     "\n第二章 数字经济。\n" + "检索记录。" * 600 +
                     "\n本文采用双重差分法，使用中国地级市数据。",
            "英文.md": "Published online: 2025\nAbstract: This study covers carbon emissions "
                     "and the digital economy. We use difference-in-differences to estimate trends.",
            "只提到.md": "发表时间：2025年。摘要：碳排放和数字经济。\n参考文献：DID 模型。",
            "未使用.md": "发表时间：2025年。摘要：碳排放和数字经济。本文未采用双重差分法。",
            "年份不明.md": "摘要：本文使用DID研究碳排放和数字经济，样本年份为2025年。",
            "旧论文.md": "发表时间：2022年。摘要：碳排放与数字经济，采用DID。",
            "甲.txt": "预算核对记录，启用星河平台。",
            "乙.txt": "合同清单，启用北斗平台。",
        }),
        ("其他", {"别库.md": "发表时间：2025年。摘要：碳排放和数字经济，使用DID。"}),
    ]:
        root = tmp_path / directory
        root.mkdir()
        for name, text in files.items():
            (root / name).write_text(text, encoding="utf-8")
        sid = store.add_source(conn, root)["source_id"]
        sources.append(sid)
        scanner.scan_source(conn, sid)
        indexer.index_pending(conn, sid)
    try:
        yield conn, sources
    finally:
        conn.close()


@pytest.mark.unit
def test_parse_intent():
    clauses = smart_intent.parse(QUESTION)
    assert {c["label"] for c in clauses} == {"论文 / 文献", "发表时间 · 2024 年及以后",
                                           "碳排放", "数字经济", "使用 · 双重差分法"}
    changed = smart_intent.parse("在刚才的结果中，只保留近三年的PDF", clauses)
    assert len([c for c in changed if c["kind"] == "year"]) == 1
    assert next(c for c in changed if c["kind"] == "year")["start"] == date.today().year - 2
    assert smart_intent.parse("我之前看过一篇关于企业创新的文章")[0]["terms"] == ["企业创新"]
    assert smart_intent.parse("“研发与创新”和采购合同")[0]["terms"] == ["研发与创新"]
    assert smart_intent.parse("预算或合同，排除草稿")[0]["terms"] == ["预算", "合同"]
    with pytest.raises(ValueError):
        smart_intent.parse("排除草稿")


def test_same_file_and_followup(corpus):
    conn, ids = corpus
    first = smart_search.run(conn, smart_search.Turn(text=QUESTION, source_id=ids[0]))
    by_name = {f["name"]: f for f in first["items"]}
    assert {n for n, f in by_name.items() if f["level"] == "full"} == {"完整.md", "英文.md"}
    assert len({e["chunk_id"] for e in by_name["完整.md"]["evidence"]}) >= 3
    assert by_name["只提到.md"]["level"] == by_name["未使用.md"]["level"] == "partial"
    assert by_name["年份不明.md"]["level"] == "partial"
    assert "旧论文.md" not in by_name and "别库.md" not in by_name
    sid = first["session_id"]
    second = smart_search.run(conn, smart_search.Turn(session_id=sid, revision=1, source_id=ids[0],
                                                      text="只保留使用中国地级市数据的"))
    assert [i["name"] for i in second["items"] if i["level"] == "full"] == ["完整.md"]
    assert len(second["turns"]) == 2
    with pytest.raises(smart_search.Conflict):
        smart_search.run(conn, smart_search.Turn(text="预算", session_id=sid, revision=2, source_id=ids[1]))
    with pytest.raises(smart_search.Conflict):
        smart_search.delete(conn, sid, 1)
    third = smart_search.run(conn, smart_search.Turn(remove=5, session_id=sid, revision=2, source_id=ids[0]))
    assert len(third["turns"][-1]["conditions"]) == 5
    assert len(first["turns"][0]["conditions"]) == 5
    conn.execute("UPDATE asset_locations SET selected=0 WHERE source_id=?", (ids[0],))
    assert smart_search.resume(conn, sid)["items"] == []
    assert "snippet" not in str(smart_search.sessions(conn))
    smart_search.delete(conn, sid, 3)
    assert smart_search.sessions(conn)["items"] == []


def test_cross_file_or_and_negation(corpus):
    conn, ids = corpus
    def find(text):
        return smart_search.retrieve(conn, smart_intent.parse(text), ids[0])["items"]
    assert not any(i["level"] == "full" for i in find("预算和合同"))
    assert {i["name"] for i in find("预算或合同，排除北斗")} == {"甲.txt"}
    rows = find("数字经济，排除使用DID的论文")
    assert "完整.md" not in [i["name"] for i in rows]
    assert [i["name"] for i in rows if i["level"] == "full"] == ["未使用.md"]
    assert all(i["ext"] == "txt" for i in find("预算或者合同的txt文件"))


def test_persistent_http_queries(corpus):
    conn, ids = corpus
    client = TestClient(api.app)
    path = "/api/smart-search"
    result = client.post(path, json={"text": "查找预算", "source_id": ids[0]})
    assert result.status_code == 200, result.text
    item = result.json()
    sid = item["session_id"]
    assert client.get(path).json()["items"][0]["title"] == "查找预算"
    assert client.get(path + "/" + sid).json()["items"][0]["name"] == "甲.txt"
    assert client.post(path, json={"text": " "}).status_code == 422
    assert client.post(path, json={"text": "合同", "source_id": "missing"}).status_code == 400
    assert client.delete(path + "/" + sid + "?revision=1").status_code == 200
    assert client.get(path + "/" + sid).status_code == 404


@pytest.mark.unit
def test_compound_templates_and_followup_filters():
    def labels(q):
        return [c["label"] for c in smart_intent.parse(q)]
    assert labels("找既包含采购又包含预算的文件") == ["采购", "预算"]
    assert labels("那些提到甲方和交付时间的合同") == ["甲方", "交付时间", "合同"]
    assert labels("找关于碳排放的论文，不要PDF") == ["排除格式 · PDF", "论文 / 文献", "碳排放"]
    assert labels("我想找关于论文片段重排训练的资料") == ["论文片段重排训练"]
    assert labels("找 2023 到 2025 年发表的数字经济论文") == ["发表时间 · 2023–2025", "论文 / 文献", "数字经济"]
    assert labels("找2023年后使用DID方法的英文论文") == ["发表时间 · 2024 年及以后", "英文", "论文 / 文献", "使用 · DID"]


def test_ranked_pool_rechecks_scope_and_all_clauses(corpus, monkeypatch):
    conn, ids = corpus
    monkeypatch.setattr(smart_search, "MAX_DOCS", 4)
    result = smart_search.retrieve(conn, smart_intent.parse("预算和合同"), ids[0])
    assert result["limited"] and result["checked"] >= 2
    assert not any(item["level"] == "full" for item in result["items"])
    assert {"甲.txt", "乙.txt"} <= {item["name"] for item in result["items"]}


@pytest.fixture()
def provider(monkeypatch):
    calls = []
    settings = dict(model_settings.DEFAULT_SETTINGS, provider="openai", model="demo",
                    base_url="https://model.invalid/v1", api_key="fake-key", allow_cloud=True)
    monkeypatch.setattr(model_settings, "load_settings", lambda conn: settings)

    def reply(url, payload, headers, timeout):
        calls.append((url, payload, headers, timeout))
        phrases = json.loads(payload["messages"][1]["content"])
        parts = []
        for phrase in phrases:
            if "如何影响" in phrase["text"]:
                parts.extend([{**phrase, "text": term} for term in ["数字经济", "碳排放"]])
            elif phrase["text"] == "开支":
                parts.append({**phrase, "hints": ["预算"]})
            else:
                parts.append(phrase)
        return {"choices": [{"message": {"content": json.dumps({"conditions": parts})}}]}
    monkeypatch.setattr(knowledge, "_post_json", reply)
    return calls


def test_model_refines_without_losing_local_filters_or_replaying(corpus, provider):
    conn, ids = corpus
    client = TestClient(api.app)
    path = "/api/smart-search"
    assert client.post(path, json={"text": "预算", "source_id": "missing"}).status_code == 400
    assert not provider
    text = "找2023年以后发表的，聊聊数字经济如何影响碳排放的论文，排除草稿"
    result = client.post(path, json={"text": text, "source_id": ids[0]}).json()
    first = result["turns"][0]
    assert first["interpretation"] == "模型解析"
    assert {c["label"] for c in first["conditions"]} == {
        "发表时间 · 2024 年及以后", "论文 / 文献", "排除 · 草稿", "数字经济", "碳排放"}
    assert "完整.md" in {f["name"] for f in result["items"] if f["level"] == "full"}
    assert "旧论文.md" not in {f["name"] for f in result["items"]}
    assert len(provider) == 1
    url, payload, headers, timeout = provider[0]
    assert url == "https://model.invalid/v1/chat/completions"
    assert payload["response_format"] == {"type": "json_object"} and payload["model"] == "demo"
    assert headers["Authorization"] == "Bearer fake-key" and timeout == 8
    sid = result["session_id"]
    current = dict(session_id=sid, source_id=ids[0], revision=1)
    with smart_model.eval_options(policy="current"):
        response = client.post(path, json={**current, "text": "只保留使用双重差分法的"}).json()
        assert len(provider) == 2
        assert json.loads(provider[1][1]["messages"][1]["content"]) == [
            {"i": 5, "kind": "method", "text": "双重差分法"}]
        assert response["turns"][-1]["conditions"][:-1] == first["conditions"]
        assert client.get(path + "/" + sid).json()["turns"] == response["turns"]
        assert client.post(path, json={**current, "revision": 2, "remove": 5}).status_code == 200
        assert len(provider) == 2


def test_preference_orders_but_never_filters_or_supplies_topic(corpus, provider):
    conn, ids = corpus
    for text in ["平台，最好有预算", "平台，优先包含预算"]:
        result = smart_search.run(conn, smart_search.Turn(text=text, source_id=ids[0]))
        assert [(i["name"], i["level"], i["missing"]) for i in result["items"]] == [
            ("甲.txt", "full", []), ("乙.txt", "full", [])]
        assert result["turns"][0]["conditions"][1]["label"] == "优先 · 预算"
    with pytest.raises(ValueError):
        smart_search.run(conn, smart_search.Turn(session_id=result["session_id"], revision=1,
                                                source_id=ids[0], remove=0))
    rows = smart_search.run(conn, smart_search.Turn(text="合同，最好包含预算", source_id=ids[0]))
    assert [i["name"] for i in rows["items"]] == ["乙.txt"]


def test_model_hints_are_never_proof(corpus, provider, monkeypatch):
    conn, ids = corpus
    with smart_model.eval_options(policy="current"):
        for limit in (160, 3):
            monkeypatch.setattr(smart_search, "MAX_DOCS", limit)
            rows = smart_search.run(conn, smart_search.Turn(text="开支", source_id=ids[0]))
            item, = rows["items"]
            assert item["name"] == "甲.txt" and item["level"] == "related"
            assert item["missing"] == [0] and item["evidence"][0]["hint"]
            assert item["evidence"][0]["match"] == "预算"


def test_model_fallback_is_atomic(corpus, provider, monkeypatch):
    conn, ids = corpus
    text = "预算和合同，排除草稿"
    part = {"kind": "term", "text": "预算", "i": 0}
    for raw in ["not json", '{"conditions":[]}', json.dumps({"conditions": [part]}),
                json.dumps({"conditions": [part, {**part, "text": "虚构", "i": 1}]}),
                json.dumps({"conditions": [part], "source_id": ids[1]}), TimeoutError("fake-key")]:
        def request(*args, **kwargs):
            if isinstance(raw, Exception):
                raise raw
            return raw
        monkeypatch.setattr(knowledge, "_request", request)
        with smart_model.eval_options(policy="current"):
            result = smart_search.run(conn, smart_search.Turn(text=text, source_id=ids[0]))
        assert result["turns"][0]["conditions"] == smart_intent.parse(text)
        assert "已用本地解析" in result["turns"][0]["interpretation"]
        assert "fake-key" not in str(result)
        assert not any(i["level"] == "full" for i in result["items"])


def test_local_only_actions_and_budget(corpus, provider, monkeypatch):
    conn, ids = corpus
    for text in ["“预算”", "预算或合同", "PDF"]:
        result = smart_search.run(conn, smart_search.Turn(text=text, source_id=ids[0]))
        assert result["turns"][0]["interpretation"] == "本地解析"
    assert not provider
    monkeypatch.setenv("SHIYUAN_DAILY_LLM_CALLS", "1")
    with smart_model.eval_options(policy="current"):
        for _ in range(2):
            result = smart_search.run(conn, smart_search.Turn(text="预算", source_id=ids[0]))
    assert len(provider) == 1 and "上限" in result["turns"][0]["interpretation"]


def test_optional_format_and_method_require_positive_evidence(corpus):
    conn, ids = corpus
    clauses = smart_intent.parse("碳排放，最好是PDF，优先使用DID")
    assert [c["label"] for c in clauses] == ["优先格式 · PDF", "碳排放", "优先使用 · DID"]
    items = smart_search.retrieve(conn, clauses, ids[0])["items"]
    by_name = {i["name"]: i for i in items}
    assert by_name["完整.md"]["preferred"] == 1
    for name in ("只提到.md", "未使用.md"):
        assert by_name[name]["preferred"] == 0 and by_name[name]["level"] == "full"
    assert items[0]["preferred"] == 1 and items[-1]["preferred"] == 0


def test_scope_propagation_bugs_parse_and_retrieval(tmp_path):
    """复现并验收交接文档第 2 节的三条条件作用范围 Bug 及必测反例（结构+索引双验证）。"""
    conn = db.connect()
    db.init_db(conn)
    try:
        root = tmp_path / "scope_corpus"
        root.mkdir()
        files = {
            "正式采购合同.md": "采购合同正文。\n本合同包含验收标准，甲方与乙方签字生效。",
            "采购合同草稿.md": "采购合同草稿文本，尚未定稿。",
            "采购合同模板.md": "采购合同标准模板，仅供参考。",
            "经济研究_两偏好.md": "数字经济促进产业升级，采用中国地级市数据，并完成稳健性检验。",
            "经济研究_单偏好.md": "数字经济推动增长，仅使用中国地级市数据。",
            "经济研究_零偏好.md": "数字经济发展的宏观特征分析。",
            "项目预算.pdf": "中文项目预算明细表，包含年度开支安排。",
            "budget_en.pdf": "Project budget summary and financial plan for 2025. This document provides English budget details.",
            "budget_en.md": "Project budget summary in Markdown. This English budget guide covers quarterly allocations.",
            "项目预算书.md": "中文项目预算正文，暂无外文。",
            "研发与创新立项.md": "关于研发与创新专项资金和项目立项的说明。",
            "研发独立.md": "基础研发计划与创新体系分开讨论。",
            "学术论文_未采用.md": "发表时间：2025年。本文讨论数字经济。参考文献：DID 模型。本文未采用DID。",
            "学术论文_采用DID.md": "发表时间：2025年。本文研究数字经济，本文采用DID进行回归分析。",
            "公告_不含验收.md": "本公告说明报价情况，尚不是正式采购合同，不含验收标准明细。",
        }
        import fitz
        for name, content in files.items():
            target = root / name
            if name.endswith(".pdf"):
                doc = fitz.open()
                page = doc.new_page()
                if any(ord(ch) > 127 for ch in content):
                    page.insert_text((72, 72), content, fontname="china-s", fontsize=11)
                else:
                    page.insert_text((72, 72), content, fontsize=11)
                doc.save(str(target))
                doc.close()
            else:
                target.write_text(content, encoding="utf-8")
        sid = store.add_source(conn, root)["source_id"]
        scanner.scan_source(conn, sid)
        indexer.index_pending(conn, sid)

        # 1. 找采购合同，不要草稿和模板
        c1 = smart_intent.parse("找采购合同，不要草稿和模板")
        assert [(c["kind"], c["terms"]) for c in c1] == [
            ("term", ["采购合同"]),
            ("exclude", ["草稿"]),
            ("exclude", ["模板"]),
        ]
        r1 = smart_search.retrieve(conn, c1, sid)["items"]
        assert [i["name"] for i in r1 if i["level"] == "full"] == ["正式采购合同.md"]
        assert not any(n in {i["name"] for i in r1} for n in ("采购合同草稿.md", "采购合同模板.md"))

        # 2. 找数字经济，最好包含地级市数据和稳健性检验
        c2 = smart_intent.parse("找数字经济，最好包含地级市数据和稳健性检验")
        assert [(c["kind"], c["terms"]) for c in c2] == [
            ("term", ["数字经济"]),
            ("prefer", ["地级市数据"]),
            ("prefer", ["稳健性检验"]),
        ]
        r2_eco = [i for i in smart_search.retrieve(conn, c2, sid)["items"] if i["name"].startswith("经济研究_")]
        assert [(i["name"], i["level"], i["preferred"]) for i in r2_eco] == [
            ("经济研究_两偏好.md", "full", 2),
            ("经济研究_单偏好.md", "full", 1),
            ("经济研究_零偏好.md", "full", 0),
        ]

        # 3. 找项目预算，最好是英文PDF vs 只要英文PDF
        c3 = smart_intent.parse("找项目预算，最好是英文PDF")
        assert [(c["kind"], c.get("mode"), c["terms"]) for c in c3] == [
            ("prefer", "language", ["英文"]),
            ("prefer", "format", ["pdf"]),
            ("term", None, ["项目预算"]),
        ]
        r3 = smart_search.retrieve(conn, c3, sid)["items"]
        full3 = [i["name"] for i in r3 if i["level"] == "full"]
        assert {"项目预算.pdf", "项目预算书.md"} <= set(full3)
        # 英文预算 PDF 排第一，英文非 PDF / 中文 PDF 在 full 中但次之
        r3_pref = smart_search.retrieve(
            conn,
            smart_intent.parse("budget，最好是英文PDF"),
            sid,
        )["items"]
        assert r3_pref[0]["name"] == "budget_en.pdf" and r3_pref[0]["preferred"] == 2
        assert "budget_en.md" in {i["name"] for i in r3_pref if i["level"] == "full"}

        c3_hard = smart_intent.parse("budget，只要英文PDF")
        assert [(c["kind"], c["terms"]) for c in c3_hard] == [
            ("language", ["英文"]),
            ("format", ["pdf"]),
            ("term", ["budget"]),
        ]
        r3_hard = smart_search.retrieve(conn, c3_hard, sid)["items"]
        assert [i["name"] for i in r3_hard if i["level"] == "full"] == ["budget_en.pdf"]

        c3_only = smart_intent.parse("只保留英文 PDF")
        assert [(c["kind"], c["terms"]) for c in c3_only] == [
            ("language", ["英文"]),
            ("format", ["pdf"]),
        ]
        r3_only = smart_search.retrieve(conn, c3_only, sid)["items"]
        assert {i["name"] for i in r3_only if i["level"] == "full"} == {"budget_en.pdf"}

        # 4. 否定不外溢 / 偏好不外溢 / 引号保护 / 备选 / 优先方法 / 追加排除
        c4 = smart_intent.parse("找采购合同，不要草稿，必须包含验收标准")
        assert [(c["kind"], c["terms"]) for c in c4] == [
            ("term", ["采购合同"]),
            ("exclude", ["草稿"]),
            ("term", ["验收标准"]),
        ]
        r4 = smart_search.retrieve(conn, c4, sid)["items"]
        assert [i["name"] for i in r4 if i["level"] == "full"] == ["正式采购合同.md"]

        c5 = smart_intent.parse("最好包含预算，但必须有签字")
        assert [(c["kind"], c["terms"]) for c in c5] == [
            ("prefer", ["预算"]),
            ("term", ["签字"]),
        ]
        r5 = smart_search.retrieve(conn, c5, sid)["items"]
        assert [i["name"] for i in r5 if i["level"] == "full"] == ["正式采购合同.md"]

        c6 = smart_intent.parse('找“研发与创新”')
        assert [(c["kind"], c["terms"]) for c in c6] == [("term", ["研发与创新"])]
        r6 = smart_search.retrieve(conn, c6, sid)["items"]
        assert [i["name"] for i in r6 if i["level"] == "full"] == ["研发与创新立项.md"]
        assert "研发独立.md" not in {i["name"] for i in r6 if i["level"] == "full"}

        c7 = smart_intent.parse("预算或合同")
        assert [(c["kind"], c["terms"]) for c in c7] == [("term", ["预算", "合同"])]
        r7 = smart_search.retrieve(conn, c7, sid)["items"]
        assert {"正式采购合同.md", "项目预算.pdf", "项目预算书.md"} <= {
            i["name"] for i in r7 if i["level"] == "full"
        }

        c8 = smart_intent.parse("数字经济，优先使用 DID")
        assert [(c["kind"], c.get("mode"), c["terms"]) for c in c8] == [
            ("term", None, ["数字经济"]),
            ("prefer", "method", ["DID"]),
        ]
        r8 = smart_search.retrieve(conn, c8, sid)["items"]
        assert r8[0]["name"] == "学术论文_采用DID.md" and r8[0]["preferred"] == 1
        by8 = {i["name"]: i for i in r8}
        assert by8["学术论文_未采用.md"]["level"] == "full" and by8["学术论文_未采用.md"]["preferred"] == 0

        # 高风险反例：两份文件各自满足一半条件不得拼为完全匹配；否定语境（「不含验收标准」）不得误判；未选中文件不得进入结果
        assert not any(i["level"] == "full" for i in smart_search.retrieve(
            conn, smart_intent.parse("采购合同和稳健性检验"), sid
        )["items"])
        assert not any(
            i["level"] == "full" and i["name"] == "公告_不含验收.md"
            for i in smart_search.retrieve(conn, smart_intent.parse("找采购合同，必须包含验收标准"), sid)["items"]
        )
        conn.execute("UPDATE asset_locations SET selected=0 WHERE source_id=? AND path LIKE '%正式采购合同%'", (sid,))
        r_unselected = smart_search.retrieve(conn, smart_intent.parse("采购合同"), sid)["items"]
        assert "正式采购合同.md" not in {i["name"] for i in r_unselected}

        # 追加排除条件：上轮找采购合同，下轮不要草稿和模板
        conn.execute("UPDATE asset_locations SET selected=1 WHERE source_id=?", (sid,))
        s1 = smart_search.run(conn, smart_search.Turn(text="找采购合同", source_id=sid))
        s2 = smart_search.run(conn, smart_search.Turn(
            session_id=s1["session_id"], revision=1, source_id=sid, text="不要草稿和模板",
        ))
        assert [(c["kind"], c["terms"]) for c in s2["turns"][-1]["conditions"]] == [
            ("term", ["采购合同"]),
            ("exclude", ["草稿"]),
            ("exclude", ["模板"]),
        ]
        assert [i["name"] for i in s2["items"] if i["level"] == "full"] == ["正式采购合同.md"]
    finally:
        conn.close()


def test_c30_method_scope_and_positive_retrieval(tmp_path):
    assert [(c["kind"], c["terms"]) for c in smart_intent.parse("找采用随机森林并且包含区块链审计的财务报告")] == [
        ("method", ["随机森林"]),
        ("term", ["区块链审计"]),
        ("term", ["财务报告"]),
    ]
    assert [(c["kind"], c["terms"]) for c in smart_intent.parse("找采用随机森林和XGBoost的报告")] == [
        ("method", ["随机森林"]),
        ("method", ["XGBoost"]),
        ("term", ["报告"]),
    ]
    assert [(c["kind"], c["terms"]) for c in smart_intent.parse("找使用随机森林并且采用交叉验证的报告")] == [
        ("method", ["随机森林"]),
        ("method", ["交叉验证"]),
        ("term", ["报告"]),
    ]
    assert [(c["kind"], c["terms"]) for c in smart_intent.parse("找使用随机森林且包含区块链审计和内控评估的报告")] == [
        ("method", ["随机森林"]),
        ("term", ["区块链审计"]),
        ("term", ["内控评估"]),
        ("term", ["报告"]),
    ]

    docs_dir = tmp_path / "c30_docs"
    docs_dir.mkdir()
    (docs_dir / "正例_随机森林与审计.md").write_text(
        "# 2025年度财务报告\n本财务报告涵盖区块链审计存证。\n实证环节本文采用随机森林评估风险。\n",
        encoding="utf-8",
    )
    (docs_dir / "反例_未用随机森林.md").write_text(
        "# 2025年度财务报告\n本财务报告涵盖区块链审计。\n说明：本文未使用随机森林，采用线性打分。\n",
        encoding="utf-8",
    )
    (docs_dir / "反例_半条件缺审计.md").write_text(
        "# 2025年度财务报告\n本文采用随机森林预测违约率。\n",
        encoding="utf-8",
    )

    conn = db.connect()
    db.init_db(conn)
    try:
        sid = store.add_source(conn, docs_dir)["source_id"]
        scanner.scan_source(conn, sid)
        indexer.index_pending(conn, sid)
        clauses = smart_intent.parse("找采用随机森林并且包含区块链审计的财务报告")
        items = smart_search.retrieve(conn, clauses, sid)["items"]
        assert [i["name"] for i in items if i["level"] == "full"] == ["正例_随机森林与审计.md"]
    finally:
        conn.close()


def test_c20_attributive_method_validation_and_trace(corpus, provider, monkeypatch):
    conn, ids = corpus
    # 1. 构造「固定效应」实证正例、明确未采用、仅参考文献提及、方法局限讨论与「政策效应」主题词文件
    fe_dir = conn.execute("SELECT root_uri FROM sources WHERE source_id=?", (ids[1],)).fetchone()["root_uri"]
    from pathlib import Path
    root = Path(fe_dir)
    (root / "fe_正例.md").write_text(
        "# 数字化转型与企业生产率（中文）\n本文采用固定效应模型控制个体与时间异质性，检验数字化转型对企业生产率的影响。\n",
        encoding="utf-8",
    )
    (root / "fe_未使用.md").write_text(
        "# 数字化转型分析\n本文分析数字化转型对企业生产率的影响，但因面板跨度不足，未使用固定效应。\n",
        encoding="utf-8",
    )
    (root / "fe_仅参考文献.md").write_text(
        "# 数字化转型分析\n本文分析数字化转型与企业生产率。\n参考文献：[1] 李四. 固定效应模型在企业效率研究中的应用。\n",
        encoding="utf-8",
    )
    (root / "fe_局限讨论.md").write_text(
        "# 方法综述\n本文重点讨论固定效应的局限与短面板偏误，未进行实证检验。\n",
        encoding="utf-8",
    )
    (root / "policy_政策效应.md").write_text(
        "# 补贴与创新\n本文评估新能源补贴的政策效应，采用截面对比分析。\n",
        encoding="utf-8",
    )
    scanner.scan_source(conn, ids[1])
    indexer.index_pending(conn, ids[1])

    # 2. 正例允许定语型已知方法（「固定效应中文研究」/「固定效应研究」）标为 method，并能在真实索引中区分正反例
    q_c20 = "帮我找评估数字化转型对企业生产率影响的固定效应中文研究"
    def fake_c20(*args, **kwargs):
        return json.dumps({
            "conditions": [
                {"i": 1, "kind": "term", "text": "数字化转型"},
                {"i": 1, "kind": "term", "text": "企业生产率"},
                {"i": 1, "kind": "method", "text": "固定效应"},
            ]
        }, ensure_ascii=False)
    monkeypatch.setattr(knowledge, "_request", fake_c20)
    r_c20 = smart_search.run(conn, smart_search.Turn(text=q_c20, source_id=ids[1]))
    assert r_c20["turns"][0]["interpretation"] == "模型解析"
    assert [i["name"] for i in r_c20["items"] if i["level"] == "full"] == ["fe_正例.md"]

    # 仅「固定效应研究」也应允许
    local_short = smart_intent.parse("固定效应研究")
    merged_short = smart_model._merge(
        json.dumps({"conditions": [{"i": 0, "kind": "method", "text": "固定效应"}]}, ensure_ascii=False),
        local_short, {0: local_short[0]["terms"][0]}, {"mapping": [], "style": "bracket"},
        full_text="固定效应研究",
    )
    assert merged_short[0]["kind"] == "method" and merged_short[0]["terms"] == ["固定效应"]

    # 3. 负例：「讨论固定效应的局限」「政策效应」「未使用固定效应」均拒绝未经依据升格为 method
    assert smart_intent.parse("数字化转型，未使用固定效应")[1]["kind"] == "avoid_method"
    for neg_q, neg_span, full_q in [
        ("讨论固定效应的局限", "固定效应", "讨论固定效应的局限"),
        ("新能源补贴政策效应研究", "政策效应", "新能源补贴政策效应研究"),
        ("评估没有采用固定效应的研究", "固定效应", "评估没有采用固定效应的研究"),
    ]:
        loc = smart_intent.parse(neg_q)
        idx = next((i for i, c in enumerate(loc) if c["kind"] == "term"), None)
        assert idx is not None and neg_span in loc[idx]["terms"][0]
        with pytest.raises(smart_model.MergeError) as ei:
            smart_model._merge(
                json.dumps({"conditions": [{"i": idx, "kind": "method", "text": neg_span}]}, ensure_ascii=False),
                loc, {idx: loc[idx]["terms"][0]}, {"mapping": [], "style": "bracket"},
                full_text=full_q,
            )
        assert ei.value.code == "insufficient_method_basis"

    # 4. 结构化校验失败原因码 + 追踪记录
    base_loc = smart_intent.parse("预算和合同")
    for raw_bad, expected_code in [
        ("not json", "invalid_json"),
        (json.dumps({"conditions": [{"i": 0, "kind": "term", "text": "预算"}]}), "missing_index"),
        (json.dumps({"conditions": [
            {"i": 0, "kind": "term", "text": "不存在词"},
            {"i": 1, "kind": "term", "text": "合同"},
        ]}), "non_substring"),
    ]:
        with pytest.raises(smart_model.MergeError) as ei:
            smart_model._merge(raw_bad, base_loc, {0: "预算", 1: "合同"}, {"mapping": [], "style": "bracket"}, full_text="预算和合同")
        assert ei.value.code == expected_code

    # 5. 按需路由策略与 thinking=disabled（4xx 自动去掉重试）
    for simple_q in ["采购合同，不要草稿和模板", "找项目预算，最好是英文PDF", "“研发与创新”和预算核对的文件", "只保留2023年以后的"]:
        loc_s = smart_intent.parse(simple_q)
        sel_s = {i: c["terms"][0] for i, c in enumerate(loc_s) if c["kind"] in ("term", "method", "prefer") and len(c["terms"]) == 1 and not c.get("mode")}
        need_s, reason_s = smart_model.should_call_model(loc_s, sel_s, simple_q, policy="on_demand")
        assert not need_s, f"预期简单查询走本地: {simple_q}, got {reason_s}"
    for complex_q in [
        "找2023年以后发表的，聊聊数字经济如何影响碳排放的论文，排除综述",
        "之前看过一篇用双重差分法分析green finance对pollution reduction影响的英文论文",
        "找那份对比华东和华南供应商报价并含验收标准的正式采购合同",
    ]:
        loc_c = smart_intent.parse(complex_q)
        sel_c = {i: c["terms"][0] for i, c in enumerate(loc_c) if c["kind"] in ("term", "method", "prefer") and len(c["terms"]) == 1 and not c.get("mode")}
        need_c, _ = smart_model.should_call_model(loc_c, sel_c, complex_q, policy="on_demand")
        assert need_c, f"预期复杂查询走模型: {complex_q}"

    # thinking=disabled 先传 thinking 参数，若 4xx 自动去掉重试
    seen_payloads = []
    def mock_req(settings, messages, timeout, **kwargs):
        seen_payloads.append(kwargs.get("extra_payload"))
        if kwargs.get("extra_payload"):
            raise knowledge.KnowledgeError("生成接口返回 400：unsupported thinking")
        idx = json.loads(messages[1]["content"])[0]["i"]
        return json.dumps({"conditions": [{"i": idx, "kind": "term", "text": "数字经济"}, {"i": idx, "kind": "term", "text": "碳排放"}]}, ensure_ascii=False)
    monkeypatch.setattr(knowledge, "_request", mock_req)
    with smart_model.eval_options(policy="on_demand", thinking="disabled"):
        res_th = smart_search.run(conn, smart_search.Turn(
            text="找2023年以后发表的，聊聊数字经济如何影响碳排放的论文", source_id=ids[0],
        ))
    assert seen_payloads == [{"thinking": {"type": "disabled"}}, None]
    assert res_th["turns"][0]["interpretation"] == "模型解析"


def test_formal_doc_status_conflict_and_retention(tmp_path, monkeypatch):
    """正式文件与草稿/模板/征求意见稿/异类文书冲突判定及防误杀验证。"""
    docs = tmp_path / "formal_docs"
    docs.mkdir()
    files = {
        "formal_contract_2025.md": (
            "# 正式采购合同（2025年度）\n"
            "第一条 本正式采购合同约定华北和西南区域高密机柜供应商报价。\n"
            "第二条 验收标准：到货后完成连续 72 小时联调验收。\n"
        ),
        "nw_draft.md": (
            "# 正式采购合同（草稿）\n"
            "状态：草稿，仅供法务及采购部门内部审阅修改，尚未生效。\n"
            "摘要：本正式采购合同草案比较华北和西南供应商报价，附带初步验收标准。\n"
        ),
        "nw_template.md": (
            "# 采购合同模板\n"
            "用途：通用模板文本，签署前请替换华北和西南供应商报价及验收标准，供正式采购合同参考。\n"
        ),
        "contract_review_v1.md": (
            "# 正式采购合同（征求意见稿）\n"
            "说明：公开征求业务部门意见，含华北和西南供应商报价及初步验收标准。\n"
        ),
        "nw_eval_report.md": (
            "# 华北和西南供应商报价专项评估报告\n"
            "说明：本文为正式采购合同前置阶段调研评估报告，尚未签约。包含华北、西南、供应商报价及验收标准。\n"
        ),
        "contract_minutes.md": (
            "# 关于采购合同条款的评审会议纪要\n"
            "摘要：会议纪要记录了华北和西南供应商报价、验收标准以及正式采购合同讨论意见。\n"
        ),
        "scheduler_formal_plan.md": (
            "# 算力调度平台正式技术方案\n"
            "说明：此前草稿已废止，现发布正式版，替代旧模板和征求意见稿。\n"
            "正文：算力调度平台支持多活容灾切换，本正式技术方案即日起执行。\n"
        ),
        "cold_approval_doc.md": (
            "# 冷链物流正式立项批复\n"
            "状态：初稿，待财务复核，尚未生效。\n"
            "正文：本正式立项批复涵盖冷链物流及温控标准建设。\n"
        ),
        "cold_approval_ok.md": (
            "# 冷链物流正式立项批复\n"
            "文号：批复〔2025〕21号。\n"
            "正文：本正式立项批复核准冷链物流及温控标准一期项目。\n"
        ),
        "unclear_contract.md": (
            "# 年度设备采购协议书\n"
            "正文：本正式采购合同约定华北和西南设备供应商报价及交付验收标准。\n"
        ),
    }
    for fname, content in files.items():
        (docs / fname).write_text(content, encoding="utf-8")

    conn = db.connect()
    db.init_db(conn)
    try:
        sid = store.add_source(conn, docs)["source_id"]
        scanner.scan_source(conn, sid)
        indexer.index_pending(conn, sid)

        settings = dict(model_settings.DEFAULT_SETTINGS, provider="openai", model="demo",
                        base_url="https://model.invalid/v1", api_key="fake-key", allow_cloud=True)
        monkeypatch.setattr(model_settings, "load_settings", lambda c: settings)

        q_contract = "找那份对比华北和西南供应商报价并含验收标准的正式采购合同"
        monkeypatch.setattr(knowledge, "_request", lambda *a, **kw: json.dumps({
            "conditions": [
                {"i": 0, "kind": "term", "text": "华北"},
                {"i": 1, "kind": "term", "text": "西南"},
                {"i": 1, "kind": "term", "text": "供应商报价"},
                {"i": 1, "kind": "term", "text": "验收标准"},
                {"i": 2, "kind": "term", "text": "正式采购合同"},
            ]
        }, ensure_ascii=False))
        with smart_model.eval_options(policy="current"):
            res_ok = smart_search.run(conn, smart_search.Turn(text=q_contract, source_id=sid))
        assert res_ok["turns"][0]["interpretation"] == "模型解析"
        full_names = [f["name"] for f in res_ok["items"] if f["level"] == "full"]
        assert "formal_contract_2025.md" in full_names
        assert full_names[0] == "formal_contract_2025.md"
        for bad_name in ("nw_draft.md", "nw_template.md", "contract_review_v1.md", "nw_eval_report.md", "contract_minutes.md"):
            assert bad_name not in full_names, f"{bad_name} 不得进入正式采购合同的 full"
        by_name = {f["name"]: f for f in res_ok["items"]}
        for conflict_name in ("nw_draft.md", "contract_review_v1.md"):
            item = by_name[conflict_name]
            assert item["level"] == "partial"
            assert item["status_conflicts"], f"{conflict_name} 应带状态冲突说明"
            formal_idx = next(idx for idx, c in enumerate(res_ok["turns"][0]["conditions"]) if c["terms"] == ["正式采购合同"])
            assert formal_idx in item["missing"]
            assert any(ev.get("index") == formal_idx and ev.get("conflict") and ev.get("conflict_reason")
                       for ev in item["evidence"])

        # 模型失败回退路径同样不得将草稿/模板/征求意见稿/评估报告/会议纪要放入 full
        def _boom(*a, **kw):
            raise TimeoutError("mock timeout")
        monkeypatch.setattr(knowledge, "_request", _boom)
        with smart_model.eval_options(policy="current"):
            res_fb = smart_search.run(conn, smart_search.Turn(text=q_contract, source_id=sid))
        assert "已用本地解析" in res_fb["turns"][0]["interpretation"]
        fb_full = {f["name"] for f in res_fb["items"] if f["level"] == "full"}
        assert not (fb_full & {"nw_draft.md", "nw_template.md", "contract_review_v1.md", "nw_eval_report.md", "contract_minutes.md"})

        # 显式排除草稿仍完全过滤
        r_excl = smart_search.retrieve(conn, smart_intent.parse("找正式采购合同，不要草稿"), sid)["items"]
        assert "nw_draft.md" not in {i["name"] for i in r_excl}

        # 防误杀：「此前草稿已废止，现发布正式版」不得抑制正式技术方案
        r_plan = smart_search.retrieve(conn, smart_intent.parse("找算力调度平台的正式技术方案"), sid)["items"]
        assert [i["name"] for i in r_plan if i["level"] == "full"] == ["scheduler_formal_plan.md"]

        # 中性文件名但状态栏标「初稿、尚未生效」阻断 full
        r_cold = smart_search.retrieve(conn, smart_intent.parse("找冷链物流的正式立项批复"), sid)["items"]
        assert [i["name"] for i in r_cold if i["level"] == "full"] == ["cold_approval_ok.md"]
        assert {i["name"]: i for i in r_cold}["cold_approval_doc.md"]["status_conflicts"]

        # 保留「只找草稿」「找合同模板」「找引用采购合同的评审会议纪要」
        assert "nw_draft.md" in {i["name"] for i in smart_search.retrieve(conn, smart_intent.parse("只找草稿"), sid)["items"] if i["level"] == "full"}
        assert [i["name"] for i in smart_search.retrieve(conn, smart_intent.parse("找合同模板"), sid)["items"] if i["level"] == "full"] == ["nw_template.md"]
        assert [i["name"] for i in smart_search.retrieve(conn, smart_intent.parse("找引用采购合同的评审会议纪要"), sid)["items"] if i["level"] == "full"] == ["contract_minutes.md"]
    finally:
        conn.close()


def test_chinese_inword_conjunctions_and_b05(tmp_path, monkeypatch):
    """验证词内连接字保护、常规并列/引号/否定/偏好以及 B05 端到端。"""
    def _terms(q):
        return [c["terms"] for c in smart_intent.parse(q)]

    assert _terms("劳动参与率和就业率") == [["劳动参与率"], ["就业率"]]
    assert _terms("参与度与满意度") == [["参与度"], ["满意度"]]
    assert _terms("与会人员和会议预算") == [["与会人员"], ["会议预算"]]
    assert _terms("碳达峰与碳中和") == [["碳达峰"], ["碳中和"]]
    assert _terms("共和制度与政治参与") == [["共和制度"], ["政治参与"]]
    assert _terms("甲与乙") == [["甲"], ["乙"]]
    assert _terms('“碳达峰与碳中和”和预算') == [["碳达峰与碳中和"], ["预算"]]
    assert _terms("碳中和目标和减排路径") == [["碳中和目标"], ["减排路径"]]
    assert _terms("在报告中和合同中") == [["在报告中"], ["合同中"]]

    neg_c = smart_intent.parse("采购合同，不要草稿与模板")
    assert [(c["kind"], c["terms"]) for c in neg_c] == [
        ("term", ["采购合同"]), ("exclude", ["草稿"]), ("exclude", ["模板"]),
    ]
    pref_c = smart_intent.parse("数字经济，最好包含参与度与满意度")
    assert [(c["kind"], c["terms"]) for c in pref_c] == [
        ("term", ["数字经济"]), ("prefer", ["参与度"]), ("prefer", ["满意度"]),
    ]

    # B05 关闭模型时至少不损坏「劳动参与率」
    q_b05 = "帮我找评估延迟退休对劳动参与率影响的断点回归中文论文"
    local_b05 = smart_intent.parse(q_b05)
    terms_b05 = [t for c in local_b05 for t in (c.get("terms") or [])]
    assert any("劳动参与率" in t for t in terms_b05)
    assert all(not t.endswith("劳动参") and not t.startswith("率") for t in terms_b05)

    # 隔离两页 PDF + 方法局限负例，配合固定模型响应验证第 2 页方法证据
    import fitz
    b05_dir = tmp_path / "b05_corpus"
    b05_dir.mkdir()
    pdf_path = b05_dir / "rdd_b05.pdf"
    doc = fitz.open()
    for page_text in [
        "延迟退休与城镇劳动参与率研究\n学术期刊 · 中文论文\n摘要：评估延迟退休政策对劳动参与率的净影响。",
        "第二章 实证策略\n本文使用断点回归识别延迟退休对劳动参与率的因果效应。",
    ]:
        page = doc.new_page()
        page.insert_text((72, 72), page_text, fontname="china-s", fontsize=11)
    doc.save(str(pdf_path))
    doc.close()
    (b05_dir / "rdd_limit.md").write_text(
        "# 断点回归方法的理论局限\n中文论文。本文重点讨论断点回归的局限，并未采用断点回归。\n",
        encoding="utf-8",
    )

    conn = db.connect()
    db.init_db(conn)
    try:
        sid = store.add_source(conn, b05_dir)["source_id"]
        scanner.scan_source(conn, sid)
        indexer.index_pending(conn, sid)
        settings = dict(model_settings.DEFAULT_SETTINGS, provider="openai", model="demo",
                        base_url="https://model.invalid/v1", api_key="fake-key", allow_cloud=True)
        monkeypatch.setattr(model_settings, "load_settings", lambda c: settings)
        monkeypatch.setattr(knowledge, "_request", lambda *a, **kw: json.dumps({
            "conditions": [
                {"i": 2, "kind": "term", "text": "延迟退休"},
                {"i": 2, "kind": "term", "text": "劳动参与率"},
                {"i": 2, "kind": "method", "text": "断点回归"},
            ]
        }, ensure_ascii=False))
        res_b05 = smart_search.run(conn, smart_search.Turn(text=q_b05, source_id=sid))
        assert res_b05["turns"][0]["interpretation"] == "模型解析"
        full_b05 = [i for i in res_b05["items"] if i["level"] == "full"]
        assert [i["name"] for i in full_b05] == ["rdd_b05.pdf"]
        method_idx = next(idx for idx, c in enumerate(res_b05["turns"][0]["conditions"]) if c["kind"] == "method")
        assert any(ev["index"] == method_idx and ev["page"] == 2 for ev in full_b05[0]["evidence"])
    finally:
        conn.close()


def test_model_failure_codes_distinguished(corpus, monkeypatch):
    """区分空输出、JSON解析失败、非原文子串、超时与请求失败错误码，且不泄露凭据。"""
    conn, ids = corpus
    settings = dict(model_settings.DEFAULT_SETTINGS, provider="openai", model="demo",
                    base_url="https://model.invalid/v1", api_key="secret-token-xyz", allow_cloud=True)
    monkeypatch.setattr(model_settings, "load_settings", lambda c: settings)
    q = "分析数字经济如何影响碳排放的论文"

    for behavior, exp_code in [
        ("", "empty_response"),
        ("   \n ", "empty_response"),
        ("{bad json", "invalid_json"),
        (json.dumps({"conditions": [{"i": 1, "kind": "term", "text": "完全捏造词"}]}), "non_substring"),
        (TimeoutError("timed out after 8s"), "timeout"),
        (knowledge.KnowledgeError("无法连接生成接口：timed out"), "timeout"),
        (knowledge.KnowledgeError("生成接口返回 429：rate limit secret-token-xyz"), "request_error"),
    ]:
        def _fake(*a, _b=behavior, **kw):
            if isinstance(_b, Exception):
                raise _b
            return _b
        monkeypatch.setattr(knowledge, "_request", _fake)
        with smart_model.eval_options(policy="current"):
            _, interp = smart_model.interpret(conn, q, [], ids[0])
        trace = smart_model.get_last_trace()
        assert "已用本地解析" in interp
        assert trace["validation_code"] == exp_code
        assert "secret-token-xyz" not in str(trace.get("validation_detail") or "")
        if exp_code == "request_error":
            assert "429" in str(trace.get("validation_detail") or "")


def test_b07_compound_topic_and_proper_noun_guards(tmp_path):
    """B07 主题-分析维度拆分、不要已知方法→avoid_method、不含→字面exclude，与完整专名/修饰语/引号保护。"""
    q_b07 = "帮我找分析新能源补贴政策效应的中文文件，不要固定效应"
    c_b07 = smart_intent.parse(q_b07)
    assert [(c["kind"], c["terms"]) for c in c_b07] == [
        ("language", ["中文"]),
        ("term", ["新能源补贴"]),
        ("term", ["政策效应"]),
        ("avoid_method", ["固定效应"]),
    ]
    q_b07_lit = "帮我找分析新能源补贴政策效应的中文文件，不含固定效应"
    c_b07_lit = smart_intent.parse(q_b07_lit)
    assert c_b07_lit[-1] == {"kind": "exclude", "terms": ["固定效应"], "label": "排除 · 固定效应"}

    assert [c["terms"] for c in smart_intent.parse("找研究绿色信贷减排效应的中文论文") if c["kind"] == "term"] == [
        ["绿色信贷"], ["减排效应"],
    ]
    assert [c["terms"] for c in smart_intent.parse("找分析财政贴息传导机制的报告") if c["kind"] == "term"] == [
        ["财政贴息"], ["传导机制"], ["报告"],
    ]

    # 完整专名、纯形容词修饰语与引号反例不误拆
    assert [c["terms"] for c in smart_intent.parse("找全要素生产率的论文") if c["kind"] == "term"] == [["全要素生产率"]]
    assert [c["terms"] for c in smart_intent.parse("找地方政府专项债的文件") if c["kind"] == "term"] == [["地方政府专项债"]]
    assert [c["terms"] for c in smart_intent.parse("找宏观政策效应的文件") if c["kind"] == "term"] == [["宏观政策效应"]]
    assert [c["terms"] for c in smart_intent.parse('找“新能源补贴政策效应”的文件') if c["kind"] == "term"] == [["新能源补贴政策效应"]]

    b07_dir = tmp_path / "b07_docs"
    b07_dir.mkdir()
    (b07_dir / "policy_b07.md").write_text(
        "# 新能源补贴对制造业研发投入的政策效应分析\n本文评估财政新能源补贴对企业创新的政策效应，采用倾向得分匹配，未使用面板回归。\n",
        encoding="utf-8",
    )
    (b07_dir / "policy_b07_no_fe.md").write_text(
        "# 新能源补贴与企业创新的政策效应分析\n本文评估新能源补贴政策效应，未使用固定效应。\n",
        encoding="utf-8",
    )
    (b07_dir / "policy_excluded_fe.md").write_text(
        "# 新能源补贴政策效应分析\n本文采用固定效应检验新能源补贴的政策效应。\n",
        encoding="utf-8",
    )
    (b07_dir / "policy_only_subsidy.md").write_text(
        "# 新能源补贴实施办法\n本文仅列出财政新能源补贴申报口径。\n",
        encoding="utf-8",
    )
    conn = db.connect()
    db.init_db(conn)
    try:
        sid = store.add_source(conn, b07_dir)["source_id"]
        scanner.scan_source(conn, sid)
        indexer.index_pending(conn, sid)
        items_avoid = smart_search.retrieve(conn, c_b07, sid)["items"]
        by_avoid = {i["name"]: i for i in items_avoid}
        assert [i["name"] for i in items_avoid if i["level"] == "full"] == ["policy_b07_no_fe.md"]
        assert by_avoid["policy_b07.md"]["level"] == "partial"
        assert "policy_excluded_fe.md" not in by_avoid

        items_lit = smart_search.retrieve(conn, c_b07_lit, sid)["items"]
        assert "policy_b07.md" in {i["name"] for i in items_lit if i["level"] == "full"}
        assert "policy_excluded_fe.md" not in {i["name"] for i in items_lit}
    finally:
        conn.close()


def test_default_on_demand_policy_and_current_rollback(corpus, provider):
    """默认策略已切至 on_demand：简单检索免调模型，复杂口语化查询按需调用，且可显式回退至 current。"""
    assert smart_model.DEFAULT_POLICY == "on_demand"
    conn, ids = corpus
    for simple in ("采购合同，不要草稿和模板", "预算和合同，排除草稿", "只保留使用双重差分法的"):
        out = smart_search.run(conn, smart_search.Turn(text=simple, source_id=ids[0]))
        assert out["turns"][0]["interpretation"] == "本地解析"
    assert len(provider) == 0

    complex_out = smart_search.run(conn, smart_search.Turn(text="聊聊数字经济如何影响碳排放的论文", source_id=ids[0]))
    assert complex_out["turns"][0]["interpretation"] == "模型解析"
    assert len(provider) == 1

    with smart_model.eval_options(policy="current"):
        cur_out = smart_search.run(conn, smart_search.Turn(text="预算", source_id=ids[0]))
        assert cur_out["turns"][0]["interpretation"] == "模型解析"
    assert len(provider) == 2


def test_r07_avoid_method_vs_literal_exclude(tmp_path):
    """R07：区分『不要已知方法』(avoid_method) 与字面词排除 (exclude)，含混合、跨页及多轮追问移除。"""
    c_avoid = smart_intent.parse("帮我找分析绿色信贷减排效应的中文论文，不要倾向得分匹配")
    assert [(c["kind"], c.get("terms")) for c in c_avoid] == [
        ("language", ["中文"]),
        ("paper", None),
        ("term", ["绿色信贷"]),
        ("term", ["减排效应"]),
        ("avoid_method", ["倾向得分匹配"]),
    ]
    assert c_avoid[-1]["label"] == "排除使用 · 倾向得分匹配"
    assert smart_intent.parse("绿色信贷，不要采用倾向得分匹配")[-1]["kind"] == "avoid_method"
    assert smart_intent.parse("绿色信贷，excluding propensity score matching")[-1]["kind"] == "avoid_method"

    for lit_q in (
        "绿色信贷，不含倾向得分匹配",
        "绿色信贷，不出现“倾向得分匹配”",
        "绿色信贷，排除关键词“倾向得分匹配”",
        "绿色信贷，不要“倾向得分匹配”",
    ):
        lit_c = smart_intent.parse(lit_q)
        assert lit_c[-1]["kind"] == "exclude" and lit_c[-1]["terms"] == ["倾向得分匹配"]
        assert lit_c[-1]["label"] == "排除 · 倾向得分匹配"

    assert smart_intent.parse("采购合同，不要草稿")[-1] == {
        "kind": "exclude", "terms": ["草稿"], "label": "排除 · 草稿",
    }
    assert smart_intent.parse("找报告，不要会议纪要")[-1] == {
        "kind": "exclude", "terms": ["会议纪要"], "label": "排除 · 会议纪要",
    }
    assert [(c["kind"], c["terms"]) for c in smart_intent.parse("绿色信贷，不要倾向得分匹配和工具变量法")] == [
        ("term", ["绿色信贷"]),
        ("avoid_method", ["倾向得分匹配"]),
        ("avoid_method", ["工具变量法"]),
    ]
    assert [(c["kind"], c["terms"]) for c in smart_intent.parse("绿色信贷，不要倾向得分匹配和草稿")] == [
        ("term", ["绿色信贷"]),
        ("avoid_method", ["倾向得分匹配"]),
        ("exclude", ["草稿"]),
    ]

    r07_dir = tmp_path / "r07_docs"
    r07_dir.mkdir()
    (r07_dir / "green_credit_emission_2025.md").write_text(
        "# 绿色信贷对高耗能企业减排效应检验\n发表时间：2025年4月\n学术期刊\n"
        "摘要：本文实证评估绿色信贷引导重污染企业降低排放的减排效应及融资约束渠道。\n"
        "研究方法：本文采用工具变量法克服内生性，未使用倾向得分匹配。\n",
        encoding="utf-8",
    )
    (r07_dir / "green_credit_psm_2025.md").write_text(
        "# 绿色信贷减排效应的多期对比研究\n发表时间：2025年4月\n学术期刊\n"
        "摘要：本文测算绿色信贷对高碳行业的减排效应。\n研究设计：本文采用倾向得分匹配为授信企业筛选对照组。\n",
        encoding="utf-8",
    )
    (r07_dir / "green_credit_no_mention.md").write_text(
        "# 绿色信贷减排效应基线分析\n发表时间：2025年4月\n学术期刊\n"
        "摘要：本文测算绿色信贷对重污染行业的减排效应，未写明任何配对方法名称。\n",
        encoding="utf-8",
    )
    (r07_dir / "green_credit_ref_only.md").write_text(
        "# 绿色信贷减排效应文献梳理\n发表时间：2025年4月\n学术期刊\n"
        "摘要：本文考察绿色信贷的减排效应。\n参考文献：[1] 倾向得分匹配在政策评估中的应用综述。\n",
        encoding="utf-8",
    )
    import fitz
    doc = fitz.open()
    p1 = doc.new_page()
    p1.insert_text((72, 72), "绿色信贷减排效应研究\n发表时间：2025年\n学术期刊\n摘要：第一页说明未使用倾向得分匹配。", fontname="china-s", fontsize=11)
    p2 = doc.new_page()
    p2.insert_text((72, 72), "实证检验：本文采用倾向得分匹配估计绿色信贷的减排效应。", fontname="china-s", fontsize=11)
    doc.save(str(r07_dir / "green_credit_contradict.pdf"))
    doc.close()

    conn = db.connect()
    db.init_db(conn)
    try:
        sid = store.add_source(conn, r07_dir)["source_id"]
        scanner.scan_source(conn, sid)
        indexer.index_pending(conn, sid)

        res_avoid = smart_search.run(conn, smart_search.Turn(
            text="帮我找分析绿色信贷减排效应的中文论文，不要倾向得分匹配", source_id=sid,
        ))
        by_name = {i["name"]: i for i in res_avoid["items"]}
        assert [i["name"] for i in res_avoid["items"] if i["level"] == "full"] == ["green_credit_emission_2025.md"]
        assert by_name["green_credit_no_mention.md"]["level"] == "partial"
        assert by_name["green_credit_ref_only.md"]["level"] == "partial"
        assert "green_credit_psm_2025.md" not in by_name
        assert "green_credit_contradict.pdf" not in by_name

        # 字面词排除：即使句中说明未使用也应严格排除
        res_lit = smart_search.retrieve(
            conn, smart_intent.parse("帮我找分析绿色信贷减排效应的中文论文，不出现“倾向得分匹配”"), sid,
        )
        assert "green_credit_emission_2025.md" not in {i["name"] for i in res_lit["items"]}

        # 多轮追加与移除 avoid_method
        r_t0 = smart_search.run(conn, smart_search.Turn(text="绿色信贷和减排效应的中文论文", source_id=sid))
        assert "green_credit_psm_2025.md" in {i["name"] for i in r_t0["items"] if i["level"] == "full"}
        r_t1 = smart_search.run(conn, smart_search.Turn(
            session_id=r_t0["session_id"], revision=r_t0["revision"], source_id=sid, text="不要倾向得分匹配",
        ))
        assert r_t1["turns"][-1]["conditions"][-1]["kind"] == "avoid_method"
        assert [i["name"] for i in r_t1["items"] if i["level"] == "full"] == ["green_credit_emission_2025.md"]
        r_t2 = smart_search.run(conn, smart_search.Turn(
            session_id=r_t1["session_id"], revision=r_t1["revision"], source_id=sid, remove=len(r_t1["turns"][-1]["conditions"]) - 1,
        ))
        assert "green_credit_psm_2025.md" in {i["name"] for i in r_t2["items"] if i["level"] == "full"}
    finally:
        conn.close()


def test_r10_bilingual_method_vocab_and_large_pool(tmp_path, monkeypatch):
    """R10：统一中英文方法等价词表、双向检索、跨页定位、歧义缩写隔离及大库前 5 候选保障。"""
    for zh_term, en_alias in (
        ("工具变量法", "instrumental variable"),
        ("倾向得分匹配", "propensity score matching"),
        ("断点回归", "regression discontinuity"),
        ("合成控制法", "synthetic control"),
        ("事件研究法", "event study"),
    ):
        vs = smart_intent.variants(zh_term, {})
        assert any(en_alias == v.casefold() for v in vs[:5]), f"{zh_term} -> {vs}"

    # 即使存在多条用户自定义同义词，英文等价词仍须进入前 5 候选且不丢用户词
    custom_vs = smart_intent.variants("工具变量法", {"工具变量法": ["工具变量模型", "二阶段最小二乘", "2SLS法"]})
    assert "instrumental variable" in {v.casefold() for v in custom_vs[:5]}
    assert {"工具变量模型", "二阶段最小二乘"} <= set(custom_vs)

    # 歧义裸缩写 IV / FE 不进入词表
    assert "iv" not in smart_intent.KNOWN_METHODS
    assert "fe" not in smart_intent.KNOWN_METHODS

    r10_dir = tmp_path / "r10_docs"
    r10_dir.mkdir()
    import fitz

    def _pdf(path_obj, pages: list[str]):
        d = fitz.open()
        for body in pages:
            pg = d.new_page()
            if any(ord(ch) > 127 for ch in body):
                pg.insert_text((72, 72), body, fontname="china-s", fontsize=11)
            else:
                pg.insert_text((72, 72), body, fontsize=11)
        d.save(str(path_obj))
        d.close()

    _pdf(r10_dir / "esg_iv_en_2025.pdf", [
        "ESG Rating Dispersion and Corporate Financing Cost\nPublished online: March 2025\nAcademic Journal\n"
        "Abstract: We study how ESG rating affects corporate debt financing cost.",
        "Section 2 Identification Strategy\nWe apply instrumental variable estimation to address endogeneity.",
    ])
    _pdf(r10_dir / "esg_no_iv_en_2025.pdf", [
        "ESG Rating and Financing Cost\nPublished online: April 2025\nAcademic Journal\n"
        "Abstract: We examine ESG rating and financing cost.",
        "Section 2 Method Notes\nWe do not use instrumental variable estimation due to weak instruments.",
    ])
    _pdf(r10_dir / "esg_section_iv_prose_2025.pdf", [
        "ESG Rating Overview\nAcademic Journal\nAbstract: We review ESG rating and financing cost.",
        "Section IV Discussion\nIn Section IV we discuss robustness and policy implications.",
    ])
    (r10_dir / "esg_iv_zh_2025.md").write_text(
        "# ESG rating 与企业 financing cost 关系检验\n发表时间：2025年4月\n学术期刊\n"
        "摘要：本文研究 ESG rating 与 financing cost 的关系，正文采用工具变量法消除内生性偏误。\n",
        encoding="utf-8",
    )
    for idx in range(12):
        (r10_dir / f"distractor_{idx:02d}.md").write_text(
            f"# 行业简报 #{idx}\n本文介绍一般宏观金融指标与企业信用动态。\n", encoding="utf-8",
        )

    conn = db.connect()
    db.init_db(conn)
    try:
        sid = store.add_source(conn, r10_dir)["source_id"]
        scanner.scan_source(conn, sid)
        indexer.index_pending(conn, sid)

        # 大库候选截断阈值以下回归（同时注入用户自定义同义词占位测试）
        from shiyuan import query as _q
        _q.update_settings(conn, {"custom": [["工具变量法", "二阶段最小二乘估计", "2SLS法", "IV估计"]]})
        monkeypatch.setattr(smart_search, "MAX_DOCS", 5)
        clauses_zh = smart_intent.parse("ESG rating 和 financing cost，使用工具变量法")
        res_zh = smart_search.retrieve(conn, clauses_zh, sid)
        assert res_zh["limited"] is True
        by_name = {i["name"]: i for i in res_zh["items"]}
        assert {"esg_iv_en_2025.pdf", "esg_iv_zh_2025.md"} <= {
            i["name"] for i in res_zh["items"] if i["level"] == "full"
        }
        assert by_name["esg_no_iv_en_2025.pdf"]["level"] == "partial"
        assert "esg_section_iv_prose_2025.pdf" not in {
            i["name"] for i in res_zh["items"] if i["level"] == "full"
        }
        ev_en_method = [e for e in by_name["esg_iv_en_2025.pdf"]["evidence"] if clauses_zh[e["index"]]["kind"] == "method"]
        assert ev_en_method and ev_en_method[0]["page"] == 2 and "instrumental variable" in ev_en_method[0]["match"].lower()

        # 英文查询反查中文正例
        clauses_en = smart_intent.parse("ESG rating and financing cost, using instrumental variable")
        res_en = smart_search.retrieve(conn, clauses_en, sid)
        assert {"esg_iv_en_2025.pdf", "esg_iv_zh_2025.md"} <= {
            i["name"] for i in res_en["items"] if i["level"] == "full"
        }
    finally:
        conn.close()


def test_r06_deterministic_topic_doc_split_and_guards(tmp_path):
    """R06：可确定『包含 A 和 B 的主题＋文种』本地拆分、防误拆保护及 B05 零退化。"""
    c_r06 = smart_intent.parse("找包含与会人员和会议预算的碳中和通知")
    assert [(c["kind"], c["terms"]) for c in c_r06] == [
        ("term", ["与会人员"]),
        ("term", ["会议预算"]),
        ("term", ["碳中和"]),
        ("term", ["通知"]),
    ]

    assert [(c["kind"], c["terms"]) for c in smart_intent.parse("找设备维保的合同模板")] == [
        ("term", ["设备维保"]),
        ("term", ["合同模板"]),
    ]
    assert [(c["kind"], c["terms"]) for c in smart_intent.parse("找包含财务指标和风险提示的ESG报告")] == [
        ("term", ["财务指标"]),
        ("term", ["风险提示"]),
        ("term", ["ESG"]),
        ("term", ["报告"]),
    ]
    assert [(c["kind"], c["terms"]) for c in smart_intent.parse("找包含审批流程和应急预案的供应链通知")] == [
        ("term", ["审批流程"]),
        ("term", ["应急预案"]),
        ("term", ["供应链"]),
        ("term", ["通知"]),
    ]

    # 引号专名、修饰短语「我的…」及「…的局限」不被误拆
    assert [(c["kind"], c["terms"]) for c in smart_intent.parse('找包含“碳中和与碳达峰”的年度报告')] == [
        ("term", ["碳中和与碳达峰"]),
        ("term", ["年度报告"]),
    ]
    assert [(c["kind"], c["terms"]) for c in smart_intent.parse('找“我的合同通知”')] == [
        ("term", ["我的合同通知"]),
    ]
    c_lim = smart_intent.parse("找讨论固定效应的局限的论文")
    assert any(c["kind"] == "term" and "固定效应的局限" in c["terms"][0] for c in c_lim)

    # B05 及词内连接字保护不退化
    assert [(c["kind"], c.get("terms")) for c in smart_intent.parse("找参与度与满意度以及碳达峰与碳中和的报告")] == [
        ("term", ["参与度"]),
        ("term", ["满意度"]),
        ("term", ["碳达峰"]),
        ("term", ["碳中和"]),
        ("term", ["报告"]),
    ]
    assert [c["terms"] for c in smart_intent.parse("找研究劳动参与率和就业率的中文论文") if c["kind"] == "term"] == [
        ["劳动参与率"], ["就业率"],
    ]

    r06_dir = tmp_path / "r06_docs"
    r06_dir.mkdir()
    (r06_dir / "carbon_neutral_meeting_notice.md").write_text(
        "# 关于召开2025年重点园区碳中和推进专题会的通知\n"
        "一、与会人员：各新能源研究组负责人与电网调度专家。\n"
        "二、会议预算：本次碳中和专项研讨会的会议预算按差旅及会务定额报销。\n",
        encoding="utf-8",
    )
    (r06_dir / "carbon_peak_agenda_draft.md").write_text(
        "# 碳达峰工作调研会通知（草稿）\n状态：草稿，尚未印发。\n一、与会人员：气候政策组内部人员。\n",
        encoding="utf-8",
    )
    conn = db.connect()
    db.init_db(conn)
    try:
        sid = store.add_source(conn, r06_dir)["source_id"]
        scanner.scan_source(conn, sid)
        indexer.index_pending(conn, sid)
        with smart_model.eval_options(policy="on_demand"):
            out = smart_search.run(conn, smart_search.Turn(text="找包含与会人员和会议预算的碳中和通知", source_id=sid))
        assert out["turns"][0]["interpretation"] == "本地解析"
        assert [i["name"] for i in out["items"] if i["level"] == "full"] == ["carbon_neutral_meeting_notice.md"]
    finally:
        conn.close()


def test_proxy_retry_does_not_retry_timeout(monkeypatch):
    """代理容错仅重试 TLS/隧道断连异常，8 秒超时不叠加无条件直连重试。"""
    import ssl
    import urllib.error
    import urllib.request

    assert knowledge._is_proxy_tls_or_tunnel_error(urllib.error.URLError(TimeoutError("timed out"))) is False
    assert knowledge._is_proxy_tls_or_tunnel_error(urllib.error.URLError(ssl.SSLError("EOF occurred in violation of protocol"))) is True

    calls = []
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {"https": "http://127.0.0.1:7890"})

    def fake_urlopen(req, timeout=8):
        calls.append("proxy")
        raise urllib.error.URLError(TimeoutError("timed out"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(knowledge, "_open_direct", lambda req, timeout: (_ for _ in ()).throw(AssertionError("超时不应直连重试")))
    knowledge._DIRECT_HOSTS.discard("timeout-host.invalid")

    with pytest.raises(knowledge.KnowledgeError):
        knowledge._post_json("https://timeout-host.invalid/v1/chat/completions", {"model": "x"}, {}, 8)
    assert calls == ["proxy"]


@pytest.mark.unit
def test_smart_intent_strip_equivalence_and_boundaries():
    assert smart_intent._strip("  :请问帮我找一下关于碳排放？! ") == "碳排放"
    assert smart_intent._strip("只看必须有且包含双重差分法的论文") == "双重差分法的论文"
    assert smart_intent._strip("有效样本量") == "有效样本量"
    assert smart_intent._strip("关于研究背景") == "背景"
    assert smart_intent._strip("find  carbon emissions") == "carbon emissions"
    assert smart_intent._strip("且有碳排放") == "碳排放"
    assert smart_intent._strip("且关于") == "且关于"
    assert smart_intent._strip("find ") == "find"
    assert smart_intent._strip("find 预算 ") == "预算"
    assert smart_intent._strip("  ::？？!!  ") == ""
    assert smart_intent._strip("的" * 5 + "合同") == "合同"


@pytest.mark.unit
def test_smart_intent_strip_linear_time_on_repeated_prefixes():
    import time

    for ch in ("的", "只"):
        payload = ch * 32000
        start = time.perf_counter()
        out = smart_intent._strip(payload)
        elapsed = time.perf_counter() - start
        assert out == ""
        assert elapsed < 0.2, f"_strip({ch!r}*32000) took {elapsed:.3f}s"



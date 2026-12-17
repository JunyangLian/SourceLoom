"""Beta 5.0 续接任务补充验收。复用隔离样例，不访问真实服务。"""
import json
from shiyuan import knowledge
from shiyuan.personal_agent import models, tasks
from test_personal_agent_resume import corpus_env, _configure_external_model, _uid

def resume(env, message, **options):
    r = env["client"].post("/api/personal-agent/resume", json={"message": message, **options})
    assert r.status_code == 200, r.text[:100]
    return r.json()

def test_unrelated_topic(corpus_env):
    # 只有“城西租房进度”，没有“城西医院挂号”。
    d = resume(corpus_env, "城西医院挂号上次做到哪了？")
    print("X1", d["status"], (d.get("checkpoint") or {}).get("goal"))
    assert d["status"] in ("choose_task", "no_task")

def test_pagination(corpus_env):
    env = corpus_env
    for i in range(6):
        tasks.create_task(env["conn"],models.CreateTaskRequest(request_id=_uid(),goal=f"读书会第{i+1}期", source_id=env["src_a"]))
    tasks.create_task(env["conn"],models.CreateTaskRequest(request_id=_uid(),goal="无关家务",source_id=env["src_a"]))
    pages=[resume(env, "读书会上次做到哪了？",candidate_offset=i) for i in [0,5]]
    names=[c["goal"] for d in pages for c in d["candidates"]]
    print("X2", [p["candidate_total"] for p in pages], names)
    assert [p["candidate_total"] for p in pages]==[6,6]
    assert len(set(names))==len(names)==6 and all("读书会" in n for n in names)

def test_fabricated_reference_in_prose(corpus_env,monkeypatch):
    env=corpus_env
    _configure_external_model(env["conn"])
    calls=[]
    def stub(*args, **kwargs):
        calls.append(1)
        if len(calls)==1:
            return json.dumps({"queries":[{"q":"样本排除标准","purpose":"核对方法"}]})
        return json.dumps({"selected_ids":["E1"],"action":"请按 E99 提出的标准重新核对样本。","basis":"参见 E99 的要求","insufficient_evidence":False,"gaps":[]})
    monkeypatch.setattr(knowledge,"_request",stub)
    d=resume(env, "信任研究做到哪了？")
    print("X3", [e["id"] for e in d["evidence"]],d["suggestion"])
    assert len(calls)==2
    assert "E99" not in json.dumps(d["suggestion"])

def test_revoked_before_second_call(corpus_env,monkeypatch):
    env=corpus_env
    conn=env["conn"]
    _configure_external_model(conn)
    seen=[]
    def stub(settings, messages, *args, **kwargs):
        seen.append(json.dumps(messages, ensure_ascii=False))
        if len(seen)==1:
            conn.execute("UPDATE asset_locations SET selected = 0 WHERE location_id = ?", (env["draft_ref"]["location_id"],))
            conn.commit()
            return json.dumps({"queries":[{"q":"样本排除标准","purpose":"核对方法"}]})
        return json.dumps({"selected_ids":[],"action":"请重新核对研究进度和方法。","basis":"已保存任务","insufficient_evidence":True,"gaps":[]})
    monkeypatch.setattr(knowledge,"_request",stub)
    d=resume(env,"信任研究做到哪了？")
    print("X4",len(seen),[e["state"] for e in d["evidence_changes"]],"old text in second call", "初版设想" in "".join(seen[1:]))
    assert len(seen)>=1 and any(e["state"]=="unavailable" for e in d["evidence_changes"])
    assert "初版设想" not in "".join(seen[1:])

def test_irrelevant_query(corpus_env,monkeypatch):
    env=corpus_env
    _configure_external_model(env["conn"])
    calls=[]
    def stub(*args,**kwargs):
        calls.append(1)
        if len(calls)==1:
            return json.dumps({"queries":[{"q":"城西租房","purpose":"找租房材料"}]})
        return json.dumps({"selected_ids":["E99"],"action":"这是无效引用，测试回退。","basis":"","insufficient_evidence":False,"gaps":[]})
    monkeypatch.setattr(knowledge,"_request",stub)
    d=resume(env,"信任研究做到哪了？")
    print("X5",d["stats"]["queries_tried"],[e["name"] for e in d["evidence"]],d["suggestion"]["action"])
    assert not any("租房" in e["name"] for e in d["evidence"])
    # 正向补充：即使第一步模型提出无关词，仍能找到正确的组会意见材料
    assert any(e["name"] == "组会意见.md" and e["origin"] == "found" for e in d["evidence"])


def test_x2_positive_topicless_and_filtered_pagination(corpus_env):
    """X2 正向补充：无主题“上次”翻页与按名称过滤翻页均保持总数稳定且无重复/遗漏。"""
    env = corpus_env
    for i in range(6):
        tasks.create_task(
            env["conn"],
            models.CreateTaskRequest(request_id=_uid(), goal=f"读书会第{i+1}期", source_id=env["src_a"]),
        )
    # 1) 无主题翻页覆盖全量（共 10 个任务：4 个基础 + 6 个读书会）
    all_pages = [resume(env, "上次做到哪了？", candidate_offset=off) for off in (0, 5)]
    assert [p["candidate_total"] for p in all_pages] == [10, 10]
    all_ids = [c["task_id"] for p in all_pages for c in p["candidates"]]
    assert len(set(all_ids)) == 10

    # 2) 按 candidate_q="读书会" 过滤翻页覆盖全部 6 项，不混入其他任务
    filtered_pages = [
        resume(env, "上次做到哪了？", candidate_q="读书会", candidate_offset=off) for off in (0, 5)
    ]
    assert [p["candidate_total"] for p in filtered_pages] == [6, 6]
    filtered_goals = [c["goal"] for p in filtered_pages for c in p["candidates"]]
    assert len(set(filtered_goals)) == 6 and all("读书会" in g for g in filtered_goals)


def test_x3_positive_valid_citations_literal_models_and_gaps_guard(corpus_env, monkeypatch):
    """X3 正向补充：合法编号与真实文档型号正常通过；gaps 中的假编号同样被拦截。"""
    env = corpus_env
    conn = env["conn"]
    # 在甲库新增含普通型号（如 SL-500、仪器 E500）的文档，验证正常技术型号不会误伤
    (env["lib_a"] / "实验仪器说明.md").write_text(
        "# 信任研究设备清单\n主测终端采用 SL-500 与仪器 E500 完成计时采样。\n",
        encoding="utf-8",
    )
    from shiyuan import indexer, scanner

    scanner.scan_source(conn, env["src_a"])
    indexer.index_pending(conn, env["src_a"], ignore_budget=True)

    _configure_external_model(conn)
    step = 0

    def valid_stub(*args, **kwargs):
        nonlocal step
        step += 1
        if step == 1:
            return json.dumps({"queries": [{"q": "样本排除标准", "purpose": "找排除标准"}]})
        return json.dumps({
            "selected_ids": ["E2"],
            "action": "请结合 E2 核对 SL-500 采样标准并确认异常样本剔除规则。",
            "basis": "模型自撰不应透传",
            "insufficient_evidence": False,
            "gaps": [],
        })

    monkeypatch.setattr(knowledge, "_request", valid_stub)
    d_ok = resume(env, "信任研究做到哪了？")
    assert d_ok["mode"] == "assisted"
    assert d_ok["suggestion"]["source"] == "model"
    assert "SL-500" in d_ok["suggestion"]["action"]
    # 依据应由程序按受控编号表确定性生成，不含模型的自由文字
    assert d_ok["suggestion"]["basis"].startswith("依据：E2《组会意见.md》")

    # gaps 中夹带假编号 E99 同样必须整条拒收退回本地
    step = 0

    def gap_fake_stub(*args, **kwargs):
        nonlocal step
        step += 1
        if step == 1:
            return json.dumps({"queries": [{"q": "样本排除标准", "purpose": "找排除标准"}]})
        return json.dumps({
            "selected_ids": ["E2"],
            "action": "请先复核组会意见 E2。",
            "basis": "依据 E2",
            "insufficient_evidence": False,
            "gaps": ["还缺少 E99 补充材料"],
        })

    monkeypatch.setattr(knowledge, "_request", gap_fake_stub)
    d_gap_fake = resume(env, "信任研究做到哪了？")
    assert d_gap_fake["mode"] == "local"
    assert "E99" not in json.dumps(d_gap_fake, ensure_ascii=False)


def test_x4_positive_assisted_and_midflight_revision_or_scope_abort(corpus_env, monkeypatch):
    """X4 补充：无撤出时模型辅助正常；第一步期间换版返回 409 且不发第二步；停用库则不发第二步并安全降级。"""
    env = corpus_env
    conn = env["conn"]
    _configure_external_model(conn)

    # 1) 无撤出正常模型辅助路径
    call_count = 0

    def normal_stub(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return json.dumps({"queries": [{"q": "样本排除标准", "purpose": "查找排除条件"}]})
        return json.dumps({
            "selected_ids": ["E1", "E2"],
            "action": "请结合研究草稿 E1 与组会意见 E2 更新样本筛选条件。",
            "basis": "依据 E1、E2",
            "insufficient_evidence": False,
            "gaps": [],
        })

    monkeypatch.setattr(knowledge, "_request", normal_stub)
    d_norm = resume(env, "信任研究做到哪了？")
    assert d_norm["mode"] == "assisted"
    assert call_count == 2
    assert len(d_norm["evidence"]) >= 2

    # 2) 第一步期间知识库停用 -> 第二步前实时复核拦截，不再发起第二次模型请求
    from shiyuan import store

    calls_paused = []

    def pause_during_step1(*args, **kwargs):
        calls_paused.append(1)
        store.set_source_state(conn, env["src_a"], "paused")
        return json.dumps({"queries": [{"q": "样本排除标准", "purpose": "查排除条件"}]})

    monkeypatch.setattr(knowledge, "_request", pause_during_step1)
    d_paused = resume(env, "信任研究做到哪了？")
    assert len(calls_paused) == 1
    assert d_paused["mode"] == "local"
    assert d_paused["scope"]["scope_issue"]["code"] == "source_inactive"
    assert d_paused["evidence"] == []
    store.set_source_state(conn, env["src_a"], "active")

    # 3) 第一步期间任务推进到 v2 -> 第二步前实时复核即捕获并返回 409，绝不发起第二次模型请求
    calls_rev = []

    def update_during_step1(*args, **kwargs):
        calls_rev.append(1)
        tasks.update_task(
            conn,
            env["t_trust"],
            models.UpdateTaskRequest(
                request_id=_uid(),
                base_revision=1,
                goal="信任研究",
                hard_constraints=["样本排除标准"],
                progress="并发更新为 v2",
                next_step="已完成",
                references=[],
            ),
        )
        return json.dumps({"queries": [{"q": "样本排除标准", "purpose": "查排除条件"}]})

    monkeypatch.setattr(knowledge, "_request", update_during_step1)
    r_409 = env["client"].post("/api/personal-agent/resume", json={"message": "信任研究做到哪了？"})
    assert r_409.status_code == 409
    assert len(calls_rev) == 1

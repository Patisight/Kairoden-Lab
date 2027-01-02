"""Offline regression tests. All database and workspace writes go to a temporary directory."""
import json
import os
from pathlib import Path
import queue
import tempfile
import unittest
from unittest.mock import patch

import core
import dispatcher as d
import local_engines as engines
import mcp_server as mcp


class PlatformTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for obj, key, val in ((core,"DATA_DIR",self.root),(core,"LOG_DIR",self.root/"logs"),
                              (d,"LOG_DIR",self.root/"logs"),(core,"DB_PATH",self.root/"db.sqlite")):
            p = patch.object(obj,key,val)
            p.start()
            self.addCleanup(p.stop)
        with patch.object(d.AutoDispatcher,"refresh_probe"):
            self.dispatch = d.AutoDispatcher()
        self.dispatch._ensure_worker_locked = lambda mid: queue.Queue()
        (self.root/"paper").mkdir()
        self.pid = core.create_project("测试", str(self.root/"paper"),"paper")["id"]
        core.edit_project_mission(self.pid, "当前阶段", "codex", "固定目标")
        self.conn = core.get_conn()
        self.addCleanup(self.conn.close)

    def new_review(self):
        return core.create_review(self.pid,"","仅核对数据和边界","reviewer")

    def test_review_context_and_return(self):
        core.post_message(self.pid,"user","all","作者","不应导入的讨论")
        core.add_worklog(self.pid,"codex",summary="作者推断")
        r = self.new_review()
        msg = core.post_message(r["id"],"user","all","审核","只读委托材料")
        self.dispatch._poll_new_messages()
        jobs = self.conn.execute("SELECT * FROM dispatch_jobs WHERE project_id=?", (r["id"],)).fetchall()
        self.assertEqual([x["member_id"] for x in jobs], ["reviewer"])
        prompt=jobs[0]["prompt"]
        for term in ["固定目标","仅核对数据和边界","独立审核"]:
            self.assertIn(term,prompt)
        for term in ["作者推断","不应导入的讨论","@codex"]:
            self.assertNotIn(term,prompt)
        self.assertEqual(core.read_group_chat(r["id"])["messages"][0]["id"],msg["message_id"])
        # QA-01: Plain note / archive receipt MUST NOT be publishable as review verdict!
        receipt=core.post_message(r["id"],"reviewer","user","归档说明","文件已归档落盘")
        with self.assertRaises(ValueError):
            core.publish_review(r["id"],receipt["message_id"],"通过")
        # Formal structured submission works and requires override_reason if loosened to 通过!
        sub=core.submit_review_report(
            r["id"],"reviewer","需修改","证据 A：第3页表II单位不一致",
            checked_scope="全文8页与表II", unchecked_items="附录原始数据未重跑",
            depth_tags=["读了全文","复算过"],
        )
        with self.assertRaises(ValueError):
            core.publish_review(r["id"],verdict="通过",submission_ids=[sub["submission_id"]])
        core.publish_review(r["id"],verdict="需修改",submission_ids=[sub["submission_id"]])
        with self.assertRaises(ValueError):
            core.publish_review(r["id"],verdict="通过",submission_ids=[sub["submission_id"]])
        self.assertIn("证据 A",core.read_group_chat(self.pid)["messages"][-1]["body"])
        self.assertFalse(core.read_group_chat(self.new_review()["id"])["messages"])

    def test_room_boundaries(self):
        r=self.new_review()
        with self.assertRaises(ValueError):
            core.get_project("missing")
        with self.assertRaises(ValueError):
            core.post_message(self.pid,"user","reviewer","wrong","wrong")
        with self.assertRaises(ValueError):
            core.delegate_plan(self.pid,"codex","stage",[dict(owner="reviewer",title="wrong")])
        with self.assertRaises(ValueError):
            core.post_message(r["id"],"user","all","q","q",reply_to_id=321)
        with patch.dict(os.environ,STARHEAVEN_PROJECT=r["id"],STARHEAVEN_MEMBER="reviewer"):
            with self.assertRaises(ValueError):
                mcp._call_tool("read_group_chat",{"project_id":self.pid})
            self.assertEqual(len(mcp._call_tool("list_members",{})["members"]),1)

    def test_anchor_and_handoffs(self):
        core.delegate_plan(self.pid,"codex","阶段变化",[dict(owner="codex",title="分析")])
        self.assertEqual(core.get_project(self.pid)["anchor_goal"],"固定目标")
        self.dispatch.compact_and_reset_session(self.pid,"codex")
        self.assertTrue(core.goal_context(self.pid,"codex")["handoff"])
        self.assertFalse(core.goal_context(self.pid,"zcode")["handoff"])
        core.upsert_member({**core.get_member("codex"),"role_duty":"新职责"})
        self.assertFalse(core.goal_context(self.pid,"codex")["handoff"])

    def test_queue_and_reply(self):
        a,b = [core.post_message(self.pid,"user","codex",x,x)["message_id"] for x in ("任务一","任务二")]
        self.dispatch._poll_new_messages()
        core.post_message(self.pid,"codex","user","回复","仅答复第二条",reply_to_id=b)
        jobs=list(self.conn.execute("SELECT * FROM dispatch_jobs ORDER BY id"))
        self.assertEqual(len(jobs),2)
        with patch.object(d.AutoDispatcher,"refresh_probe"):
            d.AutoDispatcher()
        self.assertEqual(self.conn.execute("SELECT count(*) FROM dispatch_jobs WHERE status='queued'").fetchone()[0],2)
        self.assertTrue(core.claim_queued_job_atomic(jobs[0]["id"],"codex")["claimed"])
        self.assertEqual(core.claim_queued_job_atomic(jobs[1]["id"],"codex")["reason"],"member_busy")
        self.conn.execute("UPDATE dispatch_jobs SET status='succeeded' WHERE id=?", (jobs[0]["id"],))
        self.assertEqual(core.claim_queued_job_atomic(jobs[1]["id"],"codex")["reason"],"stale_skipped")

    def test_longest_mention(self):
        core.upsert_member(dict(id="antigravity-234",name="审核二号",room="review",engine="antigravity"))
        self.assertEqual(core.extract_inline_mentions("@antigravity-234 请核对"),["antigravity-234"])
        self.assertEqual(core.extract_inline_mentions("@Codex Go"),["codex_go"])

    def test_new_engines_offline_execution(self):
        for engine in ("codex_go","dsh"):
            m=core.upsert_member({**core.get_member(engine),"enabled":True})
            project=core.get_project(self.pid)
            seen=[]
            def fake(cmd,root,env,*args,stdin_text):
                seen.append(cmd)
                self.assertEqual(env["KAIRODEN_PROJECT"],self.pid)
                self.assertEqual(env["STARHEAVEN_PROJECT"],self.pid)
                self.assertEqual(env["KAIRODEN_MEMBER"],engine)
                self.assertEqual(env["STARHEAVEN_MEMBER"],engine)
                self.assertIn("固定目标",stdin_text)
                self.assertNotIn("--effort",cmd)
                self.assertEqual(cmd[-1],"-")
                out="报告" if engine=="dsh" else json.dumps({"type":"item.completed","item":{"type":"agent_message","text":"报告"}})
                return 0,out,"",False,False
            probe={"available":True,"path":"dummy"}
            value=("m","high",["-c",'model_provider="opencode-go"'] if engine=="codex_go" else "test")
            with patch.object(d,"discover_codex",return_value=probe), patch.object(engines,"dsh_probe",return_value=probe), patch.object(engines,"resolve",return_value=value),patch.object(self.dispatch,"_run_subprocess",side_effect=fake):
                jid=self.dispatch.manual_wake(self.pid,engine)["job_id"]
                self.dispatch._execute_job(engine,jid)
            self.assertEqual(len(seen),1)
            self.assertEqual(self.conn.execute("SELECT status FROM dispatch_jobs WHERE id=?",(jid,)).fetchone()[0],"succeeded")
            self.assertEqual(core.read_group_chat(self.pid)["messages"][-1]["body"],"报告")
            self.assertFalse(self.conn.execute("SELECT * FROM member_sessions WHERE member_id=?",(engine,)).fetchall())

    def test_anchor_change_cancels_only_its_queue(self):
        r=self.new_review()
        lead=self.dispatch.manual_wake(self.pid,"codex")["job_id"]
        reviewer=self.dispatch.manual_wake(r["id"],"reviewer")["job_id"]
        core.edit_project_mission(self.pid,"新阶段","codex","新目标")
        jobs=dict(self.conn.execute("select id,status from dispatch_jobs"))
        self.assertEqual(jobs[lead],"cancelled")
        self.assertEqual(jobs[reviewer],"queued")
        self.assertEqual(core.get_project(r["id"])["anchor_goal"],"固定目标")

    def test_confirm_once(self):
        q=core.ask_pi(self.pid,"codex","请验证",kind="captcha")["message_id"]
        core.resolve_question(self.pid,q,"好了")
        self.assertTrue(core.resolve_question(self.pid,q,"好了")["already_resolved"])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM messages WHERE reply_to_id=?",(q,)).fetchone()[0],1)

    def test_tab_and_captcha(self):
        core.set_member_tab("a","tab")
        with self.assertRaises(ValueError):
            core.set_member_tab("b","tab")
        with patch.object(mcp.bb,"snapshot",return_value={"human_kind":"captcha","url":"example"}),patch.object(mcp.bb,"click") as click:
            result=mcp._call_tool("browser_click",dict(project_id=self.pid,member_id="codex",target=1))
            self.assertTrue(result["needs_human"])
            click.assert_not_called()

    def test_go_config_reload_and_removed_model(self):
        (self.root/"config.toml").write_text('model="first"\n[model_providers.opencode-go]\nwire_api="responses"\n',encoding="utf8")
        p=self.root/"opencode-go-catalog.json"
        with patch.dict(os.environ,CODEX_HOME=str(self.root)):
            p.write_text('{"models":[{"slug":"first"}]}',encoding="utf8")
            self.assertEqual(engines.resolve(dict(engine="codex_go"))[0],"first")
            p.write_text('{"models":[{"slug":"second"}]}',encoding="utf8")
            self.assertEqual(engines.catalog("codex_go")["models"][0]["id"],"second")
            with self.assertRaises(ValueError):
                engines.resolve(dict(engine="codex_go",model="first"))

    def test_desktop_config(self):
        profile=self.root/"profiles/desktop"
        profile.mkdir(parents=True)
        config=profile/"cordis.patch.yml"
        config.write_text(
            "- id: llm-pi-ai\n  config:\n    providers:\n      sample:\n        apiKeyEnv: SAMPLE_KEY\n        models:\n          - id: model1\n            reasoningEfforts:\n              low: low\n              high: high\n          - id: model2\n- id: agent-default-model\n  config:\n    provider: sample\n    model: model1\n    reasoningEffort: high\n",
            encoding="utf8",
        )
        (self.root/".credentials.yaml").write_text("refs:\n  SAMPLE_KEY: dummy_placeholder\n", encoding="utf8")
        with patch.dict(os.environ, DSH_HOME=str(self.root)):
            cat, _ = engines.dsh_desktop()
            self.assertEqual(cat["warning"], "")
            self.assertEqual(cat["models"][0]["efforts"], ["low", "high"])
            model,effort,overlay=engines.resolve(dict(engine="dsh"))
            self.assertEqual(model,"sample/model1")
            self.assertIn('reasoningEffort: "high"',overlay)
            self.assertIn("- id: credentials\n  disabled: false\n", overlay)
            config.write_text(config.read_text(encoding="utf8").replace("model: model1","model: model2"), encoding="utf8")
            self.assertEqual(engines.resolve(dict(engine="dsh"))[0],"sample/model2")
            with self.assertRaises(ValueError):
                engines.resolve(dict(engine="dsh", model="sample/model1", effort="ultra"))

    def test_dsh_ndjson_parser(self):
        import stream_parser as sp
        evs, info = sp.parse_dsh_line('{"type":"session","sessionId":"session-abc123"}')
        self.assertEqual(info["session_id"], "session-abc123")
        self.assertTrue(evs)
        evs, info = sp.parse_dsh_line('{"type":"text","text":"在线"}')
        self.assertEqual(info["text"], "在线")
        evs, info = sp.parse_dsh_line('{"type":"status","phase":"step_end","usage":{"inputTokens":100,"outputTokens":5,"totalTokens":105}}')
        self.assertEqual(info["usage"]["total_tokens"], 105)
        evs, info = sp.parse_dsh_line('{"type":"final","sessionId":"session-abc123","reason":{"kind":"completed"},"text":"在线"}')
        self.assertEqual(info["final_text"], "在线")
        evs, info = sp.parse_dsh_line('{"type":"final","reason":{"kind":"error","error":{"message":"boom"}}}')
        self.assertEqual(info["error"], "boom")

    def test_playbook_critical_memory_and_archive(self):
        pb = core.list_playbook(include_archive=True)
        self.assertGreaterEqual(pb["stats"]["active_total"], 5)
        # Agent proposals must enter pending and MUST NOT pollute daily prompt
        prop = mcp._call_tool("propose_method", {
            "project_id": self.pid, "member_id": "codex", "track": "research",
            "title": "测试候选规则", "rule": "可迁移方法抽象", "when_to_question": "边界条件变化时重验",
        })
        self.assertEqual(prop["item"]["status"], "pending")
        self.assertNotIn("测试候选规则", core.playbook_prompt_block("research"))
        # PI approves -> enters active prompt with critical-thinking framing
        core.set_playbook_status(prop["item"]["id"], "active", "通过", "user")
        block = core.playbook_prompt_block("research")
        self.assertIn("测试候选规则", block)
        self.assertIn("非教条", block)
        self.assertIn("边界条件变化时重验", block)
        self.assertNotIn("独立审核与作者自评物理隔离", block)  # review-only card excluded from research prompt
        # Updating automatically archives previous version to playbook_history
        upd = core.upsert_playbook_item({
            "id": prop["item"]["id"], "track": "research", "title": "测试候选规则v2",
            "rule": "修订后方法", "when_to_question": "反例条件", "reason": "发现反例",
        }, actor="user")
        self.assertEqual(upd["item"]["version"], 2)
        hist = core.list_playbook(include_archive=True)["history"]
        self.assertTrue(any(h["item_id"] == prop["item"]["id"] and h["version"] == 1 for h in hist))
        # Archiving removes item from daily prompt
        core.set_playbook_status(prop["item"]["id"], "archived", "淘汰", "user")
        self.assertNotIn("测试候选规则v2", core.playbook_prompt_block("research"))

    def test_search_past_projects_blocks_parent_in_review(self):
        other = self.root / "other"
        other.mkdir()
        opid = core.create_project("其他课题", str(other), "other")["id"]
        core.record_decision(self.pid, "codex", "母项目内部决策", "秘密关键词ALPHA", "")
        core.record_decision(opid, "codex", "历史项目经验", "秘密关键词ALPHA 跨项目经验", "")
        r = self.new_review()
        with patch.dict(os.environ, STARHEAVEN_PROJECT=r["id"], STARHEAVEN_MEMBER="reviewer"):
            res = mcp._call_tool("search_past_projects", {"query": "秘密关键词ALPHA"})
        hit_pids = {h["project_id"] for h in res["hits"]}
        self.assertIn(opid, hit_pids)
        self.assertNotIn(self.pid, hit_pids)

    def test_review_create_optional_empty_brief_no_auto_wake(self):
        r = core.create_review(self.pid, "", "", "reviewer")
        self.assertTrue(r["parent_id"] == self.pid)
        self.dispatch._poll_new_messages()
        jobs = self.conn.execute("SELECT * FROM dispatch_jobs WHERE project_id=?", (r["id"],)).fetchall()
        self.assertEqual(len(jobs), 0)

    def test_inject_only_intended_recipient(self):
        job=self.dispatch.manual_wake(self.pid,"codex")["job_id"]
        core.claim_queued_job_atomic(job,"codex")
        for x in ("排队","插话"):
            msg=core.post_message(self.pid,"user","codex",x,x)
        self.conn.execute("UPDATE messages SET inject_targets=? WHERE id=?", ('["codex"]',msg["message_id"]))
        self.assertEqual([x["body"] for x in core.pop_mid_run_pi_updates(self.pid,"codex",job)],["插话"])
        self.assertFalse(core.pop_mid_run_pi_updates(self.pid,"codex",job))

    def test_qa01_qa02_sealed_review_override_and_clarify(self):
        r = self.new_review()
        sub = core.submit_review_report(
            r["id"], "reviewer", "需修改", "需要补充边界对照",
            checked_scope="第1-8页", unchecked_items="无遗漏", depth_tags=["读了全文"],
        )
        # Override with explicit reason succeeds and records verdict history
        core.publish_review(r["id"], verdict="通过", submission_ids=[sub["submission_id"]], override_reason="PI 确认该项留在下一轮")
        # QA-02: Once sealed, new user messages in old review room DO NOT wake reviewers
        core.post_message(r["id"], "user", "all", "新版本 R4", "请顺便看 R4")
        self.dispatch._poll_new_messages()
        jobs = self.conn.execute("SELECT * FROM dispatch_jobs WHERE project_id=?", (r["id"],)).fetchall()
        self.assertEqual(len(jobs), 0)
        # QA-01: Append clarification preserves history without deleting original
        core.clarify_review_verdict(r["id"], "需修改", "历史回传与大修报告冲突，追加更正")
        self.assertEqual(core.get_project(r["id"])["verdict"], "需修改")
        hist = core.list_review_submissions(r["id"])["verdict_history"]
        self.assertEqual([h["action"] for h in hist], ["clarify", "override"])

    def test_qa03_task_gates_and_fingerprint_drift(self):
        doc = self.root / "paper" / "draft.md"
        doc.write_text("v1 content", encoding="utf8")
        t_sub = core.upsert_task(self.pid, "专题核查", "antigravity", "todo", updated_by="codex")["task"]
        t_main = core.upsert_task(self.pid, "整稿交付", "codex", "in_progress", required_checks=[t_sub["id"]], updated_by="codex")["task"]
        # Non-owner / non-lead cannot mark done
        with self.assertRaises(ValueError):
            core.complete_task(self.pid, t_sub["id"], "zcode", "代标完成", "draft.md", target_status="done", notify="")
        # Missing artifact rejected
        with self.assertRaises(ValueError):
            core.complete_task(self.pid, t_sub["id"], "antigravity", "完成", "nonexistent.pdf", target_status="done", notify="")
        # Empty summary rejected for non-PI
        with self.assertRaises(ValueError):
            core.complete_task(self.pid, t_sub["id"], "antigravity", "", "draft.md", target_status="done", notify="")
        # Required check incomplete blocks main task from marking done
        with self.assertRaises(ValueError):
            core.complete_task(self.pid, t_main["id"], "codex", "整稿完成", "draft.md", target_status="done", notify="")
        # Complete sub-check properly -> main task can finish -> edit file -> drift detected!
        core.complete_task(self.pid, t_sub["id"], "antigravity", "核查完毕", "draft.md", target_status="done", notify="")
        core.complete_task(self.pid, t_main["id"], "codex", "整稿通过内部核查", "draft.md", target_status="done", notify="")
        tasks_clean = {t["id"]: t for t in core.list_tasks(self.pid)}
        self.assertFalse(tasks_clean[t_main["id"]]["artifact_drifted"])
        doc.write_text("v2 modified content after done!", encoding="utf8")
        tasks_after = {t["id"]: t for t in core.list_tasks(self.pid)}
        self.assertTrue(tasks_after[t_main["id"]]["artifact_drifted"])

    def test_qa04_qa06_blind_parallel_isolation_and_canary_wall(self):
        core.upsert_member(dict(id="rev2", name="审稿二号", room="review", engine="codex"))
        core.upsert_member(dict(id="rev3", name="审稿三号", room="review", engine="dsh"))
        r = core.create_review(self.pid, "", "三盲审 R6", reviewers=["reviewer", "rev2", "rev3"], review_mode="blind_parallel", round_label="R6")
        self.assertEqual(r["review_mode"], "blind_parallel")
        self.assertTrue(core.is_blind_active(r))
        # QA-06: Posting to all in blind_parallel dispatches ALL 3 reviewers in parallel!
        core.post_message(r["id"], "user", "all", "开始盲审", "请三人独立审核")
        self.dispatch._poll_new_messages()
        dispatched = sorted(x["member_id"] for x in self.conn.execute("SELECT member_id FROM dispatch_jobs WHERE project_id=?", (r["id"],)).fetchall())
        self.assertEqual(dispatched, ["rev2", "rev3", "reviewer"])
        # Plant 3 distinct canary tokens in unpublished blind reports & worklogs
        for rid, tok in (("reviewer", "CANARY_ONE_XYZ"), ("rev2", "CANARY_TWO_XYZ"), ("rev3", "CANARY_THREE_XYZ")):
            core.submit_review_report(r["id"], rid, "需修改", f"独立意见含 {tok}", checked_scope="全文", unchecked_items="无遗漏", depth_tags=["读了全文"])
            core.add_worklog(r["id"], rid, summary=f"个人日志 {tok}")
        # Reviewer A cannot see Reviewer B/C in chat, worklog, or search_past_projects!
        chat_r1 = json.dumps(core.read_group_chat(r["id"], viewer_id="reviewer"), ensure_ascii=False)
        self.assertIn("CANARY_ONE_XYZ", chat_r1)
        self.assertNotIn("CANARY_TWO_XYZ", chat_r1)
        self.assertNotIn("CANARY_THREE_XYZ", chat_r1)
        wl_r1 = json.dumps(core.list_worklog(r["id"], viewer_id="reviewer"), ensure_ascii=False)
        self.assertIn("CANARY_ONE_XYZ", wl_r1)
        self.assertNotIn("CANARY_TWO_XYZ", wl_r1)
        # Neither parent research authors NOR another review group can retrieve unpublished blind worklogs!
        with patch.dict(os.environ, STARHEAVEN_PROJECT=self.pid, STARHEAVEN_MEMBER="codex"):
            leak_author = mcp._call_tool("search_past_projects", {"query": "CANARY_ONE_XYZ"})
        self.assertEqual(leak_author["count"], 0)
        r_other = core.create_review(self.pid, "", "另一审核", reviewers=["reviewer"])
        with patch.dict(os.environ, STARHEAVEN_PROJECT=r_other["id"], STARHEAVEN_MEMBER="reviewer"):
            leak_sib = mcp._call_tool("search_past_projects", {"query": "CANARY_TWO_XYZ"})
        self.assertEqual(leak_sib["count"], 0)
        # PI reveals & merges all 3 reports cleanly!
        rev_sum = core.reveal_blind_review(r["id"])
        self.assertTrue(rev_sum["blind_revealed"])
        sub_ids = [s["id"] for s in rev_sum["submissions"]]
        self.assertEqual(len(sub_ids), 3)
        pub = core.publish_review(r["id"], verdict="需修改", submission_ids=sub_ids)
        self.assertEqual(pub["published_count"], 3)

    def test_qa07_qa08_qa12_recovery_fyi_and_pagination(self):
        # QA-08: "不用再回复" auto-sets intent='fyi' and wakes NOBODY
        m_fyi = core.post_message(self.pid, "user", "all", "收到", "好的知道了，不用再回复")
        self.assertEqual(m_fyi["intent"], "fyi")
        self.dispatch._poll_new_messages()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM dispatch_jobs WHERE trigger_msg_id=?", (m_fyi["message_id"],)).fetchone()[0], 0)
        # QA-07: Restart snapshots interrupted jobs into recovery_items instead of silently losing them
        j1 = self.dispatch.manual_wake(self.pid, "codex")["job_id"]
        self.dispatch._watcher_thread = None
        with patch.object(self.dispatch, "_watch_loop"):
            self.dispatch.start()
        recovs = core.list_recovery_items(self.pid, status="pending")
        self.assertTrue(any(x["job_id"] == j1 for x in recovs))
        resumed = self.dispatch.resume_recovery_item(recovs[0]["id"])
        self.assertGreater(resumed["job_id"], j1)
        # QA-12: Pagination & historical search reach message #1 even with 160+ messages
        first_id = core.post_message(self.pid, "user", "codex", "最早标记", "UNIQUE_FIRST_MARKER_88", intent="fyi", skip_sync=True)["message_id"]
        for i in range(155):
            core.post_message(self.pid, "user", "codex", f"m{i}", f"bulk {i}", intent="fyi", skip_sync=True)
        latest_page = core.read_group_chat(self.pid, limit=50)
        self.assertTrue(latest_page["has_more"])
        self.assertGreater(latest_page["total_count"], 155)
        older_page = core.read_group_chat(self.pid, limit=150, before_id=latest_page["oldest_id"])
        self.assertTrue(any(m["id"] == first_id for m in older_page["messages"]))
        hit = core.search_group_chat(self.pid, query=f"#{first_id}")
        self.assertEqual([m["id"] for m in hit["messages"]], [first_id])
        hit_kw = core.search_group_chat(self.pid, query="UNIQUE_FIRST_MARKER_88")
        self.assertEqual([m["id"] for m in hit_kw["messages"]], [first_id])

    def test_qa10_qa16_full_file_search_and_manuscript_citations(self):
        import server as srv
        r6 = self.root / "paper" / "SCI综述_测试" / "R6_TEMC_13页"
        r6.mkdir(parents=True)
        (r6 / "main.pdf").write_bytes(b"%PDF-1.4 dummy")
        (r6 / "R6_LaTeX.zip").write_bytes(b"PK\x03\x04dummy")
        (r6 / "references.csv").write_text("Citation,BibTeX key,DOI,WoS accession,Public cluster ID,Additional IEEE batch and row,DOI linkage\n[1],yao2022,10.1109/TEMC.2022.1,,,,exact\n", encoding="utf8")
        (r6 / "evidence.csv").write_text("Citation,Key,Evidence,Band,Geometry and conditions,Polarization or probe,Observable,Source location,Restriction\n[1],yao2022,实验,1-6 GHz,空载,垂直,E-field,Fig.3,仅空载\n", encoding="utf8")
        proj = core.get_project(self.pid)
        files = srv._list_project_files(proj, "R6")
        paths = [f["path"] for f in files]
        self.assertTrue(any(p.endswith("R6_TEMC_13页/main.pdf") for p in paths))
        self.assertTrue(any(p.endswith("R6_TEMC_13页/R6_LaTeX.zip") for p in paths))
        deliv = srv._build_deliverables_summary(proj)
        self.assertEqual(deliv["latest"]["version"], "R6")
        self.assertEqual(deliv["latest"]["references_count"], 1)
        self.assertEqual(deliv["latest"]["evidence_count"], 1)
        ms = srv._load_manuscript_citations(proj)
        self.assertEqual(len(ms["citations"]), 1)
        self.assertEqual(ms["citations"][0]["case_count"], 1)

    def test_v80_steward_3tier_memory_survives_engine_switch(self):
        import steward as st
        core.set_platform_config({"steward_compact_threshold": 6, "steward_keep_recent": 2})
        captured_prompts = []
        engines = iter([
            "api:deepseek-chat",
            "dsh:opencode-go/deepseek-v4.1-flash",
            "dsh:opencode-go/deepseek-v4.1-flash",
            "api:deepseek-reasoner",  # used by auto-compaction
            "api:deepseek-reasoner",  # turn 4 after compaction & engine switch
        ])

        def fake_llm(messages, cfg):
            captured_prompts.append(messages)
            eng = next(engines, "api:deepseek-chat")
            if "记忆压缩器" in messages[0]["content"]:
                return json.dumps({
                    "summary": "PI 明确偏好审批方法论时优先合并同类项并保持精炼，且讨论了 R6 审稿进度。",
                    "key_facts": ["PI 偏好合并同类方法论", "当前关注 R6 整稿"],
                    "durable_memories": [{
                        "scope": "global",
                        "category": "pi_pref",
                        "title": "审批优先合并同类方法论",
                        "content": "PI 希望方法论库保持精炼，遇到与现行规则重叠的新提议优先建议合并入旧条。",
                        "boundary": "仅当新提议与旧规则核心边界明显不同时才单列",
                    }],
                }, ensure_ascii=False), eng
            return f"收到，已按 {eng} 回答。", eng

        prev_hook = st._TEST_LLM_FN
        st._TEST_LLM_FN = fake_llm
        try:
            r1 = st.ask_steward(self.pid, "我偏好审批方法论时尽量合并重叠条款")
            self.assertEqual(r1["engine_used"], "api:deepseek-chat")
            r2 = st.ask_steward(self.pid, "顺便记住现在重点是 R6")
            self.assertEqual(r2["engine_used"], "dsh:opencode-go/deepseek-v4.1-flash")
            # Turn 2 MUST receive Turn 1 from api:deepseek-chat even though engine switched to DSH!
            flat_t2 = "\n".join(m["content"] for m in captured_prompts[-1])
            self.assertIn("偏好审批方法论时尽量合并重叠条款", flat_t2)
            # Turn 3 hits threshold (6 turns) -> triggers rolling compaction & Tier-3 promotion!
            r3 = st.ask_steward(self.pid, "帮我看看今天有什么进展")
            self.assertTrue(r3["compacted"])
            self.assertGreaterEqual(r3["memory_stats"]["compaction_count"], 1)
            self.assertGreaterEqual(r3["memory_stats"]["active_memories"], 1)
            # Turn 4 switches back to api:deepseek-reasoner -> MUST receive Tier-3 memory + Tier-2 compaction + Tier-1 recent turns!
            r4 = st.ask_steward(self.pid, "再提醒我一下我的审批习惯")
            self.assertEqual(r4["engine_used"], "api:deepseek-reasoner")
            flat_t4 = "\n".join(m["content"] for m in captured_prompts[-1])
            self.assertIn("审批优先合并同类方法论", flat_t4)
            self.assertIn("早期对话滚动压缩摘要", flat_t4)
            self.assertIn("帮我看看今天有什么进展", flat_t4)
            # Raw historical messages are preserved (marked compacted_into_id > 0, never deleted)
            all_msgs = core.list_steward_messages(self.pid, limit=50, only_uncompacted=False)
            self.assertEqual(len(all_msgs), 8)
            self.assertTrue(any(m["compacted_into_id"] > 0 for m in all_msgs))
        finally:
            st._TEST_LLM_FN = prev_hook

    def test_v80_steward_playbook_merge_and_graded_approval(self):
        import steward as st
        pb_before = core.list_playbook(include_archive=False)["items"]
        tgt = next(x for x in pb_before if x["status"] == "active")
        src = core.upsert_playbook_item({
            "track": tgt["track"],
            "title": "按观测通道分层核对加载证据",
            "rule": "端口功率代理、空间场强与受试设备失效三类证据不可混用同一 dB 指标互推。",
            "when_to_question": "若研究对象本身是端口代理且证明线性一致可例外。",
            "tags": "加载,证据",
        }, actor="dsh")["item"]
        self.assertEqual(src["status"], "pending")

        def fake_llm(messages, cfg):
            reply = (
                "**一句话说人话**：这条防止拿端口功率当成设备失效。\n\n"
                "```steward_actions\n"
                + json.dumps([{
                    "action_type": "playbook_merge",
                    "title": f"合并 #{src['id']} 进现行 #{tgt['id']}",
                    "reason": "避免同类边界规则重复占用日常预算",
                    "payload": {
                        "target_id": tgt["id"],
                        "source_id": src["id"],
                        "title": f"{tgt['title']}（含观测通道分层）",
                        "rule": tgt["rule"][:180] + "；且须区分端口代理、场测量与设备失效三类观测通道。",
                        "when_to_question": "若研究目标本身限定单一代理模型且线性成立时可放宽。",
                    },
                }], ensure_ascii=False)
                + "\n```"
            )
            return reply, "api:deepseek-chat"

        prev_hook = st._TEST_LLM_FN
        st._TEST_LLM_FN = fake_llm
        try:
            res = st.ask_steward(self.pid, f"解释 #{src['id']}", context_kind="playbook", context_ref=str(src["id"]))
            self.assertNotIn("steward_actions", res["assistant_message"]["content"])
            self.assertEqual(len(res["proposals"]), 1)
            prop = res["proposals"][0]
            self.assertEqual(prop["status"], "pending")
            self.assertIn(tgt["title"], prop["before_preview"])
            # Before PI approves, playbook MUST remain untouched!
            mid_items = {x["id"]: x for x in core.list_playbook(include_archive=True)["items"]}
            self.assertEqual(mid_items[src["id"]]["status"], "pending")
            self.assertEqual(mid_items[tgt["id"]]["version"], tgt["version"])
            # PI approves graded proposal -> atomic merge!
            ap = st.execute_proposal(prop["id"], "approve")
            self.assertEqual(ap["proposal"]["status"], "applied")
            after_pb = core.list_playbook(include_archive=True)
            after_map = {x["id"]: x for x in after_pb["items"]}
            self.assertEqual(after_map[src["id"]]["status"], "archived")
            self.assertEqual(after_map[tgt["id"]]["version"], tgt["version"] + 1)
            self.assertIn("观测通道分层", after_map[tgt["id"]]["title"])
            self.assertTrue(any(h["item_id"] == tgt["id"] for h in after_pb["history"]))
        finally:
            st._TEST_LLM_FN = prev_hook

    def test_v80_steward_proposal_safety_guards(self):
        import steward as st
        # 1. chat_draft NEVER posts to group chat automatically
        before_msgs = core.read_group_chat(self.pid, limit=50)["total_count"]
        p_draft = core.create_steward_proposal(
            self.pid, "chat_draft", "草拟群聊指令",
            payload={"recipients": ["codex"], "body": "请核对 R6 第 10 页表格"},
        )
        r_draft = st.execute_proposal(p_draft["id"], "approve")
        self.assertEqual(r_draft["draft"]["body"], "请核对 R6 第 10 页表格")
        self.assertEqual(core.read_group_chat(self.pid, limit=50)["total_count"], before_msgs)

        # 2. dismiss leaves state untouched
        p_dis = core.create_steward_proposal(self.pid, "mission_update", "改阶段", payload={"project_id": self.pid, "version_label": "R99"})
        st.execute_proposal(p_dis["id"], "dismiss")
        self.assertNotEqual(core.get_project(self.pid).get("version_label"), "R99")

        # 3. member_remind is BLOCKED on sealed review rooms!
        rev = core.create_review(self.pid, "", "封存审核", reviewers=["reviewer"])
        core.submit_review_report(rev["id"], "reviewer", "需修改", "问题详述", checked_scope="全文", unchecked_items="无", depth_tags=["读了全文"])
        sub_id = core.list_review_submissions(rev["id"], viewer_id="user")["submissions"][0]["id"]
        core.publish_review(rev["id"], verdict="需修改", submission_ids=[sub_id])
        p_rem = core.create_steward_proposal(
            rev["id"], "member_remind", "提醒已封存审稿人",
            payload={"project_id": rev["id"], "member_id": "reviewer", "body": "补交一下"},
        )
        with self.assertRaisesRegex(ValueError, "封存"):
            st.execute_proposal(p_rem["id"], "approve")

        # 4. lock_release unlocks stale lock safely
        core.lock_path(self.pid, "codex", "paper/test.md", "写稿")
        p_lk = core.create_steward_proposal(self.pid, "lock_release", "解锁", payload={"project_id": self.pid, "rel_path": "paper/test.md"})
        st.execute_proposal(p_lk["id"], "approve")
        self.assertEqual(core.list_locks(self.pid), [])

    def test_v80_steward_deterministic_audit_and_secret_redaction(self):
        import steward as st
        # Plant 4 audit issues: pending playbook, blocked task, stale lock, review anchor drift
        core.upsert_playbook_item({"track": "research", "title": "重复测试规则", "rule": "按双键核对 DOI 与题名去重", "tags": "DOI"}, actor="dsh")
        core.upsert_task(self.pid, "等待 PI 提供暗室参数", "user", status="blocked", updated_by="codex")
        core.lock_path(self.pid, "codex", "Step1/notes.md", "编辑")
        rev = core.create_review(self.pid, "", "目标漂移测试", reviewers=["reviewer"])
        core.edit_project_mission(self.pid, "新阶段", anchor="全新长期目标 A")
        audit = st.run_project_audit(self.pid, dispatch_snapshot={"member_states": {"codex": {"state": "idle"}}})
        cats = {it["category"] for it in audit["items"]}
        self.assertIn("记忆审批", cats)
        self.assertIn("任务阻塞", cats)
        self.assertIn("文件锁", cats)
        self.assertIn("审核对齐", cats)

        # Secret redaction check: raw API key must NEVER appear in public config or steward state
        secret = "sk-super-secret-99887766"
        st.update_steward_config({"api_key": secret, "mode": "auto"})
        pub = st.get_steward_config_public()
        self.assertTrue(pub["has_api_key"])
        self.assertNotIn(secret, json.dumps(pub, ensure_ascii=False))
        full_st = st.get_steward_state(self.pid)
        self.assertNotIn(secret, json.dumps(full_st, ensure_ascii=False))
        st.update_steward_config({"clear_api_key": True})
        self.assertFalse(st.get_steward_config_public()["has_api_key"])

    def test_v80_steward_dual_mode_fallback_and_disable(self):
        import steward as st
        st.update_steward_config({"enabled": True, "mode": "auto", "api_key": "sk-dummy-12345678"})
        with patch.object(st, "_call_openai_compat", side_effect=RuntimeError("模拟直连超时")), \
             patch.object(st, "_call_dsh_readonly", return_value=("本机兜底回复", "dsh:deepseek/deepseek-flash")), \
             patch.object(st, "get_steward_config_public", return_value={
                 "enabled": True, "mode": "auto", "api_base": "https://api.deepseek.com/v1",
                 "api_model": "deepseek-chat", "dsh_available": True, "effective_dsh_model": "deepseek/deepseek-flash",
                 "dsh_warning": "",
             }):
            txt, eng, fb = st.call_steward_llm([{"role": "user", "content": "hi"}])
            self.assertEqual(txt, "本机兜底回复")
            self.assertEqual(eng, "dsh:deepseek/deepseek-flash")
            self.assertIn("无缝切至本机 DSH", fb)
        st.update_steward_config({"enabled": False, "clear_api_key": True})
        with self.assertRaisesRegex(RuntimeError, "已关闭"):
            st.call_steward_llm([{"role": "user", "content": "hi"}])

    def test_v081_no_personal_hardcodes_or_secrets(self):
        import re as _re
        plat = Path(__file__).resolve().parent
        checked = 0
        forbidden = (
            "16438", "EMC_可编程", "上海大学", "Shanghai University",
            "SCI综述", "暗室", "R6_TEMC", "R5_TEMC", "Yao2022",
            "测试反馈报告", "PI 提了", "用户原始需求", "作者自己",
        )
        targets = [
            *plat.glob("*.py"),
            *plat.glob("*.md"),
            plat / "ISSUES_AND_VERSIONS.json",
            *(plat / "web").glob("*"),
        ]
        for p in targets:
            if p.name in ("migrate_emc.py", "test_platform.py") or not p.is_file():
                continue
            txt = p.read_text(encoding="utf-8", errors="replace")
            checked += 1
            for tok in forbidden:
                self.assertNotIn(tok, txt, f"非通用/个人内容 '{tok}' 残留于 {p.name}")
            self.assertIsNone(_re.search(r"sk-[A-Za-z0-9]{20,}", txt), f"疑似密钥残留于 {p.name}")
        self.assertGreaterEqual(checked, 15)

    def test_v081_custom_engine_paths_and_opencode_discovery(self):
        import dispatcher as disp
        import local_engines as local
        fake_oc = self.root / "fake_opencode.bat"
        fake_dsh = self.root / "fake_dsh.cmd"
        for fp in (fake_oc, fake_dsh):
            fp.write_text("@echo 1.2.3\n", encoding="utf-8")
        core.set_platform_config({"engine_paths": {"opencode": str(fake_oc), "dsh": str(fake_dsh)}})
        with patch.object(disp, "_probe_version", return_value="1.2.3"):
            oc = disp.discover_opencode()
            self.assertTrue(oc["available"])
            self.assertEqual(Path(oc["path"]).resolve(), fake_oc.resolve())
        dp = local.dsh_probe(disp._custom_engine_bin("dsh"))
        self.assertTrue(dp["available"])
        self.assertEqual(Path(dp["path"]).resolve(), fake_dsh.resolve())
        # Verify opencode is valid while claude/Anthropic engine is strictly excluded
        m_oc = core.upsert_member({"id": "oc-1", "name": "OpenCode", "engine": "opencode", "is_new": True})
        self.assertEqual(m_oc["engine"], "opencode")
        self.assertNotIn("claude", core.VALID_ENGINES)

    def test_v081_opencode_stream_parser(self):
        import stream_parser as sp
        evs_o, info_o = sp.parse_opencode_line(json.dumps({
            "type": "text", "sessionID": "oc-sess-42", "part": {"type": "text", "text": "OpenCode 结论完成"}
        }))
        self.assertEqual(info_o["session_id"], "oc-sess-42")
        self.assertEqual(info_o["text"], "OpenCode 结论完成")
        self.assertEqual(evs_o[0]["kind"], "narration")
        _, info_ou = sp.parse_opencode_line(json.dumps({
            "type": "step_finish", "part": {"tokens": {"input": 1200, "output": 300, "cache": {"read": 500}}}
        }))
        self.assertEqual(info_ou["usage"]["input_tokens"], 1200)
        self.assertEqual(info_ou["usage"]["cached_tokens"], 500)

    def test_v081_updater_semver_repo_parse_and_dirty_guard(self):
        import updater as upd
        self.assertEqual(upd.parse_semver("v0.8.1.0"), (0, 8, 1, 0, 1, 0, 0))
        self.assertTrue(upd.parse_semver("v0.8.2.0") > upd.parse_semver("0.8.1.0"))
        self.assertTrue(upd.parse_semver("v1.0.0") > upd.parse_semver("0.9.9.9"))
        # Pre-release / Early Access ordering: 0.8.1.1 < 0.8.2.0-beta.1 < 0.8.2.0-beta.2 < 0.8.2.0-rc.1 < 0.8.2.0
        self.assertTrue(upd.is_prerelease("v0.8.2.0-beta.1"))
        self.assertFalse(upd.is_prerelease("v0.8.2.0"))
        self.assertTrue(upd.parse_semver("0.8.1.1") < upd.parse_semver("0.8.2.0-beta.1"))
        self.assertTrue(upd.parse_semver("0.8.2.0-beta.1") < upd.parse_semver("0.8.2.0-beta.2"))
        self.assertTrue(upd.parse_semver("0.8.2.0-beta.2") < upd.parse_semver("0.8.2.0-rc.1"))
        self.assertTrue(upd.parse_semver("0.8.2.0-rc.1") < upd.parse_semver("0.8.2.0"))
        self.assertEqual(upd.parse_github_repo("https://github.com/alice/kairoden-lab.git"), "alice/kairoden-lab")
        self.assertEqual(upd.parse_github_repo("git@github.com:alice/kairoden-lab.git"), "alice/kairoden-lab")
        self.assertEqual(upd.parse_github_repo("alice/kairoden-lab"), "alice/kairoden-lab")

        with patch.object(upd, "_github_get_json", return_value={"tag_name": "v0.8.2.0", "body": "新增功能", "html_url": "https://github.com/a/b/releases/v0.8.2.0"}), \
             patch.object(upd, "get_local_git_info", return_value={"git_installed": True, "is_git_repo": True, "remote_url": "https://github.com/a/b.git", "dirty": False, "effective_repo": "a/b"}):
            res = upd.check_for_updates("0.8.1.0", repo="a/b")
            self.assertTrue(res["ok"])
            self.assertTrue(res["has_update"])
            self.assertEqual(res["latest_version"], "0.8.2.0")
            self.assertTrue(res["can_git_update"])

        with patch.object(upd, "get_local_git_info", return_value={"git_installed": True, "is_git_repo": True, "remote_url": "https://github.com/a/b.git", "dirty": True, "commit": "abc1234"}):
            with self.assertRaisesRegex(ValueError, "未提交"):
                upd.apply_git_update()

        # Verify HTTP 403 rate-limit automatically falls back to `git ls-remote --tags --heads`
        # AND respects stable vs beta (Early Access) channel filtering!
        import urllib.error as _ue
        fake_ls_remote = (
            "1111111111111111111111111111111111111111\trefs/heads/main\n"
            "2222222222222222222222222222222222222222\trefs/tags/v0.8.1.1\n"
            "3333333333333333333333333333333333333333\trefs/tags/v0.8.2.0-beta.1\n"
        )
        err_403 = _ue.HTTPError("https://api.github.com/repos/a/b/releases/latest", 403, "rate limit", None, None)
        with patch.object(upd, "_github_get_json", side_effect=err_403), \
             patch.object(upd, "_run_git", return_value=(0, fake_ls_remote, "")), \
             patch.object(upd, "get_local_git_info", return_value={"git_installed": True, "is_git_repo": True, "branch": "main", "commit": "1111111", "remote_url": "https://github.com/a/b.git", "dirty": False, "effective_repo": "a/b"}):
            fb_beta = upd.check_for_updates("0.8.1.1", repo="a/b", channel="beta")
            self.assertTrue(fb_beta["ok"])
            self.assertTrue(fb_beta["has_update"])
            self.assertTrue(fb_beta["latest_is_prerelease"])
            self.assertEqual(fb_beta["source"], "git-ls-remote")
            self.assertEqual(fb_beta["latest_version"], "0.8.2.0-beta.1")
            fb_stable = upd.check_for_updates("0.8.1.1", repo="a/b", channel="stable")
            self.assertTrue(fb_stable["ok"])
            self.assertFalse(fb_stable["has_update"])
            self.assertEqual(fb_stable["latest_version"], "0.8.1.1")

    def test_v081_changelog_json_consistency(self):
        import server as srv
        d = json.loads((Path(__file__).resolve().parent / "ISSUES_AND_VERSIONS.json").read_text(encoding="utf-8"))
        self.assertEqual(d["current_version"], srv.PLATFORM_VERSION)
        s = d["issue_stats"]
        self.assertEqual(sum(c["count"] for c in s["by_category"]), s["total_issues"])
        self.assertEqual(sum(c["resolved"] for c in s["by_category"]), s["resolved_issues"])
        self.assertEqual(s["total_issues"] - s["resolved_issues"], s["open_issues"])

    def test_v082_i18n_assets_and_steward_english_mode(self):
        plat = Path(__file__).resolve().parent
        i18n_js = (plat / "web" / "i18n.js").read_text(encoding="utf-8")
        self.assertIn("KairodenI18n", i18n_js)
        self.assertIn("kairoden-lang", i18n_js)
        self.assertIn("translateNodeText", i18n_js)
        self.assertIn('attributeFilter: ["title", "placeholder"]', i18n_js)
        idx_html = (plat / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="langBtn"', idx_html)
        self.assertIn("/static/i18n.js", idx_html)
        self.assertTrue((plat / "CHANGELOG.en.md").is_file())

        import steward as st
        seen_sys = []
        prev_hook = st._TEST_LLM_FN
        def fake_llm(messages, cfg):
            seen_sys.append(messages[0]["content"])
            return "All clear.", "api:test"
        st._TEST_LLM_FN = fake_llm
        try:
            st.ask_steward(self.pid, "Quick status check", lang="en")
            self.assertIn("natural, clear English", seen_sys[-1])
        finally:
            st._TEST_LLM_FN = prev_hook

    def test_v082_home_dir_separation(self):
        fake_plat = self.root / "app_code"
        fake_plat.mkdir()
        custom_home = self.root / "my_user_data"
        # 1) Explicit KAIRODEN_HOME wins over everything
        with patch.dict(os.environ, {"KAIRODEN_HOME": str(custom_home)}, clear=False):
            h, src = core.resolve_home_dir(fake_plat)
            self.assertEqual(h, custom_home.resolve())
            self.assertEqual(src, "env")
        # 2) Fresh install with no env and no local data falls back to OS standard dir
        clean_env = {k: v for k, v in os.environ.items() if k not in ("KAIRODEN_HOME", "STARHEAVEN_HOME")}
        with patch.dict(os.environ, clean_env, clear=True):
            h_os, src_os = core.resolve_home_dir(fake_plat)
            self.assertEqual(src_os, "os-default")
            self.assertNotEqual(h_os, fake_plat.resolve())
            self.assertIn("kairoden", h_os.name.lower())
        # 3) Existing local DB or browser_profile triggers zero-migration portable mode
        (fake_plat / "data").mkdir()
        (fake_plat / "data" / "kairoden.db").write_bytes(b"")
        with patch.dict(os.environ, clean_env, clear=True):
            h_port, src_port = core.resolve_home_dir(fake_plat)
            self.assertEqual(h_port, fake_plat.resolve())
            self.assertEqual(src_port, "portable")
        info = core.get_storage_info()
        for k in ("mode", "platform_dir", "home_dir", "data_dir", "db_path", "browser_profile_dir"):
            self.assertIn(k, info)

    def test_v082_plugin_host_registry_and_mcp_proxy(self):
        import plugins as plug
        pdir = self.root / "mock_plugin"
        pdir.mkdir()
        (pdir / "echo_mcp.py").write_text(
            "import json, sys\n"
            "for ln in sys.stdin:\n"
            "    r=json.loads(ln); m=r.get('method'); rid=r.get('id')\n"
            "    if m=='initialize': out={'jsonrpc':'2.0','id':rid,'result':{'protocolVersion':'2025-11-25','capabilities':{'tools':{}}}}\n"
            "    elif m=='tools/list': out={'jsonrpc':'2.0','id':rid,'result':{'tools':[{'name':'mock_echo','description':'echo','inputSchema':{'type':'object'}}]}}\n"
            "    elif m=='tools/call': out={'jsonrpc':'2.0','id':rid,'result':{'content':[{'type':'text','text':json.dumps({'ok':True,'got':r['params'].get('arguments')})}]}}\n"
            "    else: continue\n"
            "    sys.stdout.write(json.dumps(out)+'\\n'); sys.stdout.flush()\n",
            encoding="utf-8",
        )
        (pdir / "kairoden_plugin.json").write_text(json.dumps({
            "id": "mock-echo", "name": "Mock Echo", "version": "1.0.0",
            "mcp_command": ["python", "-u", "echo_mcp.py"],
            "tools": ["mock_echo"],
        }), encoding="utf-8")
        try:
            reg = plug.register_plugin(str(pdir), enabled=True)
            self.assertEqual(reg["id"], "mock-echo")
            self.assertTrue(reg["enabled"])
            tools = plug.list_enabled_mcp_tools()
            self.assertTrue(any(t["name"] == "mock_echo" for t in tools))
            handled, res = plug.call_plugin_tool("mock_echo", {"x": 42})
            self.assertTrue(handled)
            self.assertEqual(res["got"], {"x": 42})
            plug.set_plugin_enabled("mock-echo", False)
            self.assertEqual(plug.list_enabled_mcp_tools(), [])
            plug.remove_plugin("mock-echo")
            self.assertEqual(plug.list_plugins(include_health=False), [])
        finally:
            plug.shutdown_all()

    def test_v082_beta4_kl01_kl02_kl03_kl05_guards(self):
        import updater as upd
        import plugins as plug

        # KL-01: refuse update without plan, or when stable plan targets a prerelease
        with self.assertRaises(ValueError):
            upd.apply_git_update(platform_dir=self.root, plan=None, channel="stable")
        with patch.object(upd, "get_local_git_info", return_value={
            "git_installed": True, "is_git_repo": True, "branch": "main",
            "commit": "aaaaaaa", "commit_full": "a" * 40, "dirty": False,
            "remote_url": "https://github.com/a/b.git", "detected_repo": "a/b",
            "configured_repo": "a/b", "effective_repo": "a/b",
        }):
            with self.assertRaises(ValueError):
                upd.apply_git_update(
                    platform_dir=self.root,
                    plan={"has_update": True, "channel": "stable", "repo": "a/b",
                          "target_tag": "v0.8.2.0-beta.4", "target_version": "0.8.2.0-beta.4",
                          "target_is_prerelease": True},
                    channel="stable",
                )
            with self.assertRaises(ValueError):
                upd.apply_git_update(platform_dir=self.root, plan={"has_update": True, "channel": "beta", "repo": "a/b", "target_tag": "v0.8.2.0-beta.4"}, channel="beta", active_jobs=1)

        # KL-02 + KL-03: disabled plugin blocks UI, manifest drift blocks start, hung RPC times out cleanly
        pdir = self.root / "hung_plugin"
        pdir.mkdir()
        (pdir / "hang_mcp.py").write_text(
            "import json, sys, time\n"
            "for ln in sys.stdin:\n"
            "    r=json.loads(ln); m=r.get('method'); rid=r.get('id')\n"
            "    if m=='initialize': sys.stdout.write(json.dumps({'jsonrpc':'2.0','id':rid,'result':{'protocolVersion':'2025-11-25','capabilities':{'tools':{}}}})+'\\n'); sys.stdout.flush()\n"
            "    elif m=='tools/list': sys.stdout.write(json.dumps({'jsonrpc':'2.0','id':rid,'result':{'tools':[{'name':'hang_op','description':'h','inputSchema':{'type':'object'}}]}})+'\\n'); sys.stdout.flush()\n"
            "    elif m=='tools/call': time.sleep(5)\n",
            encoding="utf-8",
        )
        manifest_path = pdir / "kairoden_plugin.json"
        manifest_path.write_text(json.dumps({
            "id": "hung-test", "name": "Hung Test", "version": "1.0.0",
            "rpc_timeout_sec": 2.0,
            "mcp_command": ["python", "-u", "hang_mcp.py"],
            "ui_command": ["python", "-c", "pass"],
            "tools": ["hang_op"],
        }), encoding="utf-8")
        try:
            plug.register_plugin(str(pdir), enabled=True)
            with self.assertRaises(RuntimeError):
                plug.call_plugin_tool("hang_op", {})
            info = next(x for x in plug.list_plugins(include_health=False) if x["id"] == "hung-test")
            self.assertIn("timed out", info["last_error"])

            # Disable blocks UI launch
            plug.set_plugin_enabled("hung-test", False)
            with self.assertRaises(ValueError):
                plug.start_plugin_ui("hung-test")

            # Modify manifest -> manifest_changed requires explicit confirmation
            mf_obj = json.loads(manifest_path.read_text(encoding="utf-8"))
            mf_obj["version"] = "1.0.1"
            manifest_path.write_text(json.dumps(mf_obj), encoding="utf-8")
            with self.assertRaises(ValueError):
                plug.set_plugin_enabled("hung-test", True, confirm_changes=False)
            enabled_ok = plug.set_plugin_enabled("hung-test", True, confirm_changes=True)
            self.assertTrue(enabled_ok["enabled"])
            self.assertFalse(enabled_ok["manifest_changed"])
            plug.remove_plugin("hung-test")
        finally:
            plug.shutdown_all()

        # KL-05: non-destructive legacy_unverified_verdict marker on review room with verdict='通过' and 0 submissions
        p_main = core.list_projects()[0]["id"]
        legacy_id = f"{p_main}_legacy_rev"
        conn = core.get_conn()
        try:
            parent_row = core.get_project(p_main)
            conn.execute(
                "INSERT INTO projects(id,name,root_path,parent_id,verdict,created_at,updated_at) VALUES (?,?,?,?,?,?,?)",
                (legacy_id, "Legacy Review", parent_row["root_path"], p_main, "通过", core.now_iso(), core.now_iso()),
            )
            conn.commit()
        finally:
            conn.close()
        rsum = core.list_review_submissions(legacy_id, viewer_id="user")
        self.assertTrue(rsum["legacy_unverified_verdict"])
        self.assertEqual(core.get_project(legacy_id)["verdict"], "通过")

    def test_v082_beta5_steward_routing_supersede_and_review_dispatch(self):
        import steward as st
        p_main = core.list_projects()[0]["id"]
        core.edit_project_mission(p_main, mission="Test mission", anchor="Verify end-to-end review dispatch and routing")
        # Create a reviewer member enabled in review room
        core.upsert_member({"id": "rev-alpha", "name": "审稿甲", "engine": "codex", "room": "review", "enabled": True, "is_new": True})
        # Create a sealed review round (simulates real Proposal #4 scenario!)
        sealed_id = f"{p_main}_sealed_rev"
        conn = core.get_conn()
        try:
            parent_row = core.get_project(p_main)
            conn.execute(
                "INSERT INTO projects(id,name,root_path,parent_id,verdict,created_at,updated_at) VALUES (?,?,?,?,?,?,?)",
                (sealed_id, "Old Sealed Review", parent_row["root_path"], p_main, "通过", core.now_iso(), core.now_iso()),
            )
            conn.commit()
        finally:
            conn.close()

        # ST-01: Asking Steward while viewing sealed review room must route member_remind to root research group
        props = st._enrich_and_store_proposals(
            sealed_id, 0,
            [{"action_type": "member_remind", "title": "Remind Codex", "reason": "task blocked",
              "payload": {"member_id": "codex", "body": "Please prepare template", "project_id": sealed_id}}],
            context_kind="task",
        )
        self.assertEqual(len(props), 1)
        self.assertEqual(props[0]["payload"]["project_id"], p_main)
        self.assertEqual(props[0]["payload"]["_meta"]["target_label"], "科研群")
        res = st.execute_proposal(props[0]["id"], decision="approve")
        self.assertEqual(res["proposal"]["status"], "applied")
        self.assertIn("科研群", res["proposal"]["result_note"])

        # ST-01: Legacy failed sealed-room reminder can retry straight into research group
        legacy_fail = core.create_steward_proposal(
            project_id=sealed_id, action_type="member_remind", title="Old failed remind",
            payload={"member_id": "codex", "body": "Retry me", "project_id": sealed_id},
        )
        core.resolve_steward_proposal(legacy_fail["id"], "failed", "已封存")
        retried = st.execute_proposal(legacy_fail["id"], decision="retry_research")
        self.assertEqual(retried["proposal"]["status"], "applied")
        self.assertIn("科研群", retried["proposal"]["result_note"])

        # ST-02: Approving one playbook_merge auto-supersedes sibling pending merge touching same items
        src = core.upsert_playbook_item({"track": "research", "title": "Rule Src", "rule": "S", "when_to_question": "B", "status": "pending"}, actor="dsh")["item"]
        tgt = core.upsert_playbook_item({"track": "research", "title": "Rule Tgt", "rule": "T", "when_to_question": "B", "status": "active"}, actor="user")["item"]
        p_old = st._enrich_and_store_proposals(p_main, 0, [{"action_type": "playbook_merge", "title": "Merge old", "payload": {"target_id": tgt["id"], "source_id": src["id"], "title": "Old", "rule": "Old rule"}}])[0]
        p_new = st._enrich_and_store_proposals(p_main, 0, [{"action_type": "playbook_merge", "title": "Merge new", "payload": {"target_id": tgt["id"], "source_id": src["id"], "title": "New", "rule": "Refined rule"}}])[0]
        st.execute_proposal(p_new["id"], decision="approve")
        self.assertEqual(core.get_steward_proposal(p_old["id"])["status"], "superseded")

        # ST-04: review_dispatch creates a new round inside the Review Group & task_create adds a task
        suppressed: list[int] = []
        disp_prop = st._enrich_and_store_proposals(
            p_main, 0,
            [{"action_type": "review_dispatch", "title": "派审 R9", "payload": {"round_label": "R9", "reviewers": ["rev-alpha"], "brief": "核查R9", "auto_wake": False}}],
        )[0]
        self.assertEqual(disp_prop["payload"]["_meta"]["origin_mode"], "dispatch")
        disp_res = st.execute_proposal(disp_prop["id"], decision="approve", suppress_fn=suppressed.append)
        self.assertTrue(disp_res["open_room_id"].startswith("review-"))
        self.assertTrue(bool(suppressed))

        t_prop = st._enrich_and_store_proposals(
            p_main, 0,
            [{"action_type": "task_create", "title": "新建核查任务", "payload": {"title": "核查图3单位", "owner": "codex", "priority": "P1"}}],
        )[0]
        t_res = st.execute_proposal(t_prop["id"], decision="approve")
        self.assertEqual(t_res["proposal"]["status"], "applied")
        self.assertTrue(any(t["title"] == "核查图3单位" for t in core.list_tasks(p_main)))

    def test_v082_beta6_steward_tools_mcp_and_errors(self):
        import io
        from contextlib import redirect_stdout, redirect_stderr
        import stream_parser as sp
        import mcp_server as mcps
        import steward as st

        # 1. Error noise stripping & root-cause-first classification
        noisy_quota = (
            "Warning: -c/--config for model_reasoning_effort is deprecated. Use --effort <LEVEL>.\n"
            "Codex is ignoring 1 unrecognized configuration setting.\n"
            "computer_use.windows.always_allowed_app_ids is ignored.\n"
            "2027-01-02T14:14:27Z ERROR statsig_client::evaluations::evaluations_update::operation: timed out\n"
            "You’ve hit your usage limit. Upgrade to Pro or try again at Jan 3rd, 2027 2:34 AM."
        )
        clean_q = sp.filter_meaningful_error(noisy_quota, 400)
        self.assertTrue(clean_q.startswith("根因：账号额度已用尽"))
        self.assertIn("Jan 3rd, 2027 2:34 AM", clean_q)
        self.assertNotIn("deprecated", clean_q)
        self.assertNotIn("statsig", clean_q)
        self.assertIn("额度", sp.detect_auth_or_quota_error(noisy_quota))
        self.assertEqual(sp.filter_meaningful_error("root agent idle; waiting up to 1h0m8s for 1 background task(s)"), "")
        self.assertEqual(sp.filter_meaningful_error("ZCode Built-in stale revision=52 source=CDN"), "")
        self.assertEqual(sp.classify_runtime_error("dsh: SERVER: 502 Bad gateway")[0], "gateway_5xx")
        self.assertEqual(sp.classify_runtime_error("HTTP 402 Insufficient Balance deepseek")[0], "balance_402")
        self.assertEqual(sp.classify_runtime_error("UND_ERR_CONNECT_TIMEOUT Connect Timeout Error")[0], "connect_timeout")
        self.assertEqual(sp.classify_runtime_error("socket disconnected before secure TLS (ECONNRESET)")[0], "tls_reset")

        # 2. MCP CLI --args & flag aliases + clean error (no Python traceback wall)
        p_main = core.list_projects()[0]["id"]
        t_created = core.upsert_task(p_main, "Beta6 CLI Task", "zcode", status="todo", updated_by="user")
        tid = t_created["task"]["id"]
        buf_out, buf_err = io.StringIO(), io.StringIO()
        with redirect_stdout(buf_out), redirect_stderr(buf_err):
            rc1 = mcps.run_cli(["tool", "--name", "claim_task", "--project", p_main, "--member", "zcode", "--task-id", tid, "--note", "ok"])
        self.assertEqual(rc1, 0)
        self.assertIn(tid, buf_out.getvalue())

        buf_out, buf_err = io.StringIO(), io.StringIO()
        with redirect_stdout(buf_out), redirect_stderr(buf_err):
            rc2 = mcps.run_cli(["tool", "--name", "read_group_chat", "--project", p_main, "--member", "zcode", "--args", '{"limit":5}'])
        self.assertEqual(rc2, 0)
        self.assertIn("messages", buf_out.getvalue())

        buf_out, buf_err = io.StringIO(), io.StringIO()
        with redirect_stdout(buf_out), redirect_stderr(buf_err):
            rc3 = mcps.run_cli(["tool", "--name", "lock_path", "--project", p_main, "--member", "zcode", "--args", "{}"])
        self.assertEqual(rc3, 1)
        self.assertNotIn("Traceback", buf_err.getvalue())
        self.assertIn("ok", buf_err.getvalue())

        # 3. Review depth tag "部分引文缺失" & soft-dismiss alert retention
        core.edit_project_mission(p_main, mission="Test mission", anchor="Verify beta6 fixes")
        core.upsert_member({"id": "rev-b6", "name": "审稿乙", "engine": "codex", "room": "review", "enabled": True, "is_new": True})
        rev = core.create_review(p_main, tid, "核查Beta6", reviewer="rev-b6", reviewers=["rev-b6"], review_mode="single", round_label="RB6")
        sub = core.submit_review_report(
            rev["id"], "rev-b6", "需修改", "已查正文全部内容", "仅缺 1 篇老会议论文",
            "结构完整，缺1篇老文献", depth_tags=["读了全文", "部分引文缺失"],
        )
        subs_list = core.list_review_submissions(rev["id"], viewer_id="user")["submissions"]
        self.assertTrue(sub["ok"])
        self.assertIn("部分引文缺失", subs_list[0]["depth_tags"])

        # Codex --effort auto-detection (cached true -> --effort, false -> -c fallback)
        d._CODEX_EFFORT_FLAG_CACHE["__mock_new_cx__"] = True
        self.assertTrue(d._codex_supports_effort_flag("__mock_new_cx__"))
        d._CODEX_EFFORT_FLAG_CACHE["__mock_old_cx__"] = False
        self.assertFalse(d._codex_supports_effort_flag("__mock_old_cx__"))
        d._CODEX_EFFORT_FLAG_CACHE.pop("__mock_new_cx__", None)
        d._CODEX_EFFORT_FLAG_CACHE.pop("__mock_old_cx__", None)

        alert = core.post_message(p_main, "system", ["all"], "[调度异常] 测试告警", "模拟 502 错误")
        dm = core.dismiss_alert_message(p_main, alert["message_id"], reason="已重跑完成")
        self.assertTrue(dm["ok"])
        chat = core.read_group_chat(p_main, limit=20)
        found = next(m for m in chat["messages"] if m["id"] == alert["message_id"])
        self.assertTrue(found["dismissed_alert"])

        # 4. Steward roster injection, member mismatch auto-correction, lookup loop & new proposals
        ctx, _ = st.build_target_context(p_main, "chat", "")
        self.assertIn("科研群成员花名册", ctx)
        self.assertIn("zcode", ctx)
        self.assertIn("部分引文缺失", ctx)

        # Mismatch guard: title names ZCode while payload wrongly specifies codex
        fixed_p = st._enrich_and_store_proposals(
            p_main, 0,
            [{"action_type": "member_remind", "title": "提醒ZCode确认收尾", "reason": "ZCode 已完成",
              "payload": {"member_id": "codex", "body": "请确认文件已落盘"}}],
        )[0]
        self.assertEqual(fixed_p["payload"]["member_id"], "zcode")
        self.assertIn("校准", fixed_p["payload"]["_meta"]["origin_note"])

        # Safe file lookup blocks secret names & traversal
        root_proj = core.get_project(p_main)
        (Path(root_proj["root_path"]) / "note_ok.txt").write_text("hello-evidence", encoding="utf-8")
        lk_ok = json.loads(st._run_readonly_lookup(root_proj, root_proj, {"tool": "check_project_files", "args": {"paths": ["note_ok.txt", "../outside.txt", ".env"]}}))
        self.assertTrue(lk_ok["files"][0]["exists"])
        self.assertIn("hello-evidence", lk_ok["files"][0]["head_preview"])
        self.assertIn("越出", lk_ok["files"][1]["error"])
        self.assertIn("受保护", lk_ok["files"][2]["error"])

        # Multi-round lookup loop in ask_steward
        calls = {"n": 0}
        def fake_llm(msgs, pub):
            calls["n"] += 1
            if calls["n"] == 1:
                return '```steward_lookup\n[{"tool":"read_review_reports","args":{}}]\n```', "mock:test"
            self.assertIn("部分引文缺失", msgs[-1]["content"])
            return "已查实：评审仅缺 1 篇老文献。", "mock:test"
        old_hook = st._TEST_LLM_FN
        st._TEST_LLM_FN = fake_llm
        try:
            ans = st.ask_steward(p_main, "评审员说的无权取得原文是什么意思")
        finally:
            st._TEST_LLM_FN = old_hook
        self.assertEqual(calls["n"], 2)
        self.assertIn("已查实", ans["assistant_message"]["content"])
        self.assertNotIn("steward_lookup", ans["assistant_message"]["content"])

        # New action proposals: task_update(acceptance), alert_dismiss, job_cancel, job_retry
        tu = st._enrich_and_store_proposals(
            p_main, 0,
            [{"action_type": "task_update", "title": "补全验收标准", "payload": {"task_id": tid, "acceptance": "补齐净空与地板", "description": "新描述"}}],
        )[0]
        st.execute_proposal(tu["id"], decision="approve")
        upd_t = next(x for x in core.list_tasks(p_main) if x["id"] == tid)
        self.assertEqual(upd_t["acceptance"], "补齐净空与地板")
        self.assertEqual(upd_t["description"], "新描述")

        alert2 = core.post_message(p_main, "system", ["all"], "[调度异常] 测试告警2", "模拟")
        ad = st._enrich_and_store_proposals(p_main, 0, [{"action_type": "alert_dismiss", "title": "折叠旧告警", "payload": {"message_id": alert2["message_id"]}}])[0]
        st.execute_proposal(ad["id"], decision="approve")
        self.assertIn(alert2["message_id"], core.list_dismissed_alert_ids(p_main))

        class FakeDisp:
            def cancel_job(self, jid): return {"ok": True, "job_id": jid, "action": "cancelled_queued"}
            def retry_job(self, jid): return {"ok": True, "old_job_id": jid, "job_id": jid + 100}
        fd = FakeDisp()
        jc = st._enrich_and_store_proposals(p_main, 0, [{"action_type": "job_cancel", "title": "取消卡死单", "payload": {"job_id": 9}}])[0]
        self.assertEqual(st.execute_proposal(jc["id"], decision="approve", dispatcher=fd)["proposal"]["status"], "applied")
        jr = st._enrich_and_store_proposals(p_main, 0, [{"action_type": "job_retry", "title": "重跑失败单", "payload": {"job_id": 9}}])[0]
        jr_res = st.execute_proposal(jr["id"], decision="approve", dispatcher=fd)
        self.assertEqual(jr_res["proposal"]["status"], "applied")
        self.assertIn("#109", jr_res["proposal"]["result_note"])

if __name__=="__main__":
    unittest.main()


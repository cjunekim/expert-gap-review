#!/usr/bin/env python3
"""Comprehensive test suite for ices_engine.py (Phase 2)."""

import ast
import argparse
import datetime as dt
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unicodedata
import unittest
import zipfile

PARENT_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if PARENT_SCRIPTS.exists() and str(PARENT_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(PARENT_SCRIPTS))
import ices_engine as eng


def _make_chatgpt_conv(conv_id, title, turns, gizmo_id=None, add_alt_branch=False):
    """Build a realistic ChatGPT mapping tree."""
    mapping = {
        "root": {"id": "root", "parent": None, "children": ["sys-1"], "message": None},
        "sys-1": {
            "id": "sys-1",
            "parent": "root",
            "children": [],
            "message": {
                "id": "sys-1",
                "author": {"role": "system"},
                "create_time": turns[0][1] - 1,
                "content": {"content_type": "text", "parts": ["system prompt"]},
                "metadata": {"is_visually_hidden_from_conversation": True},
            },
        },
    }
    prev_id = "sys-1"
    for idx, (role, ts, parts) in enumerate(turns):
        nid = f"n-{idx}"
        mapping[prev_id]["children"].append(nid)
        mapping[nid] = {
            "id": nid,
            "parent": prev_id,
            "children": [],
            "message": {
                "id": nid,
                "author": {"role": role},
                "create_time": ts,
                "content": {"content_type": "text", "parts": parts},
                "metadata": {},
            },
        }
        if add_alt_branch and idx == 1:
            # Add an abandoned regenerated assistant branch off n-0
            alt_id = "n-1-alt"
            mapping[prev_id]["children"].append(alt_id)
            mapping[alt_id] = {
                "id": alt_id,
                "parent": prev_id,
                "children": [],
                "message": {
                    "id": alt_id,
                    "author": {"role": "assistant"},
                    "create_time": ts - 5,
                    "content": {"content_type": "text", "parts": ["ABANDONED_BRANCH_SHOULD_NOT_APPEAR"]},
                    "metadata": {},
                },
            }
        prev_id = nid

    conv = {
        "id": conv_id,
        "title": title,
        "create_time": turns[0][1],
        "update_time": turns[-1][1],
        "current_node": prev_id,
        "mapping": mapping,
    }
    if gizmo_id:
        conv["gizmo_id"] = gizmo_id
    return conv


def _utc_ts(y, m, d, h=12, mi=0):
    return dt.datetime(y, m, d, h, mi, tzinfo=dt.timezone.utc).timestamp()


class TestIcesEnginePhase2(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self._build_fixtures()

    def tearDown(self):
        self.tmpdir.cleanup()

    def _build_fixtures(self):
        # 1. ChatGPT ZIP (10 in-period chats across months + 1 older continued + 1 post-cutoff turn + 1 out-of-period + 1 PNG binary)
        chatgpt_convs = []
        # Conv 0: created Dec 2025, continued Feb 2026, plus an alt branch and an image attachment + post-cutoff turn
        chatgpt_convs.append(_make_chatgpt_conv(
            "cg-continued",
            "2025년 말 시작해 2026년에 이어진 대화",
            [
                ("user", _utc_ts(2025, 12, 20, 10, 0), ["2025년 첫 질문"]),
                ("assistant", _utc_ts(2025, 12, 20, 10, 1), ["2025년 답변", {"content_type": "image_asset_pointer"}]),
                ("user", _utc_ts(2026, 2, 10, 9, 0), ["2026년 이어서 질문"]),
                ("assistant", _utc_ts(2026, 2, 10, 9, 5), ["2026년 답변"]),
                ("user", _utc_ts(2026, 12, 25, 9, 0), ["POST_CUTOFF_SHOULD_BE_OMITTED"]),
            ],
            add_alt_branch=True,
        ))
        # Conv 1: out of period (2025 only)
        chatgpt_convs.append(_make_chatgpt_conv(
            "cg-2025-only",
            "2025 전용 대화",
            [
                ("user", _utc_ts(2025, 6, 1, 10, 0), ["작년 질문"]),
                ("assistant", _utc_ts(2025, 6, 1, 10, 1), ["작년 답변"]),
            ],
        ))
        # Conv 2..10: 9 chats across Jan, Mar, May, Jul, Sep, Nov (leaving a >14 day gap in Apr, Aug, etc.)
        months_dates = [
            (1, 5), (1, 18), (3, 4), (3, 22), (5, 10), (7, 15), (9, 2), (11, 8), (11, 20)
        ]
        for i, (mo, dy) in enumerate(months_dates, start=1):
            long_text = f"긴 대화 본문 {i} " + ("반복 문장 테스트입니다. " * 25)
            chatgpt_convs.append(_make_chatgpt_conv(
                f"cg-{i:02d}",
                f"ChatGPT 대화 {i}",
                [
                    ("user", _utc_ts(2026, mo, dy, 10, 0), [long_text]),
                    ("assistant", _utc_ts(2026, mo, dy, 10, 2), [f"응답 {i}: " + ("상세 분석 " * 25)]),
                ],
                gizmo_id="g-proj1" if i % 3 == 0 else None,
            ))

        self.chatgpt_zip = self.root / "chatgpt_export.zip"
        with zipfile.ZipFile(self.chatgpt_zip, "w") as zf:
            zf.writestr("conversations.json", json.dumps(chatgpt_convs, ensure_ascii=False))
            zf.writestr("images/secret_photo.png", b"\x89PNG\r\n\x1a\nFAKEBINARY")

        # 2. Claude ZIP (projects.json + 6 conversations across months)
        claude_projects = [
            {"uuid": "proj-1", "name": "원고 집필", "prompt_template": "Be sharp", "docs": []}
        ]
        claude_convs = []
        for i, (mo, dy) in enumerate([(1, 10), (2, 14), (4, 3), (6, 20), (8, 12), (10, 5)], start=1):
            claude_convs.append({
                "uuid": f"cl-{i:02d}",
                "name": f"Claude 대화 {i}",
                "created_at": f"2026-{mo:02d}-{dy:02d}T03:00:00Z",
                "updated_at": f"2026-{mo:02d}-{dy:02d}T03:20:00Z",
                "project_uuid": "proj-1" if i in (1, 4) else None,
                "chat_messages": [
                    {
                        "uuid": f"m-{i}-1",
                        "sender": "human",
                        "created_at": f"2026-{mo:02d}-{dy:02d}T03:00:00Z",
                        "content": [{"type": "text", "text": f"클로드 질문 {i}"}],
                        "attachments": [{"file_name": "draft.md"}] if i == 1 else [],
                    },
                    {
                        "uuid": f"m-{i}-2",
                        "sender": "assistant",
                        "created_at": f"2026-{mo:02d}-{dy:02d}T03:05:00Z",
                        "content": [
                            {"type": "tool_use", "name": "search"},
                            {"type": "text", "text": f"클로드 답변 {i}"},
                        ],
                    },
                ],
            })
        self.claude_zip = self.root / "claude_export.zip"
        with zipfile.ZipFile(self.claude_zip, "w") as zf:
            zf.writestr("projects.json", json.dumps(claude_projects, ensure_ascii=False))
            zf.writestr("conversations.json", json.dumps(claude_convs, ensure_ascii=False))

        # 3. Gemini Split Takeout ZIPs (ZIP 1: English JSON, ZIP 2: Korean HTML + cross-archive session split + duplicate event + non-Gemini Search cell)
        gem_json_events = [
            # Session 1 part A (10:00 KST = 01:00 UTC on 2026-03-14)
            {
                "header": "Gemini Apps",
                "title": "Prompted How do I avoid procrastination?",
                "time": "2026-03-14T01:00:00.000Z",
                "products": ["Gemini Apps"],
                "safeHtmlItem": [{"html": "<p>First notice the relief trigger.</p>"}],
            },
            # Session 2 (2026-05-01)
            {
                "header": "Gemini Apps",
                "title": "Prompted Piano practice schedule",
                "time": "2026-05-01T08:00:00.000Z",
                "products": ["Gemini Apps"],
                "safeHtmlItem": [{"html": "<p>Try Chick Corea Gradient.</p>"}],
            },
            # Session 3 (2026-09-10)
            {
                "header": "Gemini Apps",
                "title": "Prompted Book launch workshop ideas",
                "time": "2026-09-10T04:00:00.000Z",
                "products": ["Gemini Apps"],
                "safeHtmlItem": [{"html": "<p>Paper helicopter simulation.</p>"}],
            },
        ]
        self.gemini_zip1 = self.root / "takeout-001.zip"
        with zipfile.ZipFile(self.gemini_zip1, "w") as zf:
            zf.writestr("Takeout/My Activity/Gemini Apps/MyActivity.json", json.dumps(gem_json_events, ensure_ascii=False))

        # ZIP 2: Korean localized path + HTML with:
        #   - duplicate of Session 1 part A (exact same time & prompt)
        #   - Session 1 part B (10:15 KST on 2026-03-14 -> MUST merge into Session 1!)
        #   - Session 4 (2026-11-02 KST)
        #   - Non-Gemini Google Search outer-cell (MUST be ignored!)
        gem_html = """<!doctype html><html><body>
        <div class="outer-cell">
          <div class="header-cell"><p>Gemini 앱</p></div>
          <div class="content-cell">Prompted How do I avoid procrastination?<br>2026. 3. 14. 오전 10:00:00 KST<br><p>First notice the relief trigger.</p></div>
          <div class="content-cell"><b>제품:</b><br>Gemini 앱</div>
        </div>
        <div class="outer-cell">
          <div class="header-cell"><p>Gemini 앱</p></div>
          <div class="content-cell">프롬프트 입력: 그 안도감은 보통 언제 시작돼?<br>2026. 3. 14. 오전 10:15:00 KST<br><p>어려운 결정을 마주한 직후입니다.</p></div>
          <div class="content-cell"><b>제품:</b><br>Gemini 앱</div>
        </div>
        <div class="outer-cell">
          <div class="header-cell"><p>Gemini 앱</p></div>
          <div class="content-cell">프롬프트 입력: 11월 회고 정리<br>2026. 11. 2. 오후 5:30:00 KST<br><p>핵심 장면을 먼저 추려봅시다.</p></div>
          <div class="content-cell"><b>제품:</b><br>Gemini 앱</div>
        </div>
        <div class="outer-cell">
          <div class="header-cell"><p>Google 검색</p></div>
          <div class="content-cell">이수역 맛집 검색<br>2026. 11. 2. 오후 6:00:00 KST</div>
          <div class="content-cell"><b>제품:</b><br>검색</div>
        </div>
        </body></html>"""
        self.gemini_zip2 = self.root / "takeout-002.zip"
        with zipfile.ZipFile(self.gemini_zip2, "w") as zf:
            zf.writestr("Takeout/내 활동/Gemini 앱/내 활동.html", gem_html.encode("utf-8"))

        # 4. Local Markdown note with UTF-8 BOM + frontmatter
        self.note_md = self.root / "journal-2026-06-15.md"
        self.note_md.write_bytes(
            "\ufeff---\ntitle: 여름 회고 메모\ndate: 2026-06-15\n---\n\n할 일을 미루며 키보드 키맵만 3시간 고쳤다.\n".encode("utf-8")
        )

        # 5. Unknown JSON with private text (for masked schema probe check)
        self.unknown_json = self.root / "weird_export.json"
        self.unknown_json.write_text(
            json.dumps({"unexpected_root": [{"secret_user_text": "절대노출금지_김철수", "num": 42}]}, ensure_ascii=False),
            encoding="utf-8",
        )

    def test_01_zero_network_imports(self):
        src = Path(eng.__file__).read_text(encoding="utf-8")
        tree = ast.parse(src)
        forbidden = {"urllib", "http", "socket", "ssl", "ftplib", "smtplib", "requests", "httpx", "aiohttp"}
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        self.assertTrue(imported.isdisjoint(forbidden), f"Forbidden network imports found: {imported & forbidden}")

    def test_02_timezone_fallback_without_zoneinfo(self):
        orig_zi = eng.ZoneInfo
        try:
            eng.ZoneInfo = None
            tz_seoul = eng.resolve_timezone("Asia/Seoul")
            self.assertEqual(tz_seoul.utcoffset(None), dt.timedelta(hours=9))
            tz_off = eng.resolve_timezone("+09:00")
            self.assertEqual(tz_off.utcoffset(None), dt.timedelta(hours=9))
            tz_utc = eng.resolve_timezone("UTC")
            self.assertEqual(tz_utc.utcoffset(None), dt.timedelta(0))
        finally:
            eng.ZoneInfo = orig_zi

    def test_03_chatgpt_tree_branches_attachment_and_cutoff(self):
        tz = eng.resolve_timezone("Asia/Seoul")
        res = eng.load_inputs([str(self.chatgpt_zip)], tz=tz)
        self.assertIn("binary_media_skipped:1", res.exclusions)
        by_id = {t.thread_id: t for t in res.threads}
        self.assertIn("cg-continued", by_id)
        th = by_id["cg-continued"]
        self.assertTrue(th.source_meta["truncated_or_missing_branches"])
        full_text = "\n".join(m.text for m in th.messages)
        self.assertNotIn("ABANDONED_BRANCH_SHOULD_NOT_APPEAR", full_text)
        self.assertIn("[attachment: image_asset_pointer]", full_text)
        # System hidden prompt excluded
        self.assertNotIn("system prompt", full_text)
        # Period analysis with cutoff 2026-12-20
        start_u, cut_u, _ = eng.make_period_bounds("2026-01-01", "2026-12-31", "2026-12-20", tz)
        pi = eng.analyze_thread_period(th, start_u, cut_u, tz)
        self.assertTrue(pi["in_period"])
        self.assertTrue(pi["continued_from_prior_period"])
        self.assertEqual(pi["pre_period_turns"], 2)
        self.assertEqual(pi["in_period_turns"], 2)
        self.assertEqual(pi["post_cutoff_turns"], 1)

        blocks, omitted = eng.format_thread_through_cutoff(th, cut_u, tz)
        self.assertEqual(omitted, 1)
        joined = "\n".join(blocks)
        self.assertIn("2025년 첫 질문", joined)
        self.assertIn("2026년 답변", joined)
        self.assertNotIn("POST_CUTOFF_SHOULD_BE_OMITTED", joined)

    def test_04_claude_projects_join_and_attachments(self):
        tz = eng.resolve_timezone("Asia/Seoul")
        res = eng.load_inputs([str(self.claude_zip)], tz=tz)
        by_id = {t.thread_id: t for t in res.threads}
        self.assertEqual(len(by_id), 6)
        self.assertEqual(by_id["cl-01"].thread_type, "project")
        self.assertEqual(by_id["cl-01"].project_name, "원고 집필")
        self.assertIn("[attachment: draft.md]", by_id["cl-01"].messages[0].text)
        self.assertIn("[tool_use: search]", by_id["cl-01"].messages[1].text)
        self.assertEqual(by_id["cl-02"].thread_type, "ordinary")
        self.assertIsNone(by_id["cl-02"].project_name)

    def test_05_gemini_split_zip_merge_dedup_and_non_gemini_filter(self):
        tz = eng.resolve_timezone("Asia/Seoul")
        res = eng.load_inputs([str(self.gemini_zip1), str(self.gemini_zip2)], tz=tz, session_gap_minutes=30)
        # Expect 4 distinct sessions:
        # 1) 2026-03-14 (merged 10:00 + 10:15 KST -> 4 messages! Duplicate 10:00 merged!)
        # 2) 2026-05-01 (2 msgs)
        # 3) 2026-09-10 (2 msgs)
        # 4) 2026-11-02 (2 msgs; Google Search cell ignored!)
        self.assertEqual(len(res.threads), 4)
        self.assertTrue(any(e.startswith("duplicate_gemini_events_merged:1") for e in res.exclusions))
        all_text = "\n".join(m.text for t in res.threads for m in t.messages)
        self.assertNotIn("이수역 맛집", all_text)
        march_sess = [t for t in res.threads if t.created_at and t.created_at.startswith("2026-03-14")]
        self.assertEqual(len(march_sess), 1)
        self.assertEqual(march_sess[0].thread_type, "estimated_session")
        self.assertEqual(len(march_sess[0].messages), 4)  # 2 prompts + 2 responses merged across split ZIPs!

    def test_06_unknown_json_masks_private_values(self):
        res = eng.load_inputs([str(self.unknown_json)], tz=eng.resolve_timezone("UTC"))
        diag_str = json.dumps(res.diagnostics, ensure_ascii=False)
        self.assertNotIn("절대노출금지_김철수", diag_str)
        self.assertIn("secret_user_text", diag_str)
        self.assertIn("unknown_json", diag_str)

    def test_07_catalogue_sample_reproducibility_zero_selection_and_freeze(self):
        tz = eng.resolve_timezone("Asia/Seoul")
        inputs_a = [str(self.chatgpt_zip), str(self.claude_zip), str(self.gemini_zip1), str(self.gemini_zip2), str(self.note_md)]
        inputs_b = list(reversed(inputs_a))

        res_a = eng.load_inputs(inputs_a, tz=tz)
        res_b = eng.load_inputs(inputs_b, tz=tz)

        st_a = eng.build_catalogue_state(res_a.threads, inputs_a, "2026-01-01", "2026-12-31", "2026-12-20", "Asia/Seoul", res_a.exclusions, res_a.diagnostics)
        st_b = eng.build_catalogue_state(res_b.threads, inputs_b, "2026-01-01", "2026-12-31", "2026-12-20", "Asia/Seoul", res_b.exclusions, res_b.diagnostics)

        # ChatGPT: 10 in-period (11 total in export minus 1 from 2025)
        self.assertEqual(st_a["platforms"]["chatgpt"]["in_period_total"], 10)
        self.assertEqual(st_a["platforms"]["chatgpt"]["continued_from_prior_period_count"], 1)
        self.assertTrue(len(st_a["platforms"]["chatgpt"]["gaps_detected"]) >= 1)
        # Local notes: 1 in-period -> floor(1 * 0.33) = 0 -> zero selection explicit!
        self.assertEqual(st_a["platforms"]["local_notes"]["in_period_total"], 1)

        eng.freeze_sample_manifest(st_a, seed=2026, ratio=0.33, max_sample_per_platform=36)
        eng.freeze_sample_manifest(st_b, seed=2026, ratio=0.33, max_sample_per_platform=36)

        # Reproducibility regardless of input order
        ids_a = [(m["sample_id"], m["platform"], m["thread_id"], m["split_half_group"]) for m in st_a["manifest"]]
        ids_b = [(m["sample_id"], m["platform"], m["thread_id"], m["split_half_group"]) for m in st_b["manifest"]]
        self.assertEqual(ids_a, ids_b)

        # Check counts: chatgpt floor(10*0.33)=3, claude floor(6*0.33)=1, gemini floor(4*0.33)=1, local_notes=0
        sp = st_a["sampling"]["per_platform"]
        self.assertEqual(sp["chatgpt"]["selected_count"], 3)
        self.assertEqual(sp["claude"]["selected_count"], 1)
        self.assertEqual(sp["gemini"]["selected_count"], 1)
        self.assertEqual(sp["local_notes"]["selected_count"], 0)
        self.assertTrue(sp["local_notes"]["zero_selection_explicit"])

        # Freeze guard refuses silent resampling
        with self.assertRaises(RuntimeError):
            eng.freeze_sample_manifest(st_a, seed=9999)

    def test_08_chunk_reader_state_transitions_and_lossless_chunks(self):
        state_path = self.root / "state.json"
        rc = eng.main([
            "catalogue", str(self.chatgpt_zip), "--state", str(state_path),
            "--cutoff", "2026-12-20", "--tz", "Asia/Seoul",
        ])
        self.assertEqual(rc, 0)
        rc = eng.main(["sample", "--state", str(state_path), "--seed", "2026", "--max-sample", "36"])
        self.assertEqual(rc, 0)

        state = eng.load_json(state_path)
        sid = state["manifest"][0]["sample_id"]
        res = eng.load_inputs([str(self.chatgpt_zip)], tz=eng.resolve_timezone("Asia/Seoul"))
        tmap = {(t.platform, t.thread_id): t for t in res.threads}

        # Force small chunks (max_chars=180) so thread spans multiple chunks
        r0 = eng.read_sample_chunk(state, tmap, sid, 0, max_chars=180)
        self.assertGreaterEqual(r0["total_chunks"], 2)
        self.assertEqual(r0["read_status"], "partial")

        # Read remaining chunks out of order
        rem = list(reversed(r0["remaining_chunks"]))
        for idx, c in enumerate(rem):
            rc_chunk = eng.read_sample_chunk(state, tmap, sid, c, max_chars=180)
            if idx < len(rem) - 1:
                self.assertEqual(rc_chunk["read_status"], "partial")
            else:
                self.assertEqual(rc_chunk["read_status"], "full")
                self.assertEqual(rc_chunk["remaining_chunks"], [])

    def test_09_prepare_bundle_and_standalone_bundle_read(self):
        bundle_path = self.root / "ices_bundle.json"
        rc = eng.main([
            "prepare",
            str(self.chatgpt_zip), str(self.claude_zip), str(self.gemini_zip1), str(self.gemini_zip2),
            "--out", str(bundle_path),
            "--cutoff", "2026-12-20",
            "--tz", "Asia/Seoul",
            "--max-sample", "20",
        ])
        self.assertEqual(rc, 0)
        self.assertTrue(bundle_path.exists())
        bundle = eng.load_json(bundle_path)
        self.assertEqual(bundle["bundle_type"], "ices_prepared_bundle")
        self.assertEqual(len(bundle["threads"]), len(bundle["state"]["manifest"]))

        # Simulate Tier 2 cloud sandbox: state file does NOT exist yet, original ZIPs are gone, only bundle exists!
        cloud_state = self.root / "cloud_state.json"
        first_sid = bundle["state"]["manifest"][0]["sample_id"]
        proc = subprocess.run(
            [
                sys.executable, str(Path(eng.__file__)),
                "read", "--bundle", str(bundle_path), "--state", str(cloud_state),
                "--sample-id", first_sid, "--chunk", "0",
            ],
            capture_output=True, text=True, encoding="utf-8", check=True,
        )
        out = json.loads(proc.stdout)
        self.assertEqual(out["sample_id"], first_sid)
        self.assertTrue(cloud_state.exists())
        self.assertIn(out["read_status"], ("partial", "full"))



    def test_10_unbiased_seeded_tie_breaking(self):
        counts = {f"2026-{m:02d}": 1 for m in range(1, 13)}
        # Same seed -> identical
        a1 = eng.allocate_stratified_counts(counts, 2, tie_seed="2026:claude:alloc")
        a2 = eng.allocate_stratified_counts(counts, 2, tie_seed="2026:claude:alloc")
        self.assertEqual(a1, a2)
        self.assertEqual(sum(a1.values()), 2)
        # Across 30 different seeds, selections should NOT always land on 2026-01/2026-02
        picked_months = set()
        for s in range(30):
            al = eng.allocate_stratified_counts(counts, 1, tie_seed=f"{s}:claude:alloc")
            picked_months.update(m for m, v in al.items() if v > 0)
        self.assertGreaterEqual(len(picked_months), 6)




class TestIcesEnginePhase3(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.state, self.episodes, self.ir = self._make_valid_artifacts()

    def tearDown(self):
        self.tmpdir.cleanup()

    def _make_valid_artifacts(self):
        state = {
            "schema_version": "1.0",
            "engine_version": eng.ENGINE_VERSION,
            "stage": "S2_READ",
            "method": "A_EXPORT",
            "period": {"start": "2026-01-01", "end": "2026-12-31", "cutoff": "2026-12-20", "tz": "Asia/Seoul"},
            "sampling": {
                "seed": 2026,
                "ratio": 0.33,
                "max_sample_per_platform": 36,
                "per_platform": {
                    "chatgpt": {"population_in_period": 12, "raw_ratio_target": 3, "capped_target": 3, "selected_count": 3, "zero_selection_explicit": False},
                    "claude": {"population_in_period": 6, "raw_ratio_target": 1, "capped_target": 1, "selected_count": 1, "zero_selection_explicit": False},
                    "gemini": {"population_in_period": 6, "raw_ratio_target": 1, "capped_target": 1, "selected_count": 1, "zero_selection_explicit": False},
                },
            },
            "platforms": {
                "chatgpt": {
                    "population_total_in_export": 14, "in_period_total": 12,
                    "ordinary_count": 9, "project_count": 3, "continued_from_prior_period_count": 1,
                    "month_distribution": {"2026-01": 2, "2026-03": 3, "2026-05": 2, "2026-08": 1, "2026-10": 2, "2026-11": 2},
                    "gaps_detected": ["2026-06-01..2026-07-20"],
                    "sampling_unit": "conversation",
                },
                "claude": {
                    "population_total_in_export": 6, "in_period_total": 6,
                    "ordinary_count": 4, "project_count": 2, "continued_from_prior_period_count": 0,
                    "month_distribution": {"2026-02": 2, "2026-04": 2, "2026-09": 2},
                    "gaps_detected": ["2026-05-01..2026-08-31"],
                    "sampling_unit": "conversation",
                },
                "gemini": {
                    "population_total_in_export": 6, "in_period_total": 6,
                    "ordinary_count": 0, "project_count": 0, "estimated_session_count": 6, "continued_from_prior_period_count": 0,
                    "month_distribution": {"2026-03": 2, "2026-07": 2, "2026-11": 2},
                    "gaps_detected": [],
                    "sampling_unit": "estimated_session",
                },
            },
            "manifest": [
                {"sample_id": "S-001", "platform": "chatgpt", "thread_id": "c1", "title": "도구 설정 최적화", "rep_date": "2026-03-14", "month": "2026-03", "split_half_group": "A", "read_status": "full"},
                {"sample_id": "S-002", "platform": "chatgpt", "thread_id": "c2", "title": "마감 직전 구조 리팩토링", "rep_date": "2026-05-10", "month": "2026-05", "split_half_group": "B", "read_status": "full"},
                {"sample_id": "S-003", "platform": "claude", "thread_id": "cl1", "title": "핵심 원고 초안 토론", "rep_date": "2026-09-12", "month": "2026-09", "split_half_group": "A", "read_status": "full"},
                {"sample_id": "S-004", "platform": "gemini", "thread_id": "g1", "title": "가족 여행 및 산책 메모", "rep_date": "2026-11-02", "month": "2026-11", "split_half_group": "B", "read_status": "full"},
                {"sample_id": "S-005", "platform": "chatgpt", "thread_id": "c5", "title": "부분만 읽은 대화", "rep_date": "2026-10-05", "month": "2026-10", "split_half_group": "A", "read_status": "partial"},
            ],
        }
        episodes = [
            {
                "scene_id": "E-20260314-01", "sample_id": "S-001", "date": "2026-03-14", "domain": "work",
                "attribution": {"who_proposed": "user", "who_acted": "user", "user_response": "accepted"},
                "rehearsed_behavior": "어려운 기획서 결정을 미루고 3시간 동안 에디터 단축키와 스크립트를 미세 조정함",
                "observed_feedback": "스크립트는 깔끔해졌으나 핵심 기획서 초안은 다음 주로 연기됨",
                "payoff_mechanism": "relief_escape", "evidence_status": "observed_outcome",
                "quote_verified": "오늘도 본문 대신 설정 파일만 다듬다 끝났네",
            },
            {
                "scene_id": "E-20260510-01", "sample_id": "S-002", "date": "2026-05-10", "domain": "work",
                "attribution": {"who_proposed": "user", "who_acted": "user", "user_response": "modified"},
                "rehearsed_behavior": "거절하기 불편한 외부 요청을 수락한 뒤 새 체크리스트를 만들어 바쁨을 키움",
                "observed_feedback": "상대방은 고마워했으나 본인 핵심 프로젝트 시간이 줄어듦",
                "payoff_mechanism": "conflict_avoidance", "evidence_status": "observed_outcome",
                "quote_verified": "일단 해드린다고 해버렸는데 일정이 빠듯하다",
            },
            {
                "scene_id": "E-20260912-01", "sample_id": "S-003", "date": "2026-09-12", "domain": "work",
                "attribution": {"who_proposed": "user", "who_acted": "user", "user_response": "accepted"},
                "rehearsed_behavior": "도구 튜닝을 멈추고 거친 1차 초안을 먼저 써서 동료(편집자 역할)에게 피드백 요청",
                "observed_feedback": "구체적 수정 포인트를 얻어 3일 만에 핵심 장을 완성함",
                "payoff_mechanism": "progress", "evidence_status": "observed_outcome",
                "quote_verified": "못생겨도 오늘 안에 초안 먼저 보내보자",
            },
            {
                "scene_id": "E-20261102-01", "sample_id": "S-004", "date": "2026-11-02", "domain": "non_work",
                "attribution": {"who_proposed": "user", "who_acted": "user", "user_response": "accepted"},
                "rehearsed_behavior": "주말에 일정 최적화 없이 가족과 천천히 걸으며 동네 빵집을 들름",
                "observed_feedback": "생산성 평가 없이 온전히 쉬었다고 기록함",
                "payoff_mechanism": "enjoyment", "evidence_status": "observed_outcome",
                "quote_verified": "계획표 없이 걸으니 오히려 머리가 맑아졌다",
            },
        ]
        ir = {
            "language": "ko",
            "opening_scene": {
                "scene_id": "E-20260314-01",
                "narrative": "3월 중순의 어느 토요일, 마감해야 할 기획서 대신 3시간 동안 에디터 단축키와 자동화 스크립트를 정교하게 다듬던 순간이 올해를 압축합니다.",
            },
            "practiced_experts": [
                {
                    "id": "P1", "label": "생산적 회피와 부차적 최적화 전문가", "valence": "self_undermining",
                    "one_line_summary": "불확실한 핵심 결정 앞에서 통제 가능한 주변 도구를 완벽하게 다듬어 즉각적 안도감을 얻는 숙련을 반복했습니다.",
                    "reinforcement_loop": {
                        "cue": "모호하고 평가받을 핵심 초안 착수 직전",
                        "behavior": "본문 대신 도구·단축키·폴더 구조 미세 조정",
                        "immediate_payoff": "불안 감소 및 '열심히 일했다'는 즉각적 통제감",
                        "accumulated_skill": "핵심 과업을 미루면서도 생산적으로 보이는 정교한 회피 습관",
                    },
                    "scene_ids": ["E-20260314-01"],
                    "counterexample": {"scene_id": "E-20260912-01", "note": "9월에는 도구 튜닝을 멈추고 거친 초안을 먼저 공유해 돌파한 반례가 존재합니다."},
                },
                {
                    "id": "P2", "label": "갈등 회피형 의무 생성 전문가", "valence": "self_undermining",
                    "one_line_summary": "단기적인 불편함을 피하려 외부 요청을 수락해 스스로 병목을 만드는 패턴을 반복했습니다.",
                    "reinforcement_loop": {
                        "cue": "거절하면 서운해할 것 같은 협업 요청",
                        "behavior": "범위 협상 없이 수락 후 관리 체크리스트 추가",
                        "immediate_payoff": "즉각적 갈등 회피 및 호감 유지",
                        "accumulated_skill": "타인의 기대를 떠안아 정작 중요한 작업 시간을 잠식하는 숙련",
                    },
                    "scene_ids": ["E-20260510-01"],
                    "counterexample": {"scene_id": None, "note": "표본 외 오프라인 구두 거절 사례는 기록되지 않았을 수 있습니다."},
                },
                {
                    "id": "P3", "label": "거친 초안으로 빠른 피드백을 끌어내는 실행가", "valence": "beneficial",
                    "one_line_summary": "완벽을 유예하고 미완성 산출물을 먼저 노출해 실제 피드백으로 전진하는 역량을 간헐적으로 발휘했습니다.",
                    "reinforcement_loop": {
                        "cue": "마감 압박 또는 의식적 튜닝 중단 결심",
                        "behavior": "거친 1차 초안을 먼저 공유",
                        "immediate_payoff": "구체적 외부 피드백과 실제 진척",
                        "accumulated_skill": "불확실성을 행동과 피드백으로 축소하는 실전 감각",
                    },
                    "scene_ids": ["E-20260912-01"],
                    "counterexample": {"scene_id": "E-20260314-01", "note": "초반과 중반에는 이 움직임이 도구 최적화에 밀려 자주 나타나지 않았습니다."},
                },
            ],
            "aspired_experts": [
                {
                    "id": "A1", "label": "핵심 산출물을 끝까지 완결하는 저자·설계자", "valence": "beneficial",
                    "one_line_summary": "부차적 준비보다 본질적 작업물을 세상에 내놓고 피드백으로 다듬는 사람이 되길 원했습니다.",
                    "evidence_basis": "stated_at_time",
                    "scene_ids": ["E-20260912-01"],
                    "competing_reading": "단순히 마감 스트레스를 빨리 끝내고 싶었을 뿐 장기적 정체성 지향은 아닐 수 있습니다.",
                },
                {
                    "id": "A2", "label": "불편한 거절 없이 모두에게 무난히 호감 얻는 사람", "valence": "self_undermining",
                    "one_line_summary": "말로는 집중을 원하면서도, 실제 선택에서는 갈등 없는 무난한 평판을 지켜내는 숙련을 암묵적으로 욕망했습니다.",
                    "evidence_basis": "inferred_from_tradeoff",
                    "scene_ids": ["E-20260510-01"],
                    "competing_reading": "평판 욕망이 아니라 향후 협업 기회를 열어두려는 전략적 투자였을 가능성도 있습니다.",
                },
            ],
            "matrix_3x3": [
                {"practice_id": "P1", "aspiration_id": "A1", "relation": "undermining", "reason": "도구 최적화가 핵심 초안 시간을 직접 잠식합니다.", "limit": "도구 개선이 장기적으로 시간을 아낀 사례는 관측되지 않음."},
                {"practice_id": "P1", "aspiration_id": "A2", "relation": "unrelated", "reason": "혼자만의 작업 환경 튜닝과 대인 평판은 직접 연결이 약합니다.", "limit": "표본 수 제한."},
                {"practice_id": "P2", "aspiration_id": "A1", "relation": "undermining", "reason": "과잉 수락이 핵심 집필 시간을 줄입니다.", "limit": "수락 후 얻은 간접 통찰은 미관측."},
                {"practice_id": "P2", "aspiration_id": "A2", "relation": "aligned", "reason": "거절 회피 습관이 단기적 호감 유지 욕구와 정확히 맞물립니다.", "limit": "장기적 신뢰 변화는 기록에 없음."},
                {"practice_id": "P3", "aspiration_id": "A1", "relation": "aligned", "reason": "거친 초안 공유가 완결 지향과 직접 합치합니다.", "limit": "반복 횟수가 아직 적음."},
                {"practice_id": "P3", "aspiration_id": "A2", "relation": "diverging", "reason": "거친 초안 노출은 매끄러운 평판 보호 욕구와 충돌합니다.", "limit": "상대방의 실제 평판 인식은 미확인."},
            ],
            "custom_visuals": [
                {
                    "kind": "quadrant_2x2",
                    "title": "2026년 에너지 투입 지도: 통제감 vs 핵심 목표 기여",
                    "caption": "높은 통제감을 주지만 목표 기여가 낮은 우하단(생산적 회피) 영역에 반복적으로 머문 패턴을 보여줍니다.",
                    "linked_scene_ids": ["E-20260314-01", "E-20260912-01"],
                    "spec": {
                        "x_label": "즉각적 통제감·안도감",
                        "y_label": "핵심 목표 기여도",
                        "quadrants": {"tl": "불편하지만 핵심", "tr": "이상적 몰입", "bl": "무기력 지대", "br": "생산적 회피"},
                        "points": [
                            {"label": "단축키 튜닝(3월)", "x": 85, "y": 20},
                            {"label": "외부 요청 수락(5월)", "x": 68, "y": 28},
                            {"label": "거친 초안 공유(9월)", "x": 35, "y": 86},
                        ],
                    },
                },
                {
                    "kind": "flow",
                    "title": "도구 튜닝으로 빠지는 10분 분기점",
                    "caption": "착수 직전 10분의 불편함을 어떻게 넘기느냐가 하루의 산출물을 갈랐습니다.",
                    "linked_scene_ids": ["E-20260314-01", "E-20260912-01"],
                    "spec": {
                        "nodes": [
                            {"id": "n1", "label": "모호한 핵심 과업 직면"},
                            {"id": "n2", "label": "도구 설정 열기 (회피)"},
                            {"id": "n3", "label": "15분 거친 초안 착수"},
                        ],
                        "edges": [
                            {"from": "n1", "to": "n2", "label": "불편함 회피"},
                            {"from": "n1", "to": "n3", "label": "9월 돌파"},
                        ],
                    },
                },
                {
                    "kind": "table",
                    "title": "전환 장면 비교표",
                    "caption": "같은 유형의 모호한 작업 앞에서 3월과 9월의 분기 조건을 대조합니다.",
                    "linked_scene_ids": ["E-20260314-01", "E-20260912-01"],
                    "spec": {
                        "headers": ["시점", "첫 15분 선택", "당일 결과"],
                        "rows": [
                            ["2026-03-14", "설정 파일 수정", "기획서 연기"],
                            ["2026-09-12", "거친 초안 작성", "피드백 확보·완성"],
                        ],
                    },
                },
            ],
            "non_work_life": {
                "summary": "업무 성과나 자기계발 숙련과 아무 상관없이, 11월 주말에 계획표 없이 가족과 천천히 걸으며 머리를 비운 시간이 올해 가장 선명한 회복 장면으로 남았습니다.",
                "scene_ids": ["E-20261102-01"],
            },
            "year_narrative_draft": {
                "early": "3월에는 모호한 핵심 과업 앞에서 도구와 환경을 정교하게 손보며 안도감을 얻는 날이 잦았습니다.",
                "mid": "5월에는 불편한 거절을 피하려 새 의무를 떠안으면서 정작 중요한 프로젝트 시간이 좁아졌습니다.",
                "late": "9월에는 튜닝을 멈추고 거친 초안을 먼저 내밀어 돌파구를 만들었고, 11월에는 일과 무관한 산책에서 숨을 고를 수 있었습니다.",
                "labeled_as_draft": True,
            },
            "options": [
                {
                    "id": "O1", "heading_judgment": "도구 튜닝 충동을 '착수 지연 신호'로 알아차리고 15분 거친 초안 먼저 쓰기",
                    "linked_ids": ["P1", "P3", "A1"], "scene_ids": ["E-20260314-01", "E-20260912-01"],
                    "why_care": "3월의 3시간 튜닝은 열심히 일했다는 기분을 주었지만 정작 원했던 완결(A1)을 미뤘습니다. 9월의 돌파를 우연이 아닌 반복 가능한 판단으로 옮길 가치가 큽니다.",
                    "next_time_move": {
                        "trigger": "핵심 과업을 열기 직전 '환경부터 잠깐 정리하자'는 생각이 들 때",
                        "observable_action": "설정 창을 열지 않고 타이머 15분을 맞춘 뒤 미완성 3문단 초안부터 적는다.",
                        "first_action": "15분 초안을 쓴 뒤 그 문서 맨 위에 '설정보다 초안을 먼저 썼다'고 날짜와 함께 한 줄 적어 둔다.",
                        "before_after": "Before: 에디터 단축키 3시간 수정 / After: [가상 예시] '초안 v0.1(못생김 주의)' 제목으로 15분간 3문단 작성 후 튜닝 여부 결정",
                    },
                    "seed_scene": {"scene_id": "E-20260912-01", "note": "9월 12일에 도구 튜닝을 멈추고 거친 초안을 먼저 보낸 적이 있습니다."},
                    "self_image": {
                        "user_words": "오늘도 본문 대신 설정 파일만 다듬다 끝났네",
                        "source": "E-20260314-01",
                        "candidate_endings": ["본문 대신 설정 파일만 다듬다 끝난다"],
                    },
                    "sustainability": {
                        "effort_at_cue": "핵심 과업을 열기 직전의 막막함 속에서 손에 익은 설정 창을 열지 않고 15분을 버텨야 합니다. 쓰는 양은 3문단뿐입니다.",
                        "occasions_in_record": "읽은 장면 4개 중 2개(3월, 9월)에서 이 상황이 나왔습니다. 표본이 작아 실제 빈도는 알 수 없습니다.",
                    },
                    "practice_mechanism": "불편함을 즉각적 통제감으로 덮지 않고, 미완성 상태에서 핵심을 먼저 건드리는 판단력을 반복 연습하게 됩니다.",
                    "what_to_watch": {
                        "early_sign": "튜닝 욕구가 올라온 날 중 주 2회 이상 15분 초안을 먼저 시작함",
                        "a_miss_means": "설정 창부터 열었다면 그날은 신호를 놓친 것일 뿐이고, 초안을 먼저 쓸 수 없는 사람이라는 뜻은 아닙니다.",
                        "cannot_prove": "초안의 최종 품질 향상 자체를 바로 증명하지는 못함",
                        "stop_or_adjust_rule": "2주간 전혀 작동하지 않으면 15분을 5분 3줄 메모로 축소",
                    },
                    "is_recommended": True,
                    "tradeoff_vs_others": "O2(거절 스크립트)보다 혼자 즉시 시도할 수 있고 매주 여러 번 촉발 신호가 와서 학습 루프가 훨씬 빠릅니다.",
                },
                {
                    "id": "O2", "heading_judgment": "외부 요청에 즉답하지 않고 24시간 보류로 실제 비용 계산하기",
                    "linked_ids": ["P2", "A2"], "scene_ids": ["E-20260510-01"],
                    "why_care": "5월처럼 즉석에서 수락하면 갈등은 피하지만 핵심 일정이 무너집니다.",
                    "next_time_move": {
                        "trigger": "예정에 없던 협업·자문 요청을 받았을 때",
                        "observable_action": "그 자리에서 수락하지 않고 '일정 확인 후 내일 답변드리겠다'고 보류한다.",
                        "first_action": "보류한 뒤 다음 날 실제로 답을 보내고, 그 요청에 걸릴 시간을 숫자로 적어 둔다.",
                        "before_after": "Before: '네 해드릴게요' / After: [가상 예시] '이번 주 핵심 마감 확인 뒤 내일 오전까지 가능 범위 말씀드리겠습니다.'",
                    },
                    "seed_scene": {"scene_id": None, "note": "읽은 장면 가운데 즉답을 보류한 장면은 없습니다."},
                    "self_image": {
                        "user_words": "일단 해드린다고 해버렸는데 일정이 빠듯하다",
                        "source": "E-20260510-01",
                        "candidate_endings": ["부탁을 받으면 일단 해 드린다고 해 버린다"],
                    },
                    "sustainability": {
                        "effort_at_cue": "상대가 답을 기다리는 자리에서 어색함을 견디고 답을 하루 미뤄야 합니다.",
                        "occasions_in_record": "읽은 장면 4개 중 1개(5월)뿐입니다.",
                    },
                    "practice_mechanism": "즉각적 호감 유지 욕구(A2)와 장기 우선순위 사이에서 의식적으로 선택하는 판단을 연습합니다.",
                    "what_to_watch": {
                        "early_sign": "신규 요청 3건 중 2건 이상에서 즉답을 보류함",
                        "a_miss_means": "즉석에서 수락했다면 그 요청 하나를 수락한 것이고, 거절을 못 하는 사람이라는 뜻은 아닙니다.",
                        "cannot_prove": "상대방과의 장기 관계 만족도",
                        "stop_or_adjust_rule": "긴급 장애 대응처럼 즉답이 필수인 유형은 예외로 명시",
                    },
                    "is_recommended": False,
                    "tradeoff_vs_others": "발생 빈도가 낮아 연습 기회는 적지만 일정 보호 효과는 큽니다.",
                },
                {
                    "id": "O3", "heading_judgment": "주말 반나절 '비최적화 보호 구역' 유지하기",
                    "linked_ids": ["non_work_life"], "scene_ids": ["E-20261102-01"],
                    "why_care": "11월 산책이 보여주듯 최적화 압박을 내려놓는 회복 자체가 삶의 독립적 가치입니다.",
                    "next_time_move": {
                        "trigger": "주말 아침 일정표를 짜려는 충동이 들 때",
                        "observable_action": "최소 3시간은 목표·기록 없이 산책이나 휴식에 둔다.",
                        "first_action": "토요일 오전을 비워 두고, 저녁에 무엇을 했는지가 아니라 어땠는지를 한 줄 적는다.",
                        "before_after": "Before: 주말도 시간 단위로 학습 계획 / After: [가상 예시] 토요일 오전은 무계획 산책 블록으로 비워둠",
                    },
                    "seed_scene": {"scene_id": "E-20261102-01", "note": "11월 2일에 계획표 없이 가족과 걸은 적이 있습니다."},
                    "self_image": {"user_words": None, "source": None, "candidate_endings": []},
                    "sustainability": {
                        "effort_at_cue": "일정표를 짜고 싶은 주말 아침에 계획 없이 3시간을 두어야 합니다.",
                        "occasions_in_record": "주말 장면은 11월 1개뿐이라 이 충동이 얼마나 자주 오는지는 기록으로 알 수 없습니다.",
                    },
                    "practice_mechanism": "모든 시간을 효율로 환원하지 않고 멈출 시점을 고르는 감각을 지킵니다.",
                    "what_to_watch": {
                        "early_sign": "월 2회 이상 무계획 휴식 시간을 죄책감 없이 보냄",
                        "a_miss_means": "한 주를 계획표로 채웠다면 그 주가 그랬던 것이고, 쉴 줄 모르는 사람이라는 뜻은 아닙니다.",
                        "cannot_prove": "평일 업무 생산성 상승",
                        "stop_or_adjust_rule": "무계획 자체가 부담으로 느껴지면 가벼운 산책 장소 1곳만 정함",
                    },
                    "is_recommended": False,
                    "tradeoff_vs_others": "핵심 과업 회피 루프(P1)를 직접 건드리지는 않습니다.",
                },
            ],
            "one_year_later_conditional": {
                "labeled_hypothetical": True,
                "if_unchanged": "2027년 말에도 도구와 워크플로는 한층 정교해지지만, 정작 완성하고 싶던 핵심 저작과 프로젝트는 미뤄진 채 남을 가능성이 큽니다.",
                "if_changed": "거친 초안을 먼저 내놓는 작은 습관이 쌓여, 2027년 말에는 완성된 산출물과 실제 외부 피드백 이력이 눈에 띄게 늘어날 수 있습니다.",
                "what_could_invalidate": "예상치 못한 건강·가족 일정 변화나, 실제로 도구 자동화가 핵심 산출물 속도를 극적으로 끌어올리는 새로운 작업 유형이 등장하면 이 비교는 달라집니다.",
            },
            "closing_proposal": {
                "return_to_opening_cue": "3월의 그 토요일처럼 핵심 문서를 열기 전 설정 창으로 손이 갈 때, 이제는 그것을 '열심히 준비하는 신호'가 아니라 '불확실함을 피하려는 신호'로 알아볼 수 있습니다.",
                "first_person_draft": "핵심 과업 앞에서 도구 설정을 고치고 싶어질 때, 나는 설정 창 대신 15분 타이머를 켜고 거친 3문단 초안부터 써서, 불편함을 피하지 않고 완결로 나아가는 판단을 연습해 보겠다.",
                "framed_as_proposal_not_commitment": True,
            },
            "next_review_skill_note": {
                "cue": "사용자가 도구 튜닝이나 정리 작업을 '준비 과정'으로 설명할 때",
                "instruction": "준비 자체의 효용과 핵심 과업 회피 가능성을 나란히 묻고 날짜별 반례를 대조하라.",
                "anonymous_example": "3월 튜닝 vs 9월 거친 초안 돌파",
                "exception": "실제 반복 병목이 수치로 입증된 인프라 자동화 작업",
                "testing_limits": "provisional (untested outside this review)",
            },
        }
        return state, episodes, ir

    def _write_artifacts(self, state, episodes, ir):
        sp = self.root / "ices_state.json"
        ep = self.root / "episodes.jsonl"
        irp = self.root / "report_ir.json"
        eng.save_json(sp, state)
        ep.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in episodes) + "\n", encoding="utf-8")
        eng.save_json(irp, ir)
        return sp, ep, irp

    def test_11_verify_and_build_happy_path_with_visuals_and_mermaid(self):
        sp, ep, irp = self._write_artifacts(self.state, self.episodes, self.ir)
        out_html = self.root / "report_2026.html"
        rc = eng.main(["build", "--state", str(sp), "--episodes", str(ep), "--ir", str(irp), "--out", str(out_html)])
        self.assertEqual(rc, 0)
        self.assertTrue(out_html.exists())
        html_text = out_html.read_text(encoding="utf-8")
        # Offline invariant passes cleanly
        self.assertEqual(eng.verify_html_offline(html_text), [])
        # Inline SVGs present: timeline + 3 loops + 2027 bifurcation + custom quadrant + custom flow = 7 SVGs!
        self.assertEqual(html_text.count("<svg "), 7)
        # Derived Mermaid blocks present (loops + matrix + 2027 + custom quadrant + custom flow)
        self.assertIn("flowchart LR", html_text)
        self.assertIn("quadrantChart", html_text)
        # Value-neutral self-undermining badges present on BOTH practiced and aspired
        self.assertIn("자기방해적 숙련", html_text)
        self.assertIn("목표 잠식", html_text)
        # Mobile stacked matrix + desktop matrix both present
        self.assertIn("matrix-desktop", html_text)
        self.assertIn("matrix-mobile", html_text)
        # Engine-computed appendix stats present (including Gemini caveat & partial count)
        self.assertIn("time-gap estimated", html_text)
        self.assertIn("full:2 · partial:1", html_text)
        # State advanced to S4_BUILD
        st_after = eng.load_json(sp)
        self.assertEqual(st_after["stage"], "S4_BUILD")

    def test_12_fail_closed_blocks_partial_or_unread_citation(self):
        # Add an episode pointing to S-005 (which has read_status='partial') and cite it
        self.episodes.append({
            "scene_id": "E-20261005-01", "sample_id": "S-005", "date": "2026-10-05", "domain": "work",
            "attribution": {"who_proposed": "user", "who_acted": "user", "user_response": "accepted"},
            "rehearsed_behavior": "부분만 읽은 대화에서 추론한 행동",
            "observed_feedback": "미확인", "payoff_mechanism": "unknown", "evidence_status": "intention_only",
        })
        self.ir["practiced_experts"][0]["scene_ids"].append("E-20261005-01")
        sp, ep, irp = self._write_artifacts(self.state, self.episodes, self.ir)
        out_html = self.root / "blocked.html"
        rc = eng.main(["build", "--state", str(sp), "--episodes", str(ep), "--ir", str(irp), "--out", str(out_html)])
        self.assertEqual(rc, 2)
        self.assertFalse(out_html.exists())
        vrep = eng.verify_report(self.state, self.episodes, self.ir)
        self.assertTrue(any(e["code"] == "UNREAD_OR_PARTIAL_SAMPLE_CITED" for e in vrep["errors"]))

    def test_13_fail_closed_blocks_pii_leak_even_with_spaces_or_in_cited_quote(self):
        # Leak in IR with inserted spaces ("홍 길 동") AND leak in cited episode quote ("애자일랩")
        self.ir["year_narrative_draft"]["mid"] += " 이때 홍 길 동에게 메일을 보냈다."
        self.episodes[0]["quote_verified"] = "애자일랩 회의 준비 대신 설정만 고쳤다"
        redact_file = self.root / "redact.json"
        redact_file.write_text(json.dumps({"홍길동": "동료 A", "애자일랩": "고객사"}, ensure_ascii=False), encoding="utf-8")
        sp, ep, irp = self._write_artifacts(self.state, self.episodes, self.ir)
        out_html = self.root / "pii_blocked.html"
        rc = eng.main(["build", "--state", str(sp), "--episodes", str(ep), "--ir", str(irp), "--redact", str(redact_file), "--out", str(out_html)])
        self.assertEqual(rc, 2)
        self.assertFalse(out_html.exists())
        terms = eng.load_redaction_terms(redact_file)
        vrep = eng.verify_report(self.state, self.episodes, self.ir, redact_terms=terms)
        pii_errs = [e for e in vrep["errors"] if e["code"] == "PII_LEAK_DETECTED"]
        self.assertGreaterEqual(len(pii_errs), 2)

    def test_14_fail_closed_blocks_bad_valence_incomplete_matrix_and_missing_flags(self):
        self.ir["aspired_experts"][0]["valence"] = "super_hero"
        self.ir["matrix_3x3"].pop()  # missing pair
        self.ir["one_year_later_conditional"]["labeled_hypothetical"] = False
        self.ir["closing_proposal"]["framed_as_proposal_not_commitment"] = False
        self.ir["options"][1]["is_recommended"] = True  # now 2 recommended!
        vrep = eng.verify_report(self.state, self.episodes, self.ir)
        codes = {e["code"] for e in vrep["errors"]}
        self.assertFalse(vrep["ok"])
        self.assertIn("ASPIRED_BAD_VALENCE", codes)
        self.assertIn("MATRIX_INCOMPLETE", codes)
        self.assertIn("LATER_NOT_HYPOTHETICAL", codes)
        self.assertIn("CLOSING_NOT_PROPOSAL", codes)
        self.assertIn("OPTIONS_REC_COUNT", codes)

    def test_15_offline_html_verifier_catches_external_resources_and_missing_anchors(self):
        bad_html = '<html><head><link rel="stylesheet" href="https://cdn.example.com/a.css"><script src="https://cdn.jsdelivr.net/mermaid.js"></script></head><body>hi</body></html>'
        errs = eng.verify_html_offline(bad_html)
        codes = {e["code"] for e in errs}
        self.assertIn("EXTERNAL_SCRIPT", codes)
        self.assertIn("EXTERNAL_LINK", codes)
        self.assertIn("MISSING_HTML_ANCHOR", codes)

    def test_16_english_report_localization(self):
        self.ir["language"] = "en"
        html_text = eng.render_report_html(self.state, self.episodes, self.ir)
        self.assertIn('<html lang="en">', html_text)
        self.assertIn("What kind of expert was I actually becoming?", html_text)
        self.assertIn("Self-undermining", html_text)
        self.assertIn("Undermining", html_text)
        self.assertEqual(eng.verify_html_offline(html_text), [])

    def test_19_option_requires_first_action_seed_scene_both_scales_and_miss_meaning(self):
        opt = self.ir["options"][0]
        del opt["next_time_move"]["first_action"]
        del opt["what_to_watch"]["a_miss_means"]
        del opt["seed_scene"]
        del opt["self_image"]
        self.ir["options"][1]["sustainability"]["effort_at_cue"] = ""
        del self.ir["options"][2]["sustainability"]
        self.ir["options"][2]["seed_scene"] = {"scene_id": "E-29991231-01", "note": "없는 장면"}
        vrep = eng.verify_report(self.state, self.episodes, self.ir)
        found = {(e["code"], e["path"]) for e in vrep["errors"]}
        self.assertFalse(vrep["ok"])
        for expected in [
            ("OPTION_MOVE_FIELD", "options[0].next_time_move.first_action"),
            ("OPTION_WATCH_FIELD", "options[0].what_to_watch.a_miss_means"),
            ("OPTION_SEED_MISSING", "options[0].seed_scene"),
            ("OPTION_SELF_IMAGE_MISSING", "options[0].self_image"),
            ("OPTION_SUSTAIN_FIELD", "options[1].sustainability.effort_at_cue"),
            ("OPTION_SUSTAIN_MISSING", "options[2].sustainability"),
            ("SCENE_NOT_FOUND", "options[2].seed_scene.scene_id"),
        ]:
            self.assertIn(expected, found)

    def test_20_self_image_line_holds_only_the_users_own_words(self):
        # Endings offered without any words of the user are the skill's attribution, not the user's: blocked.
        self.ir["options"][2]["self_image"] = {"user_words": None, "source": None, "candidate_endings": ["쉴 줄 모르는 사람이다"]}
        # Words of the user say where they were said: a cited scene, or the reply in this review.
        self.ir["options"][1]["self_image"]["source"] = "somewhere"
        found = {(e["code"], e["path"]) for e in eng.verify_report(self.state, self.episodes, self.ir)["errors"]}
        self.assertIn(("OPTION_SELF_IMAGE_NOT_USERS", "options[2].self_image"), found)
        self.assertIn(("OPTION_SELF_IMAGE_SOURCE", "options[1].self_image.source"), found)

        _, _, ir_reply = self._make_valid_artifacts()
        ir_reply["options"][1]["self_image"]["source"] = "review_reply"
        self.assertTrue(eng.verify_report(self.state, self.episodes, ir_reply)["ok"])

        # A recommended option with no words of the user and no seed scene still builds; the one warning names the
        # missing seed scene, since an option without endings costs nothing.
        _, _, ir_thin = self._make_valid_artifacts()
        ir_thin["options"][0]["self_image"] = {"user_words": None, "source": None, "candidate_endings": []}
        ir_thin["options"][0]["seed_scene"] = {"scene_id": None, "note": "읽은 장면 가운데 없음"}
        vrep = eng.verify_report(self.state, self.episodes, ir_thin)
        self.assertTrue(vrep["ok"])
        self.assertEqual(
            {w["path"] for w in vrep["warnings"] if w["code"] == "OPTION_REC_UNGROUNDED"},
            {"options[0].seed_scene.scene_id"},
        )
        # The user's words are kept when no ending fits the open sentence: they are shown, no ending is offered,
        # and that costs the option nothing.
        _, _, ir_words_only = self._make_valid_artifacts()
        ir_words_only["options"][0]["self_image"]["candidate_endings"] = []
        vrep = eng.verify_report(self.state, self.episodes, ir_words_only)
        self.assertTrue(vrep["ok"])
        self.assertEqual(
            {w["path"] for w in vrep["warnings"] if w["code"] == "OPTION_REC_UNGROUNDED"},
            set(),
        )
        html_words_only = eng.render_report_html(self.state, self.episodes, ir_words_only)
        self.assertIn(eng._esc(ir_words_only["options"][0]["self_image"]["user_words"]), html_words_only)
        self.assertEqual(html_words_only.count(eng._esc(eng.SELF_IMAGE_NO_WORDS["ko"])), 1)
        _, _, ir_full = self._make_valid_artifacts()
        self.assertEqual([w for w in eng.verify_report(self.state, self.episodes, ir_full)["warnings"] if w["code"] == "OPTION_REC_UNGROUNDED"], [])

    def test_21_report_shows_first_action_seed_scene_both_scales_and_the_open_sentence(self):
        html_ko = eng.render_report_html(self.state, self.episodes, self.ir)
        o1 = self.ir["options"][0]
        for text in (
            o1["next_time_move"]["first_action"], o1["seed_scene"]["note"], o1["self_image"]["user_words"],
            o1["self_image"]["candidate_endings"][0], o1["sustainability"]["effort_at_cue"],
            o1["sustainability"]["occasions_in_record"], o1["what_to_watch"]["a_miss_means"],
        ):
            self.assertIn(eng._esc(text), html_ko)
        # The open sentence stands once per option and once more in the closing proposal; its blank is never filled.
        sentence_ko = eng._esc(eng.SELF_IMAGE_SENTENCE["ko"])
        self.assertIn("______", sentence_ko)
        self.assertEqual(html_ko.count(sentence_ko), len(self.ir["options"]) + 1)
        # An option with no words of the user says so instead of offering endings (O3 in the fixture).
        self.assertEqual(html_ko.count(eng._esc(eng.SELF_IMAGE_NO_WORDS["ko"])), 1)
        # The seed scene and the scene the user's words come from are linked like every other cited scene.
        self.assertIn('href="#scene-E-20260912-01"', html_ko)
        self.assertEqual(eng.verify_html_offline(html_ko), [])

        self.ir["language"] = "en"
        html_en = eng.render_report_html(self.state, self.episodes, self.ir)
        self.assertEqual(html_en.count(eng._esc(eng.SELF_IMAGE_SENTENCE["en"])), len(self.ir["options"]) + 1)
        self.assertIn("First time only", html_en)
        self.assertEqual(eng.verify_html_offline(html_en), [])

    def test_22_option_may_stand_on_life_outside_work_alone(self):
        self.assertEqual(self.ir["options"][2]["linked_ids"], [eng.NON_WORK_LINK])
        self.assertTrue(eng.verify_report(self.state, self.episodes, self.ir)["ok"])
        html_text = eng.render_report_html(self.state, self.episodes, self.ir)
        # The option's badge names life outside work and leads to that section, instead of borrowing a work label.
        self.assertIn('<a class="badge badge-neutral" href="#non-work"', html_text)
        # It may also stand beside expert ids.
        self.ir["options"][2]["linked_ids"] = ["P1", eng.NON_WORK_LINK]
        self.assertTrue(eng.verify_report(self.state, self.episodes, self.ir)["ok"])
        self.ir["options"][2]["linked_ids"] = ["X9"]
        codes = {e["code"] for e in eng.verify_report(self.state, self.episodes, self.ir)["errors"]}
        self.assertIn("OPTION_BAD_LINKS", codes)

    def test_23_recommended_move_is_previewed_under_the_opening_scene(self):
        html_text = eng.render_report_html(self.state, self.episodes, self.ir)
        rec = next(o for o in self.ir["options"] if o["is_recommended"])
        self.assertIn("first-move", eng.REQUIRED_HTML_ANCHORS)
        start = html_text.index('id="first-move"')
        self.assertLess(html_text.index('class="card opening"'), start)
        self.assertLess(start, html_text.index('id="q1-practiced"'))
        card = html_text[start:html_text.index('aria-label="Overview"')]
        for text in (
            rec["heading_judgment"], rec["why_care"], rec["next_time_move"]["trigger"],
            rec["next_time_move"]["observable_action"], rec["next_time_move"]["first_action"],
            rec["what_to_watch"]["stop_or_adjust_rule"],
        ):
            self.assertIn(eng._esc(text), card)
        self.assertIn('href="#options"', card)
        self.assertEqual(eng.verify_html_offline(html_text), [])

    def test_24_options_heading_claims_no_count(self):
        self.ir["options"] = self.ir["options"][:2]
        self.assertTrue(eng.verify_report(self.state, self.episodes, self.ir)["ok"])
        html_text = eng.render_report_html(self.state, self.episodes, self.ir)
        for claim in ("3가지 대안", "Three Alternatives", "3 Options"):
            self.assertNotIn(claim, html_text)

    def test_25_first_action_says_why_it_is_done_once(self):
        # The note names the aim (the user's self-image getting better) after every first action, whether or not
        # the option offers an ending for the open sentence.
        self.assertIn("self-image", eng.FIRST_ACTION_NOTE["en"])
        self.assertIn("자기 이미지", eng.FIRST_ACTION_NOTE["ko"])
        self.assertFalse(hasattr(eng, "FIRST_ACTION_NOTE_PLAIN"))
        with_ending = [bool(o["self_image"]["candidate_endings"]) for o in self.ir["options"]]
        self.assertIn(True, with_ending)
        self.assertIn(False, with_ending)
        for lang in ("ko", "en"):
            self.ir["language"] = lang
            html_text = eng.render_report_html(self.state, self.episodes, self.ir)
            # each option card, and the card under the opening scene
            self.assertEqual(html_text.count(eng._esc(eng.FIRST_ACTION_NOTE[lang])), len(self.ir["options"]) + 1)

    def _scene_cited_nowhere_else(self):
        """This scene IS a second fully read scene of sample S-003 that the fixture's IR cites nowhere."""
        return {
            "scene_id": "E-20260912-02", "sample_id": "S-003", "date": "2026-09-12", "domain": "work",
            "attribution": {"who_proposed": "user", "who_acted": "user", "user_response": "accepted"},
            "rehearsed_behavior": "초안을 보낸 뒤 답을 기다리는 동안 설정 파일을 열지 않고 다음 장 목차를 적음",
            "observed_feedback": "다음 장 목차가 그날 저녁에 완성됨",
            "payoff_mechanism": "progress", "evidence_status": "observed_outcome",
            "quote_verified": "설정은 나중에, 목차부터",
        }

    def _built_html(self, ir):
        """The built HTML IS what the engine's build command writes for the fixture's state, these episodes and this IR."""
        sp, ep, irp = self._write_artifacts(self.state, self.episodes, ir)
        out_html = self.root / "built.html"
        rc = eng.main(["build", "--state", str(sp), "--episodes", str(ep), "--ir", str(irp), "--out", str(out_html)])
        self.assertEqual(rc, 0)
        return out_html.read_text(encoding="utf-8")

    def test_26_key_findings_are_checked_and_printed_between_opening_and_first_move(self):
        self.episodes.append(self._scene_cited_nowhere_else())
        on_two_scenes = {
            "finding": "3월과 9월, 같은 모호한 초안 앞에서 한 번은 설정 창을, 한 번은 다음 장 목차를 먼저 열었습니다.",
            "scene_ids": ["E-20260314-01", "E-20260912-02"],
            "figure": None,
            "question": "9월 그날에는 무엇이 설정 창보다 먼저 손을 끌었을까요?",
        }
        on_a_figure = {
            "finding": "읽은 장면 다섯 개 가운데 네 개가 일하는 장면이었습니다.",
            "scene_ids": [],
            "figure": "5개 중 4개 (읽은 장면 전체를 센 것)",
            "question": None,
        }

        def problems(key_findings):
            _, _, ir = self._make_valid_artifacts()
            ir["key_findings"] = key_findings
            return {(e["code"], e["path"]) for e in eng.verify_report(self.state, self.episodes, ir)["errors"]}

        self.assertIn(("FINDINGS_TYPE", "key_findings"), problems({"finding": "목록이 아님"}))
        self.assertIn(("FINDINGS_TOO_MANY", "key_findings"), problems([on_two_scenes, on_a_figure, on_two_scenes, on_a_figure]))
        found = problems([
            "목록 안의 문자열",
            {"scene_ids": ["E-20260314-01", "E-20260912-02"], "figure": None, "question": None},
            {"finding": "장면 하나와 없는 장면 하나에 기댄 문장", "scene_ids": ["E-20260314-01", "E-29991231-01"], "figure": "", "question": 7},
        ])
        for expected in [
            ("FINDING_TYPE", "key_findings[0]"),
            ("FINDING_EMPTY", "key_findings[1].finding"),
            ("FINDING_NO_BASIS", "key_findings[2]"),
            ("FINDING_QUESTION", "key_findings[2].question"),
            ("SCENE_NOT_FOUND", "key_findings[2].scene_ids[1]"),
        ]:
            self.assertIn(expected, found)
        self.assertEqual(problems([on_two_scenes, on_a_figure]), set())

        # An absent key, null or [] is valid, with no error and no warning, and prints no findings card.
        _, _, ir_without = self._make_valid_artifacts()
        _, _, ir_null = self._make_valid_artifacts()
        ir_null["key_findings"] = None
        _, _, ir_empty = self._make_valid_artifacts()
        ir_empty["key_findings"] = []
        for ir in (ir_without, ir_null, ir_empty):
            vrep = eng.verify_report(self.state, self.episodes, ir)
            self.assertEqual((vrep["errors"], vrep["warnings"]), ([], []))
            self.assertNotIn('id="findings"', self._built_html(ir))

        # Two findings build, and their card stands between the opening scene and the recommended move.
        self.ir["key_findings"] = [on_two_scenes, on_a_figure]
        html_text = self._built_html(self.ir)
        self.assertEqual(html_text.count('id="findings"'), 1)
        findings_at = html_text.index('id="findings"')
        first_move_at = html_text.index('id="first-move"')
        self.assertLess(html_text.index('class="card opening"'), findings_at)
        self.assertLess(findings_at, first_move_at)
        card = html_text[findings_at:first_move_at]
        self.assertIn("발견 — 기록을 나란히 놓으니 보이는 것", card)
        for text in (on_two_scenes["finding"], on_two_scenes["question"], on_a_figure["finding"], on_a_figure["figure"], "수치", "남는 질문"):
            self.assertIn(eng._esc(text), card)
        self.assertIn('href="#scene-E-20260912-02"', card)
        # The scene that only a finding cites has its row in the appendix scene index.
        self.assertIn('id="scene-E-20260912-02"', html_text)
        html_en = eng.render_report_html(self.state, self.episodes, {**self.ir, "language": "en"})
        self.assertIn("Findings — What the Records Show Side by Side", html_en)

        # A finding that cites a partly read sample is blocked like any other citation.
        self.episodes.append({
            "scene_id": "E-20261005-01", "sample_id": "S-005", "date": "2026-10-05", "domain": "work",
            "attribution": {"who_proposed": "user", "who_acted": "user", "user_response": "accepted"},
            "rehearsed_behavior": "부분만 읽은 대화에서 추론한 행동",
            "observed_feedback": "미확인", "payoff_mechanism": "unknown", "evidence_status": "intention_only",
        })
        self.assertIn(
            ("UNREAD_OR_PARTIAL_SAMPLE_CITED", "key_findings[0].scene_ids[1]"),
            problems([{**on_two_scenes, "scene_ids": ["E-20260314-01", "E-20261005-01"]}]),
        )

    def test_27_opening_scene_may_stand_beside_a_second_scene(self):
        self.episodes.append(self._scene_cited_nowhere_else())
        html_alone = eng.render_report_html(self.state, self.episodes, self.ir)
        self.ir["opening_scene"]["paired_scene_id"] = None
        self.assertTrue(eng.verify_report(self.state, self.episodes, self.ir)["ok"])
        self.assertEqual(eng.render_report_html(self.state, self.episodes, self.ir), html_alone)

        self.ir["opening_scene"]["paired_scene_id"] = "E-20260912-02"
        self.assertTrue(eng.verify_report(self.state, self.episodes, self.ir)["ok"])
        html_text = eng.render_report_html(self.state, self.episodes, self.ir)
        card_at = html_text.index('class="card opening"')
        badge_row = html_text[card_at:html_text.index("</div>", card_at)]
        opening_pill_at = badge_row.index('<a class="scene-pill" href="#scene-E-20260314-01"')
        paired_pill_at = badge_row.index('<a class="scene-pill" href="#scene-E-20260912-02"')
        self.assertLess(opening_pill_at, paired_pill_at)
        self.assertEqual(badge_row[badge_row.index("</a>", opening_pill_at) + len("</a>"):paired_pill_at].strip(), "")
        self.assertIn('id="scene-E-20260912-02"', html_text)
        self.assertEqual(eng.verify_html_offline(html_text), [])

        for paired, code in (("E-29991231-01", "SCENE_NOT_FOUND"), ("E-20260314-01", "OPENING_PAIR_SAME")):
            self.ir["opening_scene"]["paired_scene_id"] = paired
            found = {(e["code"], e["path"]) for e in eng.verify_report(self.state, self.episodes, self.ir)["errors"]}
            self.assertIn((code, "opening_scene.paired_scene_id"), found)

    def test_28_each_scene_card_is_printed_once(self):
        shared = "E-20260912-01"
        p1, p2, p3 = self.ir["practiced_experts"]
        a1, a2 = self.ir["aspired_experts"]
        nw = self.ir["non_work_life"]
        # Listed by two practiced experts (twice by the first), an aspired expert and life outside work.
        p1["scene_ids"] = ["E-20260314-01", shared, shared]
        self.assertIn(shared, p3["scene_ids"])
        self.assertIn(shared, a1["scene_ids"])
        nw["scene_ids"] = ["E-20261102-01", shared]
        self.assertTrue(eng.verify_report(self.state, self.episodes, self.ir)["ok"])
        html_text = eng.render_report_html(self.state, self.episodes, self.ir)

        # The card stands once, in the first practiced expert's card: the first place in reading order that lists it.
        self.assertEqual(html_text.count(f'id="card-{shared}"'), 1)
        card_at = html_text.index(f'id="card-{shared}"')
        self.assertLess(html_text.index(f"<h3>{eng._esc(p1['label'])}</h3>"), card_at)
        self.assertLess(card_at, html_text.index(f"<h3>{eng._esc(p2['label'])}</h3>"))
        # Each later place links to that card in its "shown above" line.
        later_places = [
            html_text[html_text.index(f"<h3>{eng._esc(p3['label'])}</h3>"):html_text.index('id="q2-aspired"')],
            html_text[html_text.index(f"<h3>{eng._esc(a1['label'])}</h3>"):html_text.index(f"<h3>{eng._esc(a2['label'])}</h3>")],
            html_text[html_text.index('id="non-work"'):html_text.index('id="year-story"')],
        ]
        for place in later_places:
            self.assertIn(f'href="#card-{shared}"', place)
            self.assertIn("앞에서 본 장면:", place)
        self.assertEqual(html_text.count(f'href="#card-{shared}"'), len(later_places))
        # Every scene those three sections cite has exactly one card, and no card id occurs twice.
        cited = {sid for item in self.ir["practiced_experts"] + self.ir["aspired_experts"] + [nw] for sid in item["scene_ids"]}
        for sid in cited:
            self.assertEqual(html_text.count(f'id="card-{eng._esc(sid)}"'), 1, sid)
        card_ids = re.findall(r'id="card-([^"]*)"', html_text)
        self.assertEqual(len(card_ids), len(set(card_ids)))
        self.assertEqual(set(card_ids), cited)
        self.assertEqual(eng.verify_html_offline(html_text), [])
        html_en = eng.render_report_html(self.state, self.episodes, {**self.ir, "language": "en"})
        self.assertIn(f'Shown above: <a class="scene-pill" href="#card-', html_en)

    def test_29_empty_coverage_table_and_empty_timeline_are_left_out(self):
        timeline_label = {"ko": "월별 활동 및 기록 공백 분포", "en": "Monthly Activity & Coverage Gaps"}
        coverage_heading = {"ko": "플랫폼별 모수·표집·완독 집계", "en": "Source Coverage & Read Completion"}
        no_counts = {"ko": "이 실행의 상태 파일에는 소스별 집계가 없습니다.", "en": "This run's state file holds no per-source counts."}
        # A run without an export (Method B) holds no platforms, no sampling and no manifest.
        state_b = {"method": "B_SEARCH"}
        self.assertTrue(eng.verify_report(state_b, self.episodes, self.ir)["ok"])
        for lang in ("ko", "en"):
            self.ir["language"] = lang
            html_b = eng.render_report_html(state_b, self.episodes, self.ir)
            self.assertNotIn("<tbody></tbody>", html_b)
            self.assertIn(f"<h3>{coverage_heading[lang]}", html_b)
            self.assertIn(eng._esc(no_counts[lang]), html_b)
            self.assertNotIn(eng._esc(timeline_label[lang]), html_b)
            self.assertEqual(eng.verify_html_offline(html_b), [])
            html_a = eng.render_report_html(self.state, self.episodes, self.ir)
            self.assertIn("full:2 · partial:1", html_a)
            self.assertIn(eng._esc(timeline_label[lang]), html_a)
            self.assertNotIn(eng._esc(no_counts[lang]), html_a)
        # Sources whose counts are all zero draw no timeline either.
        zero_counts = {**self.state, "platforms": {plat: {**info, "month_distribution": {}} for plat, info in self.state["platforms"].items()}}
        self.assertEqual(eng.render_activity_timeline_svg(zero_counts, self.episodes, True), "")
        self.assertNotEqual(eng.render_activity_timeline_svg(self.state, self.episodes, True), "")

    def test_30_no_ending_costs_the_recommended_option_nothing(self):
        rec = self.ir["options"][0]
        self.assertTrue(rec["is_recommended"])
        self.assertTrue(eng._is_non_empty_str(rec["self_image"]["user_words"]))
        rec["self_image"]["candidate_endings"] = []
        vrep = eng.verify_report(self.state, self.episodes, self.ir)
        self.assertTrue(vrep["ok"])
        self.assertEqual([w for w in vrep["warnings"] if w["code"] == "OPTION_REC_UNGROUNDED"], [])
        for lang in ("ko", "en"):
            self.ir["language"] = lang
            html_text = eng.render_report_html(self.state, self.episodes, self.ir)
            self.assertEqual(html_text.count(eng._esc(eng.FIRST_ACTION_NOTE[lang])), len(self.ir["options"]) + 1)
        rec["seed_scene"]["scene_id"] = None
        vrep = eng.verify_report(self.state, self.episodes, self.ir)
        self.assertTrue(vrep["ok"])
        self.assertEqual(
            [w["path"] for w in vrep["warnings"] if w["code"] == "OPTION_REC_UNGROUNDED"],
            ["options[0].seed_scene.scene_id"],
        )



    def test_31_blank_line_starts_a_paragraph_and_closing_badge_keeps_the_polite_voice(self):
        html_before = eng.render_report_html(self.state, self.episodes, self.ir)
        self.assertNotIn("당신의 몫", html_before)

        self.ir["opening_scene"]["narrative"] = "First part of the scene.\n\nSecond part of the scene."
        self.ir["non_work_life"]["summary"] = "Life outside work, one.\n \nLife outside work, two."
        self.assertTrue(eng.verify_report(self.state, self.episodes, self.ir)["ok"])
        html_text = eng.render_report_html(self.state, self.episodes, self.ir)
        self.assertIn("<p>First part of the scene.</p><p>Second part of the scene.</p>", html_text)
        self.assertIn("<p>Life outside work, one.</p><p>Life outside work, two.</p>", html_text)
        self.assertEqual(eng.verify_html_offline(html_text), [])

    def test_32_scene_from_calendar_mail_or_the_users_account_needs_no_sampled_conversation(self):
        # Under an export (Method A) a calendar entry is no line of any sampled conversation.
        self.assertEqual(self.state.get("method", "A_EXPORT"), "A_EXPORT")
        note = "Google Calendar entry, read through the connector"
        self.episodes.append({
            "scene_id": "E-20260214-01", "date": "2026-02-14", "domain": "non_work",
            "source": "calendar", "source_note": note,
            "attribution": {"who_proposed": "user", "who_acted": "user", "user_response": "accepted"},
            "rehearsed_behavior": "가족 행사에 사흘을 비워 두셨습니다.",
            "observed_feedback": "미확인", "payoff_mechanism": "unknown", "evidence_status": "intention_only",
            "quote_verified": "가족 행사",
        })
        self.ir["practiced_experts"][0]["scene_ids"].append("E-20260214-01")
        self.assertTrue(eng.verify_report(self.state, self.episodes, self.ir)["ok"])
        for lang, label in (("ko", "캘린더"), ("en", "calendar")):
            self.ir["language"] = lang
            html_text = eng.render_report_html(self.state, self.episodes, self.ir)
            self.assertIn(f"[{label} · non_work · intention_only]", html_text)
            self.assertIn(f"{label} / <code>-</code>", html_text)
            self.assertIn(note, html_text)
            self.assertNotIn("E-20260214-01 (", html_text)
            self.assertEqual(eng.verify_html_offline(html_text), [])
        # It says how it is known, and it names a source the engine knows.
        del self.episodes[-1]["source_note"]
        codes = {e["code"] for e in eng.verify_report(self.state, self.episodes, self.ir)["errors"]}
        self.assertIn("EPISODE_SOURCE_NOTE_MISSING", codes)
        self.episodes[-1].update({"source": "diary", "source_note": note})
        codes = {e["code"] for e in eng.verify_report(self.state, self.episodes, self.ir)["errors"]}
        self.assertIn("EPISODE_BAD_SOURCE", codes)
        # A scene from an AI conversation still has to point at a sampled conversation.
        self.episodes[-1]["source"] = "ai_chat"
        codes = {e["code"] for e in eng.verify_report(self.state, self.episodes, self.ir)["errors"]}
        self.assertIn("EPISODE_UNKNOWN_SAMPLE", codes)

    def test_33_report_names_the_period_it_covers_not_a_fixed_year(self):
        for start, end, title, opts in (
            ("2031-01-01", "2031-12-31", "2031 Year in Review", ("End of 2031 Fork", "A Conditional View of the End of 2032")),
            ("2030-09-01", "2031-08-31", "2030–2031 Year in Review", ("Aug 2031 Fork", "A Conditional View of Aug 2032")),
        ):
            state = {**self.state, "period": {"start": start, "end": end, "cutoff": end, "tz": "UTC"}}
            state["platforms"] = {"chatgpt": {"month_distribution": {start[:7]: 2, end[:7]: 3}}}
            self.ir["language"] = "en"
            html_text = eng.render_report_html(state, self.episodes, self.ir)
            engine_text = re.sub("|".join(re.escape(eng._esc(v)) for v in self.ir["one_year_later_conditional"].values() if isinstance(v, str)), "", html_text)
            self.assertIn(f"<title>{title}", html_text)
            for label in opts:
                self.assertIn(label, engine_text)
            self.assertNotIn("End of 2026", engine_text)
            self.assertNotIn("End of 2027", engine_text)
            self.assertIn(f"<title>chatgpt {end[:7]}: 3</title>", html_text)
            self.assertEqual(eng.verify_html_offline(html_text), [])
        # A state without a period (Method B) takes the year of its scenes.
        self.assertEqual(eng.review_period({"method": "B_SEARCH"}, self.episodes), ("2026-01-01", "2026-12-31"))
        # Files written before v1.3.2 name the year in the key.
        old_ir = {k: v for k, v in self.ir.items() if k != "one_year_later_conditional"}
        old_ir["end_of_2027_conditional"] = self.ir["one_year_later_conditional"]
        self.assertEqual(eng.verify_report(self.state, self.episodes, old_ir)["errors"], [])
        self.assertIn(eng._esc(old_ir["end_of_2027_conditional"]["if_changed"]), eng.render_report_html(self.state, self.episodes, old_ir))

    def test_34_period_defaults_follow_the_calendar(self):
        self.assertEqual([eng.default_review_year(dt.date(*d)) for d in ((2026, 12, 23), (2027, 1, 5), (2027, 6, 30), (2027, 7, 1))], [2026, 2026, 2026, 2027])

        def period(**given):
            args = argparse.Namespace(**{**dict(year=None, start=None, end=None, cutoff=None, tz="UTC"), **given})
            eng.resolve_period_args(args)
            return args.start, args.end

        self.assertEqual(period(year=2024), ("2024-01-01", "2024-12-31"))
        self.assertEqual(period(cutoff="2025-11-30"), ("2025-01-01", "2025-12-31"))
        self.assertEqual(period(start="2024-09-01", end="2025-08-31"), ("2024-09-01", "2025-08-31"))
        for bad in (dict(cutoff="2024-05-01", year=2025), dict(start="2025-13-01"), dict(tz="New York"), dict(year=2999)):
            with self.assertRaises(eng.UsageError):
                period(**bad)

    def test_35_a_name_list_that_cannot_be_used_stops_the_build(self):
        sp, ep, irp = self._write_artifacts(self.state, self.episodes, self.ir)
        out_html = self.root / "names.html"
        build = ["build", "--state", str(sp), "--episodes", str(ep), "--ir", str(irp), "--out", str(out_html)]
        empty, short = self.root / "empty.json", self.root / "short.json"
        empty.write_text("[]", encoding="utf-8")
        short.write_text('["홍길동", "김"]', encoding="utf-8")
        for bad in (self.root / "no_such_file.json", empty, short):
            self.assertEqual(eng.main([*build, "--redact", str(bad)]), 2)
            self.assertFalse(out_html.exists())

    def test_36_names_are_found_in_every_form_the_report_prints(self):
        self.state["manifest"][0]["title"] = "Feedback for Tim O'Brien"
        errs = eng.verify_report(self.state, self.episodes, self.ir, redact_terms=["O\u2019Brien"])["errors"]
        self.assertEqual([e["code"] for e in errs], ["PII_LEAK_DETECTED"])
        self.assertIn("source_note", errs[0]["message"])
        page = eng.render_report_html(self.state, self.episodes, self.ir)
        self.assertIn("O&#x27;Brien", page)
        self.assertIn("HTML_PII_LEAK", [e["code"] for e in eng.verify_html_offline(page, redact_terms=["O'Brien"])])
        self.episodes[0]["source_note"] = "feedback on a colleague's draft"
        self.assertEqual(eng.verify_report(self.state, self.episodes, self.ir, redact_terms=["O'Brien"])["errors"], [])
        # A Korean name stored letter by letter, as macOS file names are.
        self.assertEqual(eng._find_pii_hits_in_text(unicodedata.normalize("NFD", "홍길동 님"), ["홍길동"]), ["홍길동"])
        # Names that are also words of the page's own styles do not block it.
        self.state["manifest"][0]["title"] = "-"
        page = eng.render_report_html(self.state, self.episodes, self.ir)
        self.assertEqual(eng.verify_html_offline(page, redact_terms=["Strong", "Block"]), [])

    def test_37_a_quote_must_stand_in_the_message_word_for_word(self):
        said = "Honestly, I **said yes** on the spot,\nand it\u2019s already hurting the schedule. I wanted to say no."
        for quote in ("I said yes on the spot, and it's already hurting the schedule", "honestly, I said yes … already hurting the schedule.", "\u201cI wanted to say no\u201d"):
            self.assertTrue(eng.quote_in_message(quote, said), quote)
        for quote in ("I said no on the spot", "already hurting the schedule … I said yes on the spot", "I … no", "...", ""):
            self.assertFalse(eng.quote_in_message(quote, said), quote)

    def test_38_takeout_dates_in_other_languages_and_orders(self):
        tz = eng.resolve_timezone("+02:00")
        at = dt.datetime(2026, 3, 14, 17, 15, tzinfo=dt.timezone.utc)
        for text, zone_hours in (
            ("14 Mar 2026, 17:15:00 GMT", 0), ("Mar 14, 2026, 5:15:00\u202fPM UTC", 0), ("14.03.2026, 17:15:00 MEZ", 1),
            ("14 mars 2026, 17:15:00 CET", 1), ("14 mar 2026, 17:15:00 CET", 1), ("14 de mar. de 2026, 17:15:00 GMT-3", -3),
            ("14 mrt 2026, 17:15:00 CET", 1), ("14 мар. 2026 г., 17:15:00 GMT+3", 3), ("2026/03/14 17:15:00 JST", 9),
            ("2026年3月14日 17:15:00 CST", 2), ("2026年3月14日 下午5:15:00 GMT+8", 8), ("14/03/2026, 17:15:00 CET", 1),
            ("14 Mar 2026, 17.15.00 WIB", 2), ("17:15:00, 14 thg 3, 2026 GMT+7", 7), ("2026. 3. 14. 오후 5:15:00 KST", 9),
        ):
            self.assertEqual(eng.parse_timestamp(text, default_tz=tz), at - dt.timedelta(hours=zone_hours), text)
        # Two readings, not a date, or a sentence that holds a date: left undated.
        for text in ("03/04/2026, 17:15:00 GMT", "31.02.2026, 17:15:00 MEZ", "Meet me on 14 Mar 2026, 17:15:00 at the station", "14 Mar 2026", "17:15:00"):
            self.assertIsNone(eng.parse_timestamp(text, default_tz=tz), text)
        # What stays undated is reported, not dropped in silence.
        page = self.root / "MyActivity.html"
        page.write_text('<div class="outer-cell"><div class="header-cell"><p>Gemini Apps</p></div><div class="content-cell">Prompted Plan my week<br>03/04/2026, 17:15:00 GMT<br><p>Sure.</p></div></div>', encoding="utf-8")
        warns = eng.input_warnings(eng.load_inputs([str(page)], tz=tz))
        self.assertEqual([(w["code"], w["records"]) for w in warns], [("GEMINI_DATES_NOT_READ", 1)])

    def test_39_unusable_inputs_stop_prepare_and_catalogue(self):
        conv = json.dumps([_make_chatgpt_conv(f"c{i}", "chat", [("user", _utc_ts(2026, 3, 1 + i), ["hello " * 50]), ("assistant", _utc_ts(2026, 3, 1 + i, 13), ["hi"])]) for i in range(6)])
        good, damaged, not_zip, empty = (self.root / n for n in ("good.zip", "damaged.zip", "not.zip", "empty.zip"))
        for path, member, text in ((good, "conversations.json", conv), (damaged, "conversations.json", conv), (empty, "user.json", "{}")):
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr(member, text)
        raw = bytearray(damaged.read_bytes())
        raw[80:140] = bytes(60)
        damaged.write_bytes(raw)
        not_zip.write_bytes(b"hello")
        bundle, state = self.root / "bundle.json", self.root / "st.json"
        when = ["--cutoff", "2026-12-20", "--tz", "UTC"]
        for bad in (self.root / "missing.zip", not_zip, damaged, empty):
            self.assertEqual(eng.main(["prepare", str(bad), "--out", str(bundle), *when]), 2, bad)
            self.assertEqual(eng.main(["catalogue", str(bad), "--state", str(state), *when]), 2, bad)
            self.assertEqual(eng.main(["inspect", str(bad), *when]), 0, bad)
        self.assertEqual(eng.main(["prepare", str(good), "--out", str(bundle), "--year", "2024", "--tz", "UTC"]), 2)
        self.assertFalse(bundle.exists() or state.exists())
        self.assertEqual(eng.main(["prepare", str(good), "--out", str(bundle), *when]), 0)
        self.assertTrue(bundle.exists())

    def test_40_chunks_read_side_by_side_are_all_recorded(self):
        export, state = self.root / "conversations.json", self.root / "side.json"
        export.write_text(json.dumps([_make_chatgpt_conv(f"c{i}", "chat", [("user", _utc_ts(2026, 3, 1 + i), ["line of text\n" * 1900]), ("assistant", _utc_ts(2026, 3, 1 + i, 13), ["ok"])]) for i in range(4)]), encoding="utf-8")
        self.assertEqual(eng.main(["catalogue", str(export), "--state", str(state), "--cutoff", "2026-12-20", "--tz", "UTC"]), 0)
        self.assertEqual(eng.main(["sample", "--state", str(state), "--ratio", "1"]), 0)
        procs = [
            subprocess.Popen([sys.executable, "-B", eng.__file__, "read", "--state", str(state), "--sample-id", f"S-00{s}", "--chunk", str(c)], stdout=subprocess.DEVNULL)
            for s in (1, 2, 3, 4) for c in (0, 1, 2)  # two for the long message, one for the answer
        ]
        self.assertEqual([p.wait() for p in procs], [0] * 12)
        self.assertEqual([m["read_status"] for m in eng.load_json(state)["manifest"]], ["full"] * 4)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["conversations.json", "side.json"])


class TestIcesEnginePhase4E2E(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.pkg_dir = Path(__file__).resolve().parent.parent if Path(__file__).resolve().parent.name == "tests" else Path("expert-gap-review")

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_17_full_e2e_dry_run_on_demo_exports_and_curved_flow_svg(self):
        # The demo exports are folders, not .zip files: skill upload pages refuse a zip inside the package zip.
        ex = self.pkg_dir / "examples"
        inputs = [
            str(ex / "demo_chatgpt_export"),
            str(ex / "demo_claude_export"),
            str(ex / "demo_gemini_takeout"),
        ]
        state_p = self.root / "e2e_state.json"
        ep_p = self.root / "e2e_episodes.jsonl"
        ir_p = self.root / "e2e_ir.json"
        out_html = self.root / "e2e_report_2026.html"

        self.assertEqual(eng.main(["catalogue", *inputs, "--state", str(state_p), "--cutoff", "2026-12-20", "--tz", "Asia/Seoul"]), 0)
        self.assertEqual(eng.main(["sample", "--state", str(state_p), "--seed", "2026", "--ratio", "1.0", "--max-sample", "10"]), 0)
        st = eng.load_json(state_p)
        self.assertEqual(len(st["manifest"]), 9)

        for m in st["manifest"]:
            sid = m["sample_id"]
            chunk_idx = 0
            while True:
                proc = subprocess.run(
                    [sys.executable, str(Path(eng.__file__)), "read", "--state", str(state_p), "--sample-id", sid, "--chunk", str(chunk_idx)],
                    capture_output=True, text=True, encoding="utf-8", check=True,
                )
                out = json.loads(proc.stdout)
                if not out["remaining_chunks"]:
                    self.assertEqual(out["read_status"], "full")
                    break
                chunk_idx = out["remaining_chunks"][0]

        st_after_read = eng.load_json(state_p)
        self.assertTrue(all(m["read_status"] == "full" for m in st_after_read["manifest"]))

        sid_by_tid = {m["thread_id"]: m["sample_id"] for m in st_after_read["manifest"]}
        gem_sids = [m["sample_id"] for m in st_after_read["manifest"] if m["platform"] == "gemini" and m["rep_date"] == "2026-11-02"]
        self.assertEqual(len(gem_sids), 1)

        episodes = [
            {
                "scene_id": "E-1", "sample_id": sid_by_tid["demo-cg-1"], "date": "2026-03-14", "domain": "work",
                "attribution": {"who_proposed": "user", "who_acted": "user", "user_response": "accepted"},
                "rehearsed_behavior": "기획서 대신 에디터 단축키를 3시간 수정함",
                "observed_feedback": "기획서 다음 주로 연기", "payoff_mechanism": "relief_escape",
                "evidence_status": "observed_outcome", "quote_verified": "Another day gone: three hours polishing config files instead of writing.",
            },
            {
                "scene_id": "E-2", "sample_id": sid_by_tid["demo-cl-1"], "date": "2026-09-12", "domain": "work",
                "attribution": {"who_proposed": "user", "who_acted": "user", "user_response": "accepted"},
                "rehearsed_behavior": "거친 초안을 먼저 공유해 피드백 확보",
                "observed_feedback": "3일 만에 핵심 장 완성", "payoff_mechanism": "progress",
                "evidence_status": "observed_outcome", "quote_verified": "Got feedback on the draft and finished the key chapter in three days!",
            },
            {
                "scene_id": "E-3", "sample_id": gem_sids[0], "date": "2026-11-02", "domain": "non_work",
                "attribution": {"who_proposed": "user", "who_acted": "user", "user_response": "accepted"},
                "rehearsed_behavior": "계획표 없이 가족과 산책",
                "observed_feedback": "머리가 맑아짐", "payoff_mechanism": "enjoyment",
                "evidence_status": "observed_outcome", "quote_verified": "Went for a walk with my family this weekend with no plan at all, and my head feels clear",
            },
        ]
        ep_p.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in episodes) + "\n", encoding="utf-8")

        ir = {
            "language": "ko",
            "opening_scene": {"scene_id": "E-1", "narrative": "3월의 단축키 튜닝 장면으로 한 해를 엽니다."},
            "practiced_experts": [{
                "id": "P1", "label": "생산적 회피 전문가", "valence": "self_undermining",
                "one_line_summary": "어려운 결정 앞에서 도구 튜닝으로 안도감을 얻었습니다.",
                "reinforcement_loop": {"cue": "모호한 착수", "behavior": "단축키 수정", "immediate_payoff": "안도감", "accumulated_skill": "정교한 회피"},
                "scene_ids": ["E-1"], "counterexample": {"scene_id": "E-2", "note": "9월 돌파 반례 존재."},
            }],
            "aspired_experts": [{
                "id": "A1", "label": "산출물 완결자", "valence": "beneficial",
                "one_line_summary": "거친 초안이라도 끝까지 완결하길 원했습니다.",
                "evidence_basis": "stated_at_time", "scene_ids": ["E-2"], "competing_reading": "단기 마감 압박일 수 있음.",
            }],
            "matrix_3x3": [{
                "practice_id": "P1", "aspiration_id": "A1", "relation": "undermining",
                "reason": "도구 튜닝이 초안 시간을 직접 잠식함.", "limit": "장기 효율 이득은 미관측.",
            }],
            "custom_visuals": [{
                "kind": "flow", "title": "분기 흐름", "caption": "n1에서 n3로 건너뛰는 호(arc) 확인",
                "linked_scene_ids": ["E-1", "E-2"],
                "spec": {
                    "nodes": [{"id": "n1", "label": "시작"}, {"id": "n2", "label": "회피"}, {"id": "n3", "label": "돌파"}],
                    "edges": [{"from": "n1", "to": "n2", "label": "지연"}, {"from": "n1", "to": "n3", "label": "9월 돌파"}],
                },
            }],
            "non_work_life": {"summary": "11월 무계획 산책이 온전한 회복으로 남았습니다.", "scene_ids": ["E-3"]},
            "year_narrative_draft": {"early": "3월 회피", "mid": "여름 고민", "late": "9월 돌파와 11월 산책", "labeled_as_draft": True},
            "options": [{
                "id": "O1", "heading_judgment": "15분 거친 초안 우선 착수", "linked_ids": ["P1", "A1"], "scene_ids": ["E-1", "E-2"],
                "why_care": "3월의 지연을 9월 방식으로 전환.",
                "next_time_move": {"trigger": "설정 창을 열고 싶을 때", "observable_action": "15분 초안부터 작성", "first_action": "초안 맨 위에 날짜를 적음", "before_after": "Before: 튜닝 / After: [가상] 3문단 초안"},
                "seed_scene": {"scene_id": "E-2", "note": "9월에 초안을 먼저 공유함."},
                "self_image": {"user_words": "Another day gone: three hours polishing config files instead of writing.", "source": "E-1", "candidate_endings": ["본문 대신 설정 파일만 다듬다 끝난다"]},
                "sustainability": {"effort_at_cue": "막막한 순간에 15분을 버팀", "occasions_in_record": "장면 3개 중 2개"},
                "practice_mechanism": "불편함을 회피하지 않는 판단 연습.",
                "what_to_watch": {"early_sign": "주 2회 착수", "a_miss_means": "한 번 놓친 것은 그날 하루의 일", "cannot_prove": "최종 품질", "stop_or_adjust_rule": "2주 뒤 5분으로 축소"},
                "is_recommended": True, "tradeoff_vs_others": "단독 실행 가능.",
            }],
            "one_year_later_conditional": {"labeled_hypothetical": True, "if_unchanged": "지연 누적", "if_changed": "완결 누적", "what_could_invalidate": "환경 급변"},
            "closing_proposal": {"return_to_opening_cue": "설정 창으로 손이 갈 때", "first_person_draft": "나는 15분 초안을 먼저 쓰겠다.", "framed_as_proposal_not_commitment": True},
        }
        eng.save_json(ir_p, ir)

        self.assertEqual(eng.main(["build", "--state", str(state_p), "--episodes", str(ep_p), "--ir", str(ir_p), "--out", str(out_html)]), 0)
        html_text = out_html.read_text(encoding="utf-8")
        self.assertEqual(eng.verify_html_offline(html_text), [])
        self.assertIn(" Q ", html_text)
        # Every quote was looked up in the conversation it comes from, and the report says so.
        self.assertEqual(html_text.count("대화 원문에 있음"), 3)
        self.assertNotIn("엔진이 원문과 대조하지 않음", html_text)

        # An invented quote, or words the user never wrote about themselves, stop the build.
        for spoil in (lambda e, i: e[0].update(quote_verified="I quit my job today and it felt wonderful."),
                      lambda e, i: i["options"][0]["self_image"].update(user_words="I am someone who never finishes anything.")):
            eps_bad, ir_bad = json.loads(json.dumps(episodes)), json.loads(json.dumps(ir))
            spoil(eps_bad, ir_bad)
            bad_ep, bad_ir, bad_out = self.root / "bad.jsonl", self.root / "bad_ir.json", self.root / "bad.html"
            bad_ep.write_text("\n".join(json.dumps(x) for x in eps_bad), encoding="utf-8")
            eng.save_json(bad_ir, ir_bad)
            self.assertEqual(eng.main(["build", "--state", str(state_p), "--episodes", str(bad_ep), "--ir", str(bad_ir), "--out", str(bad_out)]), 2)
            self.assertFalse(bad_out.exists())
        # Without the export the report is built, and says that its quotes were not compared.
        gone = eng.load_json(state_p)
        gone.update(inputs=["no/such/export.zip"], read_inputs=["no/such/export.zip"])
        found, errs, warns = eng.check_quotes(gone, episodes, ir)
        self.assertEqual((found, errs, [w["code"] for w in warns]), ({}, [], ["QUOTES_NOT_CHECKED"]))
        self.assertIn("엔진이 원문과 대조하지 않음", eng.render_report_html(gone, episodes, ir, found))
        self.assertIn(eng.ENGINE_VERSION, html_text)

    def test_18_skill_package_and_skill_md_integrity(self):
        skill_file = self.pkg_dir / "SKILL.md"
        self.assertTrue(skill_file.exists(), f"Missing {skill_file}")
        sm = skill_file.read_text(encoding="utf-8")
        self.assertTrue(sm.startswith("---\nname: expert-gap-review\n"))
        for required_phrase in [
            "Gemini", "ChatGPT", "Claude",
            "self-undermining", "procrastination",
            "ices_engine.py", ".zip", "Experience",
            "report_ir.json", "custom_visuals", "--redact",
            "pattern the records cannot read",
            "Hard Experiences Are Not Expertise", "stop the review",
            "Each service is the user's choice, and only a yes counts.",
        ]:
            self.assertIn(required_phrase, sm, f"SKILL.md missing required concept: {required_phrase}")
        for rel in [
            "README.md",
            "scripts/ices_engine.py",
            "references/export-guide.md",
            "references/fallback-method-b.md",
            "references/schemas.md",
            "examples/demo_chatgpt_export/conversations.json",
            "examples/demo_claude_export/conversations.json",
            "examples/demo_claude_export/projects.json",
            "examples/demo_gemini_takeout/Takeout/My Activity/Gemini Apps/MyActivity.json",
            "examples/demo_report_2026.html",
        ]:
            self.assertTrue((self.pkg_dir / rel).exists(), f"Package missing {rel}")
        nested = sorted(p.relative_to(self.pkg_dir).as_posix() for p in self.pkg_dir.rglob("*") if p.is_file() and zipfile.is_zipfile(p))
        self.assertEqual(nested, [], "The package holds an archive; skill upload pages refuse a zip inside the package zip")


if __name__ == "__main__":
    unittest.main(verbosity=2)

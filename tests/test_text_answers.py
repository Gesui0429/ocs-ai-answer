import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

from app import ai_client, database, router
from app.config import settings
from app.main import app
from app.prompt_builder import SYSTEM_PROMPT_DEEP, build_user_prompt, parse_ai_response
from app.question_types import normalize_question_type
from app.utils import compute_fingerprint


class TextAnswerTests(unittest.TestCase):
    def test_platform_types(self):
        for label, expected in [
            ("cx:2", "short_answer"), ("cx:4", "completion"), ("cx:5", "definition"),
            ("cx:6", "essay"), ("cx:7", "calculation"), ("cx:11", "line"),
            ("cx:14", "fill"), ("cx:15", "reader"), ("简答题(10分)", "short_answer"),
            ("问答", "short_answer"), ("论述题", "essay"), ("名词解释", "definition"),
        ]:
            with self.subTest(label=label):
                self.assertEqual(normalize_question_type("completion", "", label), expected)

    def test_plain_text_prompt(self):
        self.assertIn("不使用 Markdown 文本", SYSTEM_PROMPT_DEEP)
        self.assertIn("不使用 Markdown 文本", build_user_prompt("说明原因", "short_answer", ""))
        self.assertIn("答题框数量：2", build_user_prompt("填空", "completion", "", blank_count=2))
        self.assertIn("A. 上海\nB. 北京", build_user_prompt("首都", "single", "上海\n北京"))

    def test_choices(self):
        cases = [
            ('{"answer":"B"}', "single", "上海\n北京", "北京"),
            ('{"answer":["C","A"]}', "multiple", "狗\n鱼\n猫", '["猫", "狗"]'),
            ('{"answer":"A#C"}', "multiple", "狗\n鱼\n猫", '["狗", "猫"]'),
            ('{"answer":"不正确"}', "judgement", "", "错误"),
            ('{"answer":false}', "judgement", "", "错误"),
            ('{"answer":"A"}', "judgement", "错误\n正确", "错误"),
            ('{"answer":"B"}', "judgement", "错误\n正确", "正确"),
        ]
        for raw, kind, options, expected in cases:
            with self.subTest(raw=raw, options=options):
                self.assertEqual(parse_ai_response(raw, kind, options), expected)
        with self.assertRaises(ValueError):
            parse_ai_response('{"answer":"Z"}', "single", "上海\n北京")
        with self.assertRaises(ValueError):
            parse_ai_response('{"answer":"A"}', "judgement")

    def test_long_multiline_answer_and_markdown(self):
        value = "一、原因\n" + "完整内容；C# 与 a*b。" * 200 + "\n二、结论\n所有要点。"
        self.assertEqual(parse_ai_response(json.dumps({"answer": value}), "short_answer"), value)
        self.assertEqual(parse_ai_response("答案：\n" + value, "short_answer"), value)
        self.assertEqual(parse_ai_response('{"answer":"## 原因\\n**内容**\\n- 结论"}', "essay"), "原因\n内容\n结论")

    def test_unknown_type_choice_answers_use_supplied_options(self):
        options = "整群抽样调查对于总体是抽查\n普查结果绝对比抽查可靠\n当样本量接近总体时宜用普查\n抽样调查的基本原则是抽样必须随机化，样本足够大\n抽查比普查更容易设计"
        selected = json.dumps([options.splitlines()[i] for i in [0, 2, 3]], ensure_ascii=False)
        for answer in [["A", "C", "D"], "ACD", "a,c,d", json.dumps(["A", "C", "D"])]:
            with self.subTest(answer=answer):
                self.assertEqual(parse_ai_response(json.dumps({"answer": answer}), "unknown", options), selected)
        self.assertEqual(parse_ai_response('{"answer":"B"}', "unknown", options), options.splitlines()[1])
        with self.assertRaises(ValueError):
            parse_ai_response('{"answer":["A","Z"]}', "unknown", options)
        self.assertEqual(parse_ai_response('{"answer":["A","C"]}', "line", options), '["A", "C"]')
        self.assertEqual(parse_ai_response('{"answer":["A","C"]}', "unknown", options, blank_count=2), '["A", "C"]')
        self.assertEqual(parse_ai_response('{"answer":"TCP"}', "unknown", "TCP\nUDP"), "TCP")

    def test_code_and_json_braces(self):
        code = '#include <stdio.h>\nint main() { printf("hello"); return 0; }'
        self.assertEqual(parse_ai_response(json.dumps({"answer": code}), "programming"), code)
        self.assertEqual(parse_ai_response('分析 {不合法}\n{"answer":"包含 {x} 的答案"}', "short_answer"), "包含 {x} 的答案")
        with self.assertRaises(ValueError):
            parse_ai_response('{"answer":{"answer":"nested"}}', "short_answer")
        with self.assertRaises(ValueError):
            parse_ai_response('{"answer":null}', "short_answer")
        with self.assertRaises(ValueError):
            parse_ai_response('{"answer":"   "}', "short_answer")
        self.assertEqual(router._data("编程题", "[x for x in xs]", "programming").answer_format, "text")

    def test_blanks_and_composites(self):
        self.assertEqual(parse_ai_response('{"answer":["北京","上海"]}', "completion", blank_count=2), '["北京", "上海"]')
        for kind in ["line", "fill", "reader", "common_options"]:
            with self.subTest(kind=kind):
                self.assertEqual(parse_ai_response('{"answer":["B","A"]}', kind), '["B", "A"]')
        self.assertEqual(parse_ai_response('{"answer":"a;b#c"}', "completion", blank_count=1), "a;b#c")
        with self.assertRaises(ValueError):
            parse_ai_response('{"answer":["北京"]}', "completion", blank_count=2)

    def test_cache_keys_include_shape_and_order(self):
        a = compute_fingerprint("题目", "completion", "", 1)
        self.assertNotEqual(a, compute_fingerprint("题目", "completion", "", 2))
        self.assertNotEqual(a, compute_fingerprint("题目", "short_answer", "", 1))
        self.assertNotEqual(compute_fingerprint("题目", "single", "甲\n乙"), compute_fingerprint("题目", "single", "乙\n甲"))

    def test_composite_question_child_types_and_count(self):
        prompt = build_user_prompt("筛检评价", "reader", "(1)(简答题) 完善筛检流程", blank_count=1)
        self.assertIn("子题数量：1", prompt)
        self.assertIn("不使用 Markdown 文本", prompt)
        self.assertIn("选择子题只返回实际可选的字母", prompt)
        self.assertEqual(json.loads(parse_ai_response('{"answer":["一、目标\\n完整方案；包含引号。"]}', "reader", blank_count=1)), ["一、目标\n完整方案；包含引号。"])
        with self.assertRaises(ValueError):
            parse_ai_response('{"answer":["C"]}', "common_options", blank_count=2)


class IntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = {key: getattr(settings, key) for key in [
            "database_path", "auth_token", "ai_api_key", "web_search", "query_timeout", "ai_max_retries"
        ]}
        settings.database_path = str(Path(self.tmp.name) / "new" / "questions.db")
        settings.auth_token = ""
        settings.ai_api_key = "test-only"
        settings.web_search = False
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")

    async def asyncTearDown(self):
        await self.client.aclose()
        await database.close_db()
        await ai_client.close_client()
        for key, value in self.old.items():
            setattr(settings, key, value)
        self.tmp.cleanup()

    async def test_get_post_auth_cache_reload_and_full_answer(self):
        answer = "一、原因\n完整内容；包含 C#。\n二、结论"
        params = {"title": "说明原因", "type": "completion", "question_type": "cx:2", "blank_count": 1}
        settings.auth_token = "test-token"
        with patch("app.ai_client._call_ai", AsyncMock(return_value=(json.dumps({"answer": answer}), "stop"))) as call:
            denied = (await self.client.get("/query", params=params)).json()
            self.assertEqual(denied["code"], 1)
            self.assertEqual(call.await_count, 0)
            params["token"] = "test-token"
            first = (await self.client.get("/query", params=params)).json()
            second = (await self.client.post("/query", json=params)).json()
            self.assertEqual(first["data"]["answer"], answer)
            self.assertEqual(first["data"]["type"], "short_answer")
            self.assertEqual(first["data"]["answer_format"], "text")
            self.assertEqual(second["msg"], "success (cached)")
            self.assertEqual(call.await_count, 1)
            refreshed = (await self.client.post("/reload", json=params)).json()
            self.assertEqual(refreshed["code"], 0)
            self.assertEqual(call.await_count, 2)

    async def test_identical_concurrent_requests_share_one_ai_call(self):
        async def slow(*args):
            await asyncio.sleep(0.03)
            return '{"answer":"B"}', "stop"
        with patch("app.ai_client._call_ai", side_effect=slow) as call:
            requests = [self.client.get("/query", params={"title": "首都", "type": "single", "options": "上海\n北京"}) for _ in range(3)]
            results = await asyncio.gather(*requests)
            self.assertEqual(call.call_count, 1)
            self.assertTrue(all(r.json()["data"]["answer"] == "北京" for r in results))

    async def test_definition_chinese_policy_does_not_reuse_old_english_cache(self):
        import hashlib
        title = "infectious disease epidemiology"
        old_key = hashlib.sha256(json.dumps([2, title, "definition", "", 1], ensure_ascii=False).encode()).hexdigest()
        await database.upsert_question(old_key, title, "", "definition", "The study of infectious diseases.", "")
        chinese = "传染病流行病学是研究传染病在人群中的分布、传播规律及防治措施的学科。"
        params = {"title": title, "type": "completion", "question_type": "cx:5", "blank_count": 1}
        with patch("app.ai_client._call_ai", AsyncMock(return_value=(json.dumps({"answer": chinese}), "stop"))) as call:
            first = (await self.client.get("/query", params=params)).json()
            second = (await self.client.get("/query", params=params)).json()
            self.assertEqual(first["data"]["answer"], chinese)
            self.assertEqual(second["msg"], "success (cached)")
            self.assertEqual(call.await_count, 1)
            self.assertEqual((await database.get_stats())["total"], 2)

    async def test_legacy_unknown_choice_cache_is_mapped_without_ai(self):
        title = "关于现况调查的叙述，下列哪些是正确的?"
        options = "整群抽样调查对于总体是抽查\n普查结果绝对比抽查可靠\n当样本量接近总体时宜用普查\n抽样调查的基本原则是抽样必须随机化，样本足够大\n抽查比普查更容易设计"
        fingerprint = compute_fingerprint(title, "unknown", options)
        await database.upsert_question(fingerprint, title, options, "unknown", '["A", "C", "D"]', "")
        with patch("app.ai_client._call_ai", AsyncMock()) as call:
            response = (await self.client.get("/query", params={"title": title, "options": options, "type": "unknown"})).json()
            self.assertEqual(response["code"], 0)
            self.assertEqual(response["msg"], "success (cached)")
            self.assertEqual(json.loads(response["data"]["answer"]), [options.splitlines()[i] for i in [0, 2, 3]])
            call.assert_not_awaited()

    async def test_truncation_is_retried_and_not_cached(self):
        settings.ai_max_retries = 2
        with patch("app.ai_client._call_ai", AsyncMock(return_value=('{"answer":"半段答案"}', "length"))) as call:
            with patch("app.ai_client.asyncio.sleep", AsyncMock()):
                result = (await self.client.get("/query", params={"title": "论述题原因", "type": "completion"})).json()
            self.assertEqual(result["code"], 2)
            self.assertEqual(call.await_count, 2)
            self.assertEqual((await database.get_stats())["total"], 0)

    async def test_total_timeout_and_permanent_error(self):
        settings.query_timeout = 0.01
        async def slow(*args):
            await asyncio.sleep(1)
        with patch("app.ai_client._call_ai", side_effect=slow):
            with self.assertRaisesRegex(RuntimeError, "timed out"):
                await ai_client.query_ai("题目", "", "short_answer")
        response = httpx.Response(401, request=httpx.Request("POST", "https://example.invalid"))
        error = httpx.HTTPStatusError("unauthorized", request=response.request, response=response)
        settings.query_timeout = 1
        with patch("app.ai_client._call_ai", AsyncMock(side_effect=error)) as call:
            with self.assertRaisesRegex(RuntimeError, "status 401"):
                await ai_client.query_ai("题目", "", "short_answer")
            self.assertEqual(call.await_count, 1)

    async def test_invalid_inputs(self):
        self.assertEqual((await self.client.get("/query")).json()["code"], 4)
        self.assertEqual((await self.client.get("/query", params={"title": "题目", "blank_count": -1})).status_code, 422)

    async def test_unusable_answer_reports_parse_error_without_caching(self):
        settings.ai_max_retries = 1
        with patch("app.ai_client._call_ai", AsyncMock(return_value=('{"answer":null}', "stop"))) as call:
            result = (await self.client.get("/query", params={"title": "未知题目", "type": "completion"})).json()
            repeated = (await self.client.get("/query", params={"title": "未知题目", "type": "completion"})).json()
            self.assertEqual(repeated["code"], 3)
            self.assertEqual(call.await_count, 2)
        self.assertEqual(result["code"], 3)
        self.assertIn("表格", result["msg"])
        self.assertEqual((await database.get_stats())["total"], 0)


if __name__ == "__main__":
    unittest.main()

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
        with patch("app.ai_client._call_ai", AsyncMock(return_value=('{"answer":null}', "stop"))):
            result = (await self.client.get("/query", params={"title": "未知题目", "type": "completion"})).json()
        self.assertEqual(result["code"], 3)
        self.assertEqual((await database.get_stats())["total"], 0)


if __name__ == "__main__":
    unittest.main()

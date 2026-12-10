import json
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

import httpx

from app.ai_client import _call_ai
from app.chat_api import build_chat_payload, chat_url, extract_chat_answer
from app.config import Settings, settings


class PayloadTests(unittest.TestCase):
    def payload(self, **values):
        config = Settings(_env_file=None, **values)
        return build_chat_payload(config, "system prompt", "question prompt", 8192)

    def test_modern_openai(self):
        for model in ["gpt-6.2-sol", "gpt-6.2-astra", "gpt-5.6-sol", "o3"]:
            with self.subTest(model=model):
                body = self.payload(ai_model=model)
                self.assertEqual(body["max_completion_tokens"], 8192)
                self.assertEqual(body["reasoning_effort"], "high")
                self.assertNotIn("max_tokens", body)
                self.assertNotIn("thinking", body)
                self.assertNotIn("temperature", body)
                self.assertFalse(body["stream"])
                self.assertEqual([m["role"] for m in body["messages"]], ["system", "user"])

    def test_legacy_and_unknown_models(self):
        for model in ["gpt-4o-mini", "custom-model"]:
            with self.subTest(model=model):
                body = self.payload(ai_model=model)
                self.assertEqual(body["max_tokens"], 8192)
                self.assertEqual(body["temperature"], 0.3)
                self.assertNotIn("reasoning_effort", body)

    def test_deepseek(self):
        for model in ["deepseek-flash", "deepseek-v4-pro", "deepseek-v4-flash"]:
            with self.subTest(model=model):
                body = self.payload(ai_model=model, ai_base_url="https://api.deepseek.com")
                self.assertEqual(body["max_tokens"], 8192)
                self.assertEqual(body["thinking"], {"type": "enabled"})
                self.assertEqual(body["reasoning_effort"], "high")
                self.assertNotIn("temperature", body)
        body = self.payload(ai_model="custom", ai_base_url="https://api.deepseek.com")
        self.assertEqual(body["thinking"], {"type": "enabled"})

    def test_deepseek_effort_mapping_and_disabled_mode(self):
        for effort, expected in [
            ("minimal", "low"), ("low", "low"), ("medium", "high"),
            ("high", "high"), ("xhigh", "high"), ("max", "max"), ("ultra", "max")
        ]:
            with self.subTest(effort=effort):
                self.assertEqual(self.payload(ai_model="deepseek-flash", ai_reasoning_effort=effort)["reasoning_effort"], expected)
        for values in [{"ai_thinking": "disabled"}, {"ai_reasoning_effort": "none"}]:
            body = self.payload(ai_model="deepseek-flash", **values)
            self.assertEqual(body["thinking"], {"type": "disabled"})
            self.assertEqual(body["reasoning_effort"], "none")
            self.assertEqual(body["temperature"], 0.3)

    def test_provider_defaults_and_manual_overrides(self):
        body = self.payload(ai_model="gpt-6.2-sol", ai_reasoning_effort="default")
        self.assertNotIn("reasoning_effort", body)
        body = self.payload(ai_model="other-reasoner", ai_reasoning_format="openai",
                            ai_token_parameter="max_completion_tokens", ai_reasoning_effort="low")
        self.assertEqual(body["reasoning_effort"], "low")
        self.assertEqual(body["max_completion_tokens"], 8192)
        self.assertNotIn("temperature", body)
        body = self.payload(ai_model="gpt-6.2-sol", ai_reasoning_format="none",
                            ai_token_parameter="max_tokens", ai_temperature_mode="always")
        self.assertNotIn("reasoning_effort", body)
        self.assertEqual(body["max_tokens"], 8192)
        self.assertEqual(body["temperature"], 0.3)

    def test_extension_parameters_and_null_omission(self):
        body = self.payload(ai_model="custom", ai_extra_body={
            "response_format": {"type": "json_object"}, "reasoning_effort": "medium",
            "vendor_setting": {"enabled": True}, "temperature": None
        })
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertEqual(body["reasoning_effort"], "medium")
        self.assertNotIn("temperature", body)
        self.assertNotIn("extra_body", body)
        body = self.payload(ai_model="gpt-6.2-sol", ai_extra_body={"reasoning_effort": None})
        self.assertNotIn("reasoning_effort", body)

    def test_invalid_configuration_is_not_silently_downgraded(self):
        for values in [
            {"ai_model": "gpt-6.2-sol", "ai_reasoning_effort": "none"},
            {"ai_model": "deepseek-flash", "ai_thinking": "enabled", "ai_reasoning_effort": "none"},
            {"ai_extra_body": {"model": "other"}},
            {"ai_extra_body": {"stream": True}},
            {"ai_extra_body": {"max_tokens": 1}},
            {"ai_extra_body": {"reasoning_effort": {"effort": "high"}}},
        ]:
            with self.subTest(values=values), self.assertRaises(RuntimeError):
                self.payload(**values)

    def test_url_normalization(self):
        for base in ["https://api.example/v1", "https://api.example/v1/", "https://api.example/v1/chat/completions/"]:
            self.assertEqual(chat_url(base), "https://api.example/v1/chat/completions")
        self.assertEqual(chat_url("https://api.deepseek.com"), "https://api.deepseek.com/chat/completions")

    def test_dotenv_json_extensions(self):
        with tempfile.TemporaryDirectory() as folder:
            env = Path(folder) / ".env"
            env.write_text('AI_MODEL=gpt-6.2-sol\nAI_REASONING_EFFORT=low\nAI_EXTRA_BODY=\'{"response_format":{"type":"json_object"}}\'\n')
            config = Settings(_env_file=env)
            body = build_chat_payload(config, "system", "question", 8192)
        self.assertEqual(body["reasoning_effort"], "low")
        self.assertEqual(body["response_format"], {"type": "json_object"})


class ResponseTests(unittest.TestCase):
    def message(self, **fields):
        return {"choices": [{"message": fields, "finish_reason": "stop"}]}

    def test_final_content_only(self):
        self.assertEqual(extract_chat_answer(self.message(
            content='{"answer":"北京"}', reasoning_content="private reasoning"
        )), ('{"answer":"北京"}', "stop"))
        self.assertEqual(extract_chat_answer(self.message(
            content=None, reasoning_content='{"answer":"not a final answer"}'
        )), ("", "stop"))

    def test_text_blocks(self):
        self.assertEqual(extract_chat_answer(self.message(content=[
            {"type": "reasoning", "text": "ignore"},
            {"type": "text", "text": '{"answer":'},
            {"type": "output_text", "text": {"value": '"北京"}'}}
        ])), ('{"answer":"北京"}', "stop"))

    def test_refusal_and_bad_response(self):
        self.assertEqual(extract_chat_answer(self.message(content="", refusal="declined")), ("", "content_filter"))
        for value in [{}, {"choices": []}, self.message(content=123)]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                extract_chat_answer(value)


class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_wire_format_and_authorization(self):
        captured = []
        def respond(request):
            captured.append(request)
            return httpx.Response(200, json={
                "choices": [{"message": {"content": '{"answer":"北京"}', "reasoning_content": "internal"},
                             "finish_reason": "stop"}]
            })
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            with patch("app.ai_client.get_client", return_value=client), \
                 patch.object(settings, "ai_model", "gpt-6.2-sol"), \
                 patch.object(settings, "ai_api_key", "test-only"), \
                 patch.object(settings, "ai_base_url", "https://example.invalid/v1"), \
                 patch.object(settings, "ai_reasoning_effort", "high"), \
                 patch.object(settings, "ai_reasoning_format", "auto"), \
                 patch.object(settings, "ai_thinking", "auto"), \
                 patch.object(settings, "ai_token_parameter", "auto"), \
                 patch.object(settings, "ai_temperature_mode", "auto"), \
                 patch.object(settings, "ai_extra_body", {}):
                self.assertEqual(await _call_ai("system", "question", 16384), ('{"answer":"北京"}', "stop"))
        request = captured[0]
        self.assertEqual(str(request.url), "https://example.invalid/v1/chat/completions")
        self.assertEqual(request.headers["authorization"], "Bearer test-only")
        body = json.loads(request.content)
        self.assertEqual(body["model"], "gpt-6.2-sol")
        self.assertEqual(body["max_completion_tokens"], 16384)
        self.assertEqual(body["reasoning_effort"], "high")
        self.assertNotIn("input", body)
        self.assertNotIn("max_output_tokens", body)


if __name__ == "__main__":
    unittest.main()

import json
from threading import get_ident
from unittest.mock import patch

from django.test import SimpleTestCase

from .ollama import MAX_RESPONSE_BYTES, OllamaClient, OllamaConnectionError, OllamaGenerationError


class OllamaClientTests(SimpleTestCase):
    def setUp(self):
        patcher = patch("apps.ai.ollama.HTTPConnection")
        self.addCleanup(patcher.stop)
        self.connection_type = patcher.start()
        self.connection = self.connection_type.return_value
        self.response = self.connection.getresponse.return_value
        self.response.status = 200
        self.response.read.return_value = b'{"done":true,"response":" Example "}'

    def client_for(self, base_url="http://127.0.0.1:11435/"):
        return OllamaClient(base_url=base_url, model="test-model", connect_timeout=2, request_timeout=17)

    def test_sends_non_streaming_request_with_configured_model_and_timeouts(self):
        self.assertEqual(self.client_for().generate("A prompt", max_tokens=50), "Example")
        self.connection_type.assert_called_once_with("127.0.0.1", 11435, timeout=2)
        self.connection.connect.assert_called_once_with()
        self.connection.sock.settimeout.assert_called_once_with(17)
        method, path, body, headers = self.connection.request.call_args.args
        self.assertEqual((method, path), ("POST", "/api/generate"))
        self.assertEqual(headers, {"Content-Type": "application/json"})
        self.assertEqual(json.loads(body), {
            "model": "test-model", "prompt": "A prompt", "stream": False, "options": {"num_predict": 50},
        })
        self.response.read.assert_called_once_with(MAX_RESPONSE_BYTES + 1)
        self.connection.close.assert_called_once_with()

    async def test_async_generation_runs_http_off_the_event_loop_thread(self):
        loop_thread = get_ident()
        http_threads = []
        self.connection.request.side_effect = lambda *args: http_threads.append(get_ident())
        self.assertEqual(await self.client_for().agenerate("A prompt", max_tokens=10), "Example")
        self.assertEqual(len(http_threads), 1)
        self.assertNotEqual(http_threads[0], loop_thread)

    def test_refused_connection_and_read_timeout_close_transport(self):
        self.connection.connect.side_effect = ConnectionRefusedError
        with self.assertRaises(OllamaConnectionError):
            self.client_for().generate("A prompt", max_tokens=10)
        self.connection.close.assert_called_once_with()

        self.connection.connect.side_effect = None
        self.response.read.side_effect = TimeoutError
        with self.assertRaises(OllamaConnectionError):
            self.client_for().generate("A prompt", max_tokens=10)
        self.assertEqual(self.connection.close.call_count, 2)

    def test_http_and_invalid_generation_responses(self):
        self.response.status = 404
        with self.assertRaises(OllamaGenerationError):
            self.client_for().generate("A prompt", max_tokens=10)
        self.response.read.assert_not_called()

        self.response.status = 200
        for body in (
            b"invalid json", b"[]", b'{"error":"generation failed"}',
            b'{"done":false,"response":"partial"}', b'{"done":true,"response":" "}',
            b'{"done":true,"response":42}', b"x" * (MAX_RESPONSE_BYTES + 1),
        ):
            with self.subTest(body=body[:40]), self.assertRaises(OllamaGenerationError):
                self.response.read.return_value = body
                self.client_for().generate("A prompt", max_tokens=10)

    def test_rejects_non_local_or_invalid_urls(self):
        for address in ("http://example.test:11434", "http://0.0.0.0:11434", "http://localhost:70000"):
            with self.subTest(address=address), self.assertRaises(OllamaConnectionError):
                self.client_for(address)
        self.connection_type.assert_not_called()

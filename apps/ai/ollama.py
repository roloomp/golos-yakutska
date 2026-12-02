import asyncio
import json
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from ipaddress import ip_address
from urllib.parse import urlsplit

MAX_RESPONSE_BYTES = 16 * 1024
MAX_TEXT_LENGTH = 2000


class OllamaError(Exception):
    pass


class OllamaConnectionError(OllamaError):
    pass


class OllamaGenerationError(OllamaError):
    pass


def _is_loopback(host):
    if host == "localhost":
        return True
    try:
        address = ip_address(host)
        return address.is_loopback or address == ip_address("172.29.192.1")
    except ValueError:
        return False


class OllamaClient:
    def __init__(self, *, base_url, model, connect_timeout, request_timeout):
        try:
            url = urlsplit(base_url)
            port = url.port
        except ValueError as exc:
            raise OllamaConnectionError("Некорректный адрес Ollama.") from exc
        if (
            url.scheme not in {"http", "https"} or not _is_loopback(url.hostname)
            or url.username is not None or url.path not in ("", "/") or url.query or url.fragment
        ):
            raise OllamaConnectionError("Адрес Ollama должен быть локальным HTTP(S)-адресом сервера.")
        self.host = url.hostname
        self.port = port
        self.connection_type = HTTPSConnection if url.scheme == "https" else HTTPConnection
        self.model = model
        self.connect_timeout = connect_timeout
        self.request_timeout = request_timeout

    def generate(self, prompt, *, max_tokens):
        body = json.dumps({
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "options": {"num_predict": max_tokens},
        })
        connection = self.connection_type(self.host, self.port, timeout=self.connect_timeout)
        try:
            connection.connect()
            connection.sock.settimeout(self.request_timeout)
            connection.request("POST", "/api/generate", body, {"Content-Type": "application/json"})
            response = connection.getresponse()
            if response.status != 200:
                raise OllamaGenerationError(f"Ollama вернула HTTP {response.status}.")
            raw = response.read(MAX_RESPONSE_BYTES + 1)
        except TimeoutError as exc:
            raise OllamaConnectionError("Истекло время ожидания Ollama.") from exc
        except (HTTPException, OSError) as exc:
            raise OllamaConnectionError("Не удалось обменяться данными с Ollama.") from exc
        finally:
            connection.close()

        if len(raw) > MAX_RESPONSE_BYTES:
            raise OllamaGenerationError("Ответ Ollama превысил допустимый размер.")
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError) as exc:
            raise OllamaGenerationError("Ollama вернула некорректный JSON.") from exc
        if not isinstance(data, dict) or "error" in data or data.get("done") is not True:
            raise OllamaGenerationError("Ollama не завершила генерацию.")
        text = data.get("response")
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT_LENGTH:
            raise OllamaGenerationError("Ollama вернула некорректный текст.")
        return text.strip()

    async def agenerate(self, prompt, *, max_tokens):
        return await asyncio.to_thread(self.generate, prompt, max_tokens=max_tokens)

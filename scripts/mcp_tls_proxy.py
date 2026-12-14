#!/usr/bin/env python3
"""Локальная обёртка stdio -> MCP-сервер Sber API с клиентским TLS-сертификатом.

Нужна клиентам, которые умеют передавать заголовки, но не клиентский сертификат:
Claude Desktop, Cursor и подобные. Клиент говорит с обёрткой по stdio
(newline-delimited JSON-RPC), обёртка ходит в банк по HTTPS с .p12.

Переменные окружения (см. assets/env.example):
  SBERAPI_ENV            sandbox | prod          (по умолчанию sandbox)
  SBERAPI_SERVER         payment | invoice | statement | client_info | encashment | placement
  SBERAPI_ACCESS_TOKEN   access_token пользователя СберБизнес
  SBERAPI_PFX_PATH       путь к контейнеру .p12
  SBERAPI_PFX_PASSWORD   пароль к контейнеру
  SBERAPI_CA_BUNDLE      необязательно: файл цепочки доверенных сертификатов PEM
  SBERAPI_PEM_PATH       необязательно: готовый PEM с ключом и сертификатом
                         (тогда openssl для распаковки не вызывается)

В stdout уходит только протокольный JSON-RPC. Служебные строки и ошибки — в stderr,
значения токенов маскируются в обоих потоках.
"""

import http.client
import json
import os
import re
import ssl
import subprocess
import sys
import tempfile

PATHS = {
    "payment": "/fintech/api/business-payments/mcp",
    "invoice": "/fintech/api/business-payments/mcp",
    "statement": "/fintech/api/statement/mcp",
    "client_info": "/fintech/api/client-info/mcp",
    "encashment": "/fintech/api/encashment/mcp",
    "placement": "/fintech/api/placement/mcp",
}

HOSTS = {
    "sandbox": ("fintech-test.sberbank.ru", 9443),
    "prod": ("fintech.sberbank.ru", 9443),
}

PROTOCOL_VERSION = "2025-06-18"
TIMEOUT_SECONDS = 120

_token = ""


def mask(text):
    """Убирает значения секретов из всего, что уходит в логи."""
    if not isinstance(text, str):
        text = str(text)
    if _token:
        text = text.replace(_token, "<токен скрыт>")
    text = re.sub(r"(Access Token )([^\",}\s]+)", r"\1<токен скрыт>", text)
    return text


def log(level, message):
    sys.stderr.write("%-5s %s\n" % (level, mask(message)))
    sys.stderr.flush()


class ConfigError(Exception):
    pass


def require(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise ConfigError("переменная окружения %s не задана (см. assets/env.example)" % name)
    return value


def materialize_pem(pfx_path, password):
    """Распаковывает .p12 во временный PEM с ключом и сертификатом.

    ssl.SSLContext.load_cert_chain читает PEM, поэтому контейнер распаковывается
    через openssl. Временный файл создаётся с правами 600 и удаляется при выходе.
    """
    fd, pem_path = tempfile.mkstemp(prefix="sberapi-proxy-", suffix=".pem")
    os.close(fd)
    os.chmod(pem_path, 0o600)
    command = [
        "openssl", "pkcs12",
        "-in", pfx_path,
        "-passin", "pass:" + password,
        "-clcerts", "-nodes",
        "-out", pem_path,
    ]
    result = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if result.returncode != 0:
        os.unlink(pem_path)
        raise ConfigError(
            "не удалось открыть контейнер %s: %s"
            % (pfx_path, result.stderr.decode("utf-8", "replace").strip())
        )
    log("INFO", "контейнер распакован во временный файл, он удалится при остановке")
    return pem_path


class Proxy(object):
    def __init__(self):
        global _token
        env_name = os.environ.get("SBERAPI_ENV", "sandbox").strip() or "sandbox"
        if env_name not in HOSTS:
            raise ConfigError("SBERAPI_ENV=%s, ожидалось sandbox или prod" % env_name)
        server = (os.environ.get("SBERAPI_SERVER", "statement").strip() or "statement")
        if server not in PATHS:
            raise ConfigError(
                "SBERAPI_SERVER=%s, доступно: %s" % (server, ", ".join(sorted(PATHS)))
            )

        self.host, self.port = HOSTS[env_name]
        self.path = PATHS[server]
        self.session_id = None
        _token = require("SBERAPI_ACCESS_TOKEN")
        self.token = _token

        ca_bundle = os.environ.get("SBERAPI_CA_BUNDLE", "").strip() or None
        context = ssl.create_default_context(cafile=ca_bundle)
        pem_path = os.environ.get("SBERAPI_PEM_PATH", "").strip() or None
        self._temp_pem = None
        if not pem_path:
            pfx_path = require("SBERAPI_PFX_PATH")
            if not os.path.isfile(pfx_path):
                raise ConfigError("файл сертификата не найден: %s" % pfx_path)
            pem_path = materialize_pem(pfx_path, require("SBERAPI_PFX_PASSWORD"))
            self._temp_pem = pem_path
        context.load_cert_chain(pem_path)
        self.context = context

        log("INFO", "контур %s, направление %s, адрес https://%s:%d%s"
            % (env_name, server, self.host, self.port, self.path))

    def close(self):
        if self._temp_pem and os.path.exists(self._temp_pem):
            try:
                os.unlink(self._temp_pem)
            except OSError:
                pass

    def _parse_body(self, raw, content_type):
        """MCP remote может ответить JSON или потоком SSE с строками data:"""
        if content_type and "text/event-stream" in content_type:
            chunks = []
            for line in raw.splitlines():
                if line.startswith("data:"):
                    chunks.append(line[5:].strip())
            return "\n".join(chunks)
        return raw

    def send(self, message):
        body = json.dumps(message, ensure_ascii=False)
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": "Bearer " + self.token,
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id

        connection = http.client.HTTPSConnection(
            self.host, self.port, context=self.context, timeout=TIMEOUT_SECONDS
        )
        try:
            connection.request("POST", self.path, body=body.encode("utf-8"), headers=headers)
            response = connection.getresponse()
            raw = response.read().decode("utf-8", "replace")
            status = response.status
            returned_session = response.getheader("mcp-session-id") or response.getheader("Mcp-Session-Id")
            if returned_session and returned_session != self.session_id:
                self.session_id = returned_session
                log("INFO", "получен идентификатор сессии (длина %d)" % len(returned_session))
            content_type = response.getheader("Content-Type", "")
        finally:
            connection.close()

        text = self._parse_body(raw, content_type)
        method = message.get("method", "")
        is_notification = "method" in message and "id" not in message
        log("INFO", "%s -> HTTP %s, ответ %d байт" % (method or "message", status, len(raw)))

        if status >= 400:
            snippet = mask(text[:800])
            log("ERROR", "банк вернул HTTP %s: %s" % (status, snippet))
            if is_notification:
                return None
            return {
                "jsonrpc": "2.0",
                "id": message.get("id"),
                "error": {
                    "code": -32000,
                    "message": "Sber API вернул HTTP %s: %s" % (status, snippet),
                },
            }

        if is_notification and not text.strip():
            return None
        if not text.strip():
            return None
        try:
            return json.loads(text)
        except ValueError:
            log("ERROR", "ответ не распарсился как JSON: %s" % mask(text[:400]))
            if is_notification:
                return None
            return {
                "jsonrpc": "2.0",
                "id": message.get("id"),
                "error": {"code": -32700, "message": "не разобран ответ сервера"},
            }

    def serve(self):
        while True:
            line = sys.stdin.readline()
            if not line:
                log("INFO", "поток stdin закрыт, завершение работы")
                return
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except ValueError:
                log("ERROR", "сообщение от клиента не JSON: %s" % mask(line[:200]))
                reply = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": "не корректный JSON-RPC"},
                }
                sys.stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
                sys.stdout.flush()
                continue

            try:
                reply = self.send(message)
            except ssl.SSLError as error:
                log("ERROR", "ошибка TLS: %s" % error)
                log("ERROR", "разбор: references/oshibki.md, раздел «Уровень TLS»")
                reply = {
                    "jsonrpc": "2.0",
                    "id": message.get("id"),
                    "error": {"code": -32001, "message": "ошибка TLS: %s" % mask(str(error))},
                }
            except OSError as error:
                log("ERROR", "соединение с банком не прошло: %s" % error)
                reply = {
                    "jsonrpc": "2.0",
                    "id": message.get("id"),
                    "error": {"code": -32002, "message": "нет соединения с Sber API"},
                }

            if reply is not None:
                sys.stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
                sys.stdout.flush()


def main():
    try:
        proxy = Proxy()
    except ConfigError as error:
        log("FATAL", str(error))
        return 2
    try:
        proxy.serve()
    except KeyboardInterrupt:
        log("INFO", "остановлено пользователем")
    finally:
        proxy.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

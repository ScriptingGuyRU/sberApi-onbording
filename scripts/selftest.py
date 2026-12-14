#!/usr/bin/env python3
"""Офлайн-самопроверка скриптов скилла: без сети и без токенов.

Проверяет то, что можно проверить детерминированно: маскировку секретов,
разбор ответа в формате SSE, сопоставление направлений с путями, поведение
уведомлений. Запуск: python3 scripts/selftest.py
"""

import importlib.util
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
failures = []


def check(name, condition, detail=""):
    if condition:
        print("OK    %s" % name)
    else:
        print("FAIL  %s %s" % (name, detail))
        failures.append(name)


def load_proxy():
    spec = importlib.util.spec_from_file_location(
        "mcp_tls_proxy", os.path.join(HERE, "mcp_tls_proxy.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    proxy_module = load_proxy()

    # 1. Маскировка токена из переменной модуля и из текста ошибки банка.
    proxy_module._token = "eyJhbGciOi.s3cr3tValue.sig"
    masked = proxy_module.mask("message: Ошибка авторизации по Access Token abcDEF123.")
    check("mask прячет значение из переменной", "s3cr3tValue" not in masked, masked)
    check("mask прячет токен, напечатанный банком", "abcDEF123" not in masked, masked)
    check("mask сохраняет текст сообщения", "Ошибка авторизации" in masked, masked)
    proxy_module._token = ""

    # 2. Разбор SSE-обёртки: tools/list может прийти потоком.
    stub = object.__new__(proxy_module.Proxy)
    sse = 'event: message\ndata: {"jsonrpc":"2.0","id":2,"result":{"tools":[]}}\n\n'
    parsed = proxy_module.Proxy._parse_body(stub, sse, "text/event-stream; charset=utf-8")
    check("SSE разворачивается в JSON", parsed.startswith("{"), parsed)
    check("SSE-тело парсится", json.loads(parsed)["id"] == 2)
    plain = proxy_module.Proxy._parse_body(stub, '{"ok":true}', "application/json")
    check("обычный JSON проходит без изменений", plain == '{"ok":true}')

    # 3. Направления и пути соответствуют каталогу assets/mcp-servers.json.
    with open(os.path.join(ROOT, "assets", "mcp-servers.json"), encoding="utf-8") as handle:
        catalog = json.load(handle)
    for key, server in catalog["servers"].items():
        check("путь направления %s совпадает со скриптом" % key,
              proxy_module.PATHS.get(key) == server["path"],
              "%s != %s" % (proxy_module.PATHS.get(key), server["path"]))
    with open(os.path.join(HERE, "check_mcp.sh"), encoding="utf-8") as handle:
        script_text = handle.read()
    for key, server in catalog["servers"].items():
        check("путь %s есть в check_mcp.sh" % key, server["path"] in script_text)

    # 4. Имена инструментов из каталога должны совпадать с ожиданиями check_mcp.sh.
    for key, server in catalog["servers"].items():
        names = [tool["name"] for tool in server["tools"]]
        block = re.search(r"expected_%s=\"([^\"]+)\"" % key, script_text)
        check("для %s задан список ожидаемых инструментов" % key, block is not None)
        if block:
            expected = block.group(1).split()
            check("ожидания check_mcp.sh совпадают с каталогом для %s" % key,
                  sorted(expected) == sorted(names),
                  "%s против %s" % (expected, names))

    # 5. Статусы платёжного поручения: ни один статус не потерян и нет пересечений.
    codes = catalog["status_codes"]
    all_codes = (codes["payment_final_success"] + codes["payment_final_failure"]
                 + codes["payment_intermediate"])
    check("статусы не пересекаются между группами", len(all_codes) == len(set(all_codes)))
    for required in ("IMPLEMENTED", "REFUSEDBYBANK", "REQUISITEERROR", "CHECKERROR", "CARD2"):
        check("статус %s описан" % required, required in all_codes)

    # 6. Ссылки между файлами скилла не ведут в никуда.
    link_pattern = re.compile(r"(?:references|assets|scripts)/[A-Za-z0-9_./-]+\.md|references/[a-z-]+\.md")
    seen = set()
    for folder in ("", "references"):
        base = os.path.join(ROOT, folder) if folder else ROOT
        for filename in sorted(os.listdir(base)):
            if not filename.endswith(".md"):
                continue
            with open(os.path.join(base, filename), encoding="utf-8") as handle:
                text = handle.read()
            for target in link_pattern.findall(text):
                seen.add(target)
    broken = [target for target in sorted(seen) if not os.path.exists(os.path.join(ROOT, target))]
    check("все ссылки на файлы скилла существуют", not broken, str(broken))
    check("ссылок на файлы найдено достаточно", len(seen) >= 10, "найдено %d" % len(seen))

    # 7. Примеры конфигурации — валидный JSON.
    clients_dir = os.path.join(ROOT, "assets", "mcp-clients")
    for filename in sorted(os.listdir(clients_dir)):
        if not filename.endswith(".json"):
            continue
        path = os.path.join(clients_dir, filename)
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
            check("конфиг %s читается как JSON" % filename, "mcpServers" in data)
        except ValueError as error:
            check("конфиг %s читается как JSON" % filename, False, str(error))

    # 8. Bash-скрипты совместимы с bash 3.2 (macOS по умолчанию): только синтаксический контроль.
    for script in ("check_env.sh", "check_mcp.sh"):
        result = subprocess.run(["bash", "-n", os.path.join(HERE, script)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        check("синтаксис %s корректен" % script, result.returncode == 0,
              result.stderr.decode("utf-8", "replace"))

    # 9. Secrets не должны попадать в файлы репозитория.
    # Собственный файл проверки исключается: образцы паттернов живут в нём самом.
    secret_patterns = [
        ("закрытый ключ", "BEGIN" + " PRIVATE KEY"),
        ("подпись JWT в конфиге", "Bearer " + "ey"),
        ("длинная base64-строка", r"[A-Za-z0-9+/]{80,}={0,2}"),
    ]
    suspicious = []
    for folder, _, files in os.walk(ROOT):
        if ".git" in folder:
            continue
        for filename in files:
            path = os.path.join(folder, filename)
            if not filename.endswith((".md", ".sh", ".py", ".json", ".example")):
                continue
            if os.path.abspath(path) == os.path.abspath(__file__):
                continue
            with open(path, encoding="utf-8", errors="ignore") as handle:
                body = handle.read()
            for title, pattern in secret_patterns:
                if re.search(pattern, body):
                    suspicious.append("%s: %s" % (os.path.relpath(path, ROOT), title))
    check("в файлах скилла нет секретов и ключей", not suspicious, str(suspicious))

    print()
    if failures:
        print("ПРОВАЛЕНО проверок: %d" % len(failures))
        return 1
    print("Все проверки пройдены")
    return 0


if __name__ == "__main__":
    sys.exit(main())

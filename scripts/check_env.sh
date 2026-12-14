#!/usr/bin/env bash
# Проверка окружения перед работой с Sber API через MCP.
# Токена не требует: проверяет инструменты, доверие к цепочкам и доступность контуров.
# Значения секретов не печатает — только факт, что переменная задана.

set -uo pipefail

ok()   { printf 'OK    %s\n' "$1"; }
warn() { printf 'WARN  %s\n' "$1"; }
bad()  { printf 'FAIL  %s\n' "$1"; }
info() { printf 'INFO  %s\n' "$1"; }

failures=0
SBERAPI_ENV="${SBERAPI_ENV:-sandbox}"

printf '=== 1. Инструменты ===\n'
for tool in curl openssl python3; do
  if command -v "$tool" >/dev/null 2>&1; then
    ok "$tool доступен ($(command -v "$tool"))"
  else
    bad "$tool не найден — установи или добавь в PATH"
    failures=$((failures + 1))
  fi
done

printf '\n=== 2. Контур ===\n'
case "$SBERAPI_ENV" in
  sandbox) host="fintech-test.sberbank.ru"; info "контур: песочница" ;;
  prod)    host="fintech.sberbank.ru";      info "контур: промышленный" ;;
  *)       bad "SBERAPI_ENV='$SBERAPI_ENV' — ожидалось sandbox или prod"; failures=$((failures + 1)); host="fintech-test.sberbank.ru" ;;
esac

printf '\n=== 3. Доступность %s:9443 ===\n' "$host"
if curl --silent --output /dev/null --connect-timeout 8 \
     --max-time 15 "https://$host:9443/" 2>/dev/null; then
  ok "$host:9443 отвечает"
else
  # Ответ с ошибкой TLS или HTTP-кодом тоже означает, что TCP-соединение прошло.
  if curl --silent --insecure --output /dev/null --connect-timeout 8 \
       --max-time 15 "https://$host:9443/" 2>/dev/null; then
    warn "$host:9443 отвечает, но доверие к сертификату не проходит — см. шаг 4"
  else
    bad "$host:9443 недоступен: проверь DNS, фаервол, корпоративный прокси (порт 9443 нестандартный)"
    failures=$((failures + 1))
  fi
fi

printf '\n=== 4. Доверенные цепочки ===\n'
if openssl s_client -connect "$host:9443" -servername "$host" </dev/null >/dev/null 2>&1; then
  ok "цепочка сервера проходит проверку в системном хранилище"
else
  err_text=$(openssl s_client -connect "$host:9443" -servername "$host" </dev/null 2>&1 | grep -m1 'verify error' || true)
  if [ -n "${err_text:-}" ]; then
    bad "корневой сертификат не доверен: $err_text"
  else
    bad "рукопожатие TLS не прошло по другой причине"
  fi
  info "установи корни Сбера и Минцифры, команды — references/nastroyki-tls.md, раздел «Установка»"
  failures=$((failures + 1))
fi

printf '\n=== 5. Переменные окружения ===\n'
check_var() {
  local name="$1" required="$2" value=""
  value="${!name:-}"
  if [ -n "$value" ]; then
    ok "$name задана (длина ${#value})"
    if [ "$name" = "SBERAPI_PFX_PATH" ] && [ ! -f "$value" ]; then
      bad "$name указывает на несуществующий файл"
      failures=$((failures + 1))
    fi
  elif [ "$required" = "required" ]; then
    bad "$name не задана"
    failures=$((failures + 1))
  else
    warn "$name не задана"
  fi
}

check_var SBERAPI_ACCESS_TOKEN required
check_var SBERAPI_PFX_PATH required
check_var SBERAPI_PFX_PASSWORD required
check_var SBERAPI_CA_BUNDLE optional
check_var SBERAPI_CLIENT_ID optional

if [ -n "${SBERAPI_CA_BUNDLE:-}" ] && [ ! -f "${SBERAPI_CA_BUNDLE}" ]; then
  bad "SBERAPI_CA_BUNDLE указывает на несуществующий файл"
  failures=$((failures + 1))
fi

printf '\n=== 6. Целостность контейнера ===\n'
if [ -n "${SBERAPI_PFX_PATH:-}" ] && [ -f "${SBERAPI_PFX_PATH}" ] && command -v openssl >/dev/null 2>&1; then
  if openssl pkcs12 -in "$SBERAPI_PFX_PATH" -passin env:SBERAPI_PFX_PASSWORD -info -noout >/dev/null 2>&1; then
    ok "контейнер открывается, пароль верный"
    not_after=$(openssl pkcs12 -in "$SBERAPI_PFX_PATH" -passin env:SBERAPI_PFX_PASSWORD -clcerts -nokeys 2>/dev/null \
                | openssl x509 -noout -enddate 2>/dev/null | cut -d= -f2 || true)
    if [ -n "${not_after:-}" ]; then
      info "сертификат действует до: $not_after"
    fi
    subject=$(openssl pkcs12 -in "$SBERAPI_PFX_PATH" -passin env:SBERAPI_PFX_PASSWORD -clcerts -nokeys 2>/dev/null \
              | openssl x509 -noout -subject 2>/dev/null || true)
    [ -n "${subject:-}" ] && info "$subject"
  else
    bad "контейнер не открылся: неверный пароль или это не PKCS#12"
    failures=$((failures + 1))
  fi
else
  warn "контейнер не проверен (файл или openssl недоступны)"
fi

printf '\n=== Итог ===\n'
if [ "$failures" -eq 0 ]; then
  ok "замечаний нет — переходи к scripts/check_mcp.sh"
  exit 0
fi
bad "проблем: $failures — разбери строки FAIL, затем повтори запуск"
exit 1

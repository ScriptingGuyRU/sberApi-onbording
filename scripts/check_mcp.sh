#!/usr/bin/env bash
# Проверка связности с MCP-сервером Sber API: initialize и tools/list.
# Читает переменные окружения, значений секретов не печатает.
# Запуск: SBERAPI_ENV=sandbox bash scripts/check_mcp.sh statement

set -uo pipefail

ok()   { printf 'OK    %s\n' "$1"; }
warn() { printf 'WARN  %s\n' "$1"; }
bad()  { printf 'FAIL  %s\n' "$1"; }
info() { printf 'INFO  %s\n' "$1"; }

# Маскировка секретов в выводимых текстах. Банк печатает access_token в message
# ответа 401, поэтому любой вывод ответа проходит через эту функцию.
mask() {
  local text="$1"
  if [ -n "${SBERAPI_ACCESS_TOKEN:-}" ]; then
    text="${text//${SBERAPI_ACCESS_TOKEN}/<токен скрыт>}"
  fi
  printf '%s' "$text" | sed -E 's/(Access Token )[^",}]+/\1<токен скрыт>/g'
}

SBERAPI_ENV="${SBERAPI_ENV:-sandbox}"
SERVER="${1:-${SBERAPI_SERVER:-statement}}"

case "$SERVER" in
  payment)     path="/fintech/api/business-payments/mcp" ;;
  invoice)     path="/fintech/api/business-payments/mcp" ;;
  statement)   path="/fintech/api/statement/mcp" ;;
  client_info) path="/fintech/api/client-info/mcp" ;;
  encashment)  path="/fintech/api/encashment/mcp" ;;
  placement)   path="/fintech/api/placement/mcp" ;;
  *) bad "неизвестное направление '$SERVER'. Доступны: payment, invoice, statement, client_info, encashment, placement"; exit 2 ;;
esac

if [ "$SBERAPI_ENV" = "prod" ]; then
  base="https://fintech.sberbank.ru:9443"
else
  base="https://fintech-test.sberbank.ru:9443"
fi
url="$base$path"

missing=0
for var in SBERAPI_ACCESS_TOKEN SBERAPI_PFX_PATH SBERAPI_PFX_PASSWORD; do
  if [ -z "${!var:-}" ]; then bad "$var не задана — экспортируй значения из секрет-хранилища (см. assets/env.example)"; missing=1; fi
done
[ "$missing" -eq 1 ] && exit 2

curl_opts=(--silent --show-error --max-time 30 --cert-type P12 --cert "${SBERAPI_PFX_PATH}:${SBERAPI_PFX_PASSWORD}")
if [ -n "${SBERAPI_CA_BUNDLE:-}" ]; then
  curl_opts+=(--cacert "$SBERAPI_CA_BUNDLE")
fi
# Примечание: пароль контейнера попадает в аргументы процесса curl. На многопользовательской
# машине это видно другим пользователям через ps — при таком подключении держи процесс в своей сессии.

common_headers=(
  --header "Authorization: Bearer ${SBERAPI_ACCESS_TOKEN}"
  --header 'Content-Type: application/json'
  --header 'Accept: application/json, text/event-stream'
)

tmpdir=$(mktemp -d)
trap 'rm -rf "$tmpdir"' EXIT

info "контур: $SBERAPI_ENV"
info "направление: $SERVER"
info "адрес: $url"

printf '\n=== Шаг 1. initialize ===\n'
init_body='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"sberapi-start-mcp-skill-probe","version":"0.1.0"}}}'
code=$(curl "${curl_opts[@]}" "${common_headers[@]}" \
  -D "$tmpdir/h1" -o "$tmpdir/b1" -w '%{http_code}' \
  -X POST --data "$init_body" "$url" 2>"$tmpdir/e1" || echo "000")

if [ ! -s "$tmpdir/e1" ] || [ "$code" != "000" ]; then
  errout=$(mask "$(cat "$tmpdir/e1")")
  [ -n "$errout" ] && warn "stderr curl: $errout"
fi
info "HTTP-статус: $code"

session=$(grep -i '^mcp-session-id:' "$tmpdir/h1" 2>/dev/null | tail -1 | sed -E 's/^[^:]+:[[:space:]]*//' | tr -d '\r\n' || true)
if [ -n "$session" ]; then
  ok "сервер выдал идентификатор сессии (длина ${#session})"
else
  info "заголовок mcp-session-id не пришёл — продолжаем без него"
fi

if [ "$code" = "000" ]; then
  bad "соединение не установлено"
  info "разбор: references/oshibki.md, разделы «Уровень сети» и «Уровень TLS»"
  exit 1
fi

case "$code" in
  401|403)
    bad "доступ отклонён на уровне авторизации"
    printf '%s\n' "$(mask "$(cat "$tmpdir/b1")")" | head -c 600; printf '\n'
    info "разбор: references/oshibki.md, разделы «Уровень авторизации» и «Уровень прав доступа»"
    exit 1 ;;
  2*) : ;;
  *)
    bad "неожиданный статус $code"
    printf '%s\n' "$(mask "$(cat "$tmpdir/b1")")" | head -c 600; printf '\n'
    exit 1 ;;
esac

server_name=$(grep -o '"serverInfo"[^}]*}' "$tmpdir/b1" 2>/dev/null | grep -o '"title"[[:space:]]*:[[:space:]]*"[^"]*"\|"name"[[:space:]]*:[[:space:]]*"[^"]*"' | head -1 | sed -E 's/.*:[[:space:]]*"([^"]*)"/\1/' || true)
protocol=$(grep -o '"protocolVersion"[[:space:]]*:[[:space:]]*"[^"]*"' "$tmpdir/b1" 2>/dev/null | head -1 | sed -E 's/.*:[[:space:]]*"([^"]*)"/\1/' || true)
[ -n "$server_name" ] && ok "сервер представился: $server_name"
[ -n "$protocol" ] && info "версия протокола: $protocol"

session_headers=()
if [ -n "$session" ]; then session_headers=(--header "Mcp-Session-Id: $session"); fi

printf '\n=== Шаг 2. notifications/initialized ===\n'
code2=$(curl "${curl_opts[@]}" "${common_headers[@]}" "${session_headers[@]}" \
  -o /dev/null -w '%{http_code}' -X POST \
  --data '{"jsonrpc":"2.0","method":"notifications/initialized"}' "$url" || echo "000")
if [ "$code2" = "200" ] || [ "$code2" = "202" ] || [ "$code2" = "204" ]; then
  ok "уведомление принято ($code2)"
else
  warn "уведомление вернуло $code2 — некоторые серверы его не требуют, пробуем дальше"
fi

printf '\n=== Шаг 3. tools/list ===\n'
code3=$(curl "${curl_opts[@]}" "${common_headers[@]}" "${session_headers[@]}" \
  -D "$tmpdir/h3" -o "$tmpdir/b3" -w '%{http_code}' -X POST \
  --data '{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}' "$url" || echo "000")
info "HTTP-статус: $code3"

if [ "$code3" = "000" ] || [ "${code3:0:1}" != "2" ]; then
  printf '%s\n' "$(mask "$(cat "$tmpdir/b3")")" | head -c 800; printf '\n'
  bad "список инструментов не получен"
  exit 1
fi

tools=$(grep -o '"name"[[:space:]]*:[[:space:]]*"[^"]*"' "$tmpdir/b3" | sed -E 's/.*"([^"]*)"$/\1/' | sort -u)
count=$(printf '%s\n' "$tools" | sed '/^$/d' | wc -l | tr -d ' ')

if [ "$count" = "0" ]; then
  bad "список инструментов пуст"
  info "почти всегда это отсутствующий scope: references/mcp-podklyuchenie.md, раздел «Почему список инструментов пустой»"
  exit 1
fi

ok "получено инструментов: $count"
printf '%s\n' "$tools" | sed '/^$/d' | sed 's/^/      /'

expected_statement="statement.get_rur_increment statement.get_rur_transactions statement.get_summary"
expected_payment="correspondent_rur.get rur_payment.create_invoice rur_payment.get_credit_info rur_payment.get_state"
expected_invoice="invoice.create invoice.get_details invoice.get_state"
expected_client_info="accounts.get_list client_info.get_card_index client_info.get_requisites"
expected_encashment="encashment.get_contracts_list encashment.get_objects_list_by_contract"
expected_placement="deposit.get_autoquote deposit.get_commercial_offers minimum_balance.get_autoquote minimum_balance.get_commercial_offers"
eval "expected=\$expected_$SERVER"

missing_tools=""
for t in $expected; do
  printf '%s\n' "$tools" | grep -qx "$t" || missing_tools="$missing_tools $t"
done

printf '\n=== Итог ===\n'
if [ -n "$missing_tools" ]; then
  warn "в списке нет ожидаемых инструментов:$missing_tools"
  info "варианты: банк переименовал инструмент (сверь со страницей направления), либо доступ урезан по scope"
  info "частный случай scope: автокотировка в placement требует DEPOSIT_REQUEST и MINIMUMBALANCE_REQUEST, счёт на оплату требует BILL_INVOICE"
else
  ok "ожидаемые инструменты присутствуют — можно делать первый читающий вызов (references/mcp-prompty.md)"
fi

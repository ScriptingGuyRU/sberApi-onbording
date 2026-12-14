# Адреса и контакты

Всё, что подставляется в команды и конфиги, в одном месте. Не переписывай адреса из памяти — сверяй здесь.

## Контуры банка

| Что | Значение |
|---|---|
| Вход в СберБизнес | `https://sbi.sberbank.ru:9443/ic/ufs/login.html` |
| Витрина «Подключить Sber API» | `https://sbi.sberbank.ru:9443/ic/dcb/index.html#/shop/all-products?product_code=api` |
| Ссылка авторизации через СберБизнес ID (промышленный) | `https://sbi.sberbank.ru:9443` |
| API-запросы, промышленный контур | `https://fintech.sberbank.ru:9443` |
| API-запросы, тестовый контур (песочница) | `https://fintech-test.sberbank.ru:9443` |

Порт 9443 нетипичен для веб-трафика: учитывай это в правилах фаервола и корпоративного прокси.

## Путевые сегменты MCP-серверов

Добавляются к адресу контура. Машиночитаемая копия со списком инструментов: `assets/mcp-servers.json`.

| Направление | Путь |
|---|---|
| Рублевое платежное поручение | `/fintech/api/business-payments/mcp` |
| Счет на оплату | `/fintech/api/business-payments/mcp` (тот же адрес, направление задаётся scope `BILL_INVOICE`) |
| Выписка | `/fintech/api/statement/mcp` |
| Информация о клиенте | `/fintech/api/client-info/mcp` |
| Инкассация | `/fintech/api/encashment/mcp` |
| Депозиты и неснижаемый остаток | `/fintech/api/placement/mcp` |

Сверка путей и инструментов — 2026-12-14 по страницам `mcp/*`. Направлений шесть, адресов пять: счета на оплату и платёжные поручения используют один эндпоинт.

## Методы авторизации

| Метод | Назначение |
|---|---|
| `/v1/oauth/authorize` | ссылка авторизации, Scope v1 |
| `/v2/oauth/authorize` | ссылка авторизации, Scope v2 (перечень операций) |
| `/ic/sso/api/v2/oauth/token` | обмен кода на токены и обновление пары |
| `/v1/change-client-secret` | перевыпуск `client_secret` |
| `/v1/crypto`, `/v1/crypto/eio` | криптоинформация, `certificateUuid` для подписания |
| `/v1/crypto/cert-requests/{externalId}/state` | статус выпуска сертификата ЭП (для ЕИО — `/v1/crypto/cert-requests/eio/{externalId}/state`) |

## REST-пути, проверенные прогонами (2026-12-07, песочница)

| Путь | Комментарий |
|---|---|
| `/fintech/api/v2/statement/summary` | сводка выписки; обязательны `accountNumber`, `statementDate` |
| `/fintech/api/v2/statement/transactions` | операции; плюс `page` (от 1) и `size` |
| `/fintech/api/v2/statement/increment` | инкрементальная выборка |
| `/fintech/api/v1/statement/*` | не существует: `404` + `234.1-1012` |

## Ссылки на подписание документов

Шаблон: `{контур}/ic/ufs/rpp-light/index.html#/payment-creator/{externalId}`

| Контур | `{контур}` |
|---|---|
| Тестовый | `https://efs-sbbol-ift-web.testsbi.sberbank.ru:9443` |
| Промышленный, пользователь с СМС-защитой | `https://sbi.sberbank.ru:9443` |
| Промышленный, пользователь с токеном | `http://localhost:28016` (локальный сервис СберБизнес Онлайн на машине пользователя) |

## Сертификаты и доверенные цепочки

| Что | Адрес |
|---|---|
| Цепочка промышленных TLS-сертификатов (zip) | `https://cdn-app.sberdevices.ru/misc/0.0.0/assets/bsm-docs/f8dd5e00_chain_prom.zip` |
| Публичный ключ банка для проверки подписи `id_token` | `https://cdn-app.sberdevices.ru/misc/0.0.0/assets/bsm-docs/6020194e_sberca-root-ext.crt` |
| Сертификаты Минцифры | `https://www.sberbank.ru/ru/certificates` |

## Контакты

| Куда | Когда |
|---|---|
| `supportdbo2@sberbank.ru` | технические вопросы по каналу, промышленные настройки, выпуск сертификата по CSR, активация полигона |
| **0321** (с мобильного 8 800 555-55-50) | вопросы доступа в СберБизнес, добавление пользователей, открытие счёта |
| Чат в системе СберБизнес | вопросы по профилю подписанта, создание учётной записи |
| Персональный менеджер клиента | сроки, юридические условия, тарифы, открытие счёта |

## Документация

Раздел подключения: `https://developers.sber.ru/docs/ru/sber-api/start/overview` и соседние страницы `connection-api`, `lk`, `connect`, `personal-area`, `recommendations`, `sandbox`, `prom-stand`, `oauth`, `tls`, `eds-in-api`, `webhooks/overview`, `styleguide`.

Раздел MCP: `https://developers.sber.ru/docs/ru/sber-api/mcp/overview` и страницы серверов `mcp-payment`, `mcp-payment-invoice`, `mcp-statement`, `mcp-client-info`, `mcp-encashment`, `mcp-placement`.

Условия канала: Приложение «Условия предоставления канала Sber API» — `https://www.sberbank.ru/common/img/uploaded/files/pdf/legal/remote_business/usl_sbbol.pdf`.

Протокол MCP: `https://modelcontextprotocol.io/introduction`.

# Архитектура hellen-agora

## Назначение

Агора — оболочка, которая соединяет модули: знает, какие плагины есть и как
их позвать, но не знает, что такое «сессия» или «фасет». Домен приходит
через контракт модели; данные — через провайдер.

## Модули

| Модуль | Роль |
|---|---|
| `alpha` | DTO плагинов: вид, манифест, rejected |
| `beta` | реестр: discovery, проверка контракта, `create` |
| `gamma` | HTTP API v1, контракт маршрутов, сервер |
| `delta` | встроенный `ledger`-провайдер и `AgoraResolver` |
| `epsilon` | независимые сервисы (каркас) |
| `iota` | утилиты (каркас) |
| `mu` | `__version__`, `CONTRACT_VERSION`, `CORE_CONTRACT` |
| `sigma` | журналирование |
| `zeta` | эксперименты (каркас) |
| `psi` | контракты, `build_api`, каркасное приложение |

Модули независимы; связи через `psi/contracts/`.

## Реестр плагинов

`PluginRegistry` читает entry points групп `hellen.provider`,
`hellen.storage`, `hellen.source`, `hellen.analyzer`. Точка входа может
вернуть `PluginManifest`, callable или mapping:

```python
{"requires_contract": ">=9,<10", "factory": make_provider}
```

Правила:

- нет `requires_contract` — `rejected` с причиной (fail-closed);
- `requires_contract` не содержит `CORE_CONTRACT` — `rejected`;
- битый specifier, import error, дубль имени — `rejected`;
- встроенные модули проходят ту же проверку, что сторонние;
- `create(name, options)` вызывает фабрику только по запросу.

Реестр не импортирует внутренности плагинов и не роняет продукт из-за
одного плохого плагина.

## API как данные

`gamma/public/api_contract.py`:

- `API_VERSION = "1"`;
- `API_HEADER = "X-Agora-Api"`;
- `ENDPOINTS` — единственный источник для `GET /api/v1` и контрактного
  теста.

`IMPLEMENTED` в `http_api.py` — маршруты, которые API реально обслуживает.
Тест сверяет множества: расхождение — провал, а не «забыли дописать».

## HTTP-слой

`AgoraApi.handle(method, path, headers)` — чистая функция над реестром и
провайдером; сервер (`http_server.py`) только читает запрос и пишет JSON.
Это позволяет тестировать маршруты без сокета.

- `GET /health` — открытая проба.
- `GET /api/v1` — версия, маршруты, провайдеры, rejected.
- `GET /api/v1/schema` — `schema_to_data` модели + `readonly`.
- `GET /api/v1/providers` — available/rejected.
- `GET /api/v1/entities` — `kind` (категориальная ось), `text`
  (`contains` по text-оси), `limit`, `offset`; карточки объектов.
- `GET /api/v1/entities/{id}` — карточка + `ETag` из `rev`.
- Любой не-GET — `405 readonly`; API v1 не пишет.

Карточка: `id`, `kind`, `address`, `rev`, `readonly`, `provenance`,
`facets` (значения через кодек модели). Никаких доменных веток и скаляров.

## Встроенный провайдер

`delta/_internal/builtin.py` объявляет `ledger`-плагин:

- `kind=provider`;
- `requires_contract=">=9,<10"` (контракт модели 9);
- фабрика принимает `options.root` и вызывает `hellen_bridge.build_provider`.

Агора не импортирует bridge в ядре: зависимость живёт в плагине; при
желании его можно не включать.

## Чего пока нет

- Auth/token/cookie/CSRF, проекты, sync, артефакты, журнал/undo.
- UI (`hellen-ui`) и `readonly` в нём.
- Инкрементального индекса провайдера.
- `hellen.storage`-плагинов: API v1 работает через `provider`.

## Проверка

`hellen check .`: ruff, mypy strict, import-linter, pytest. Контракт
маршрутов — `tau/gamma/test_api.py`; реестр — `tau/beta/test_registry.py`;
сборка с летописью — `tau/psi/test_bootstrap.py`.

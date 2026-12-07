# hellen-agora

Шлюз и хостинг модулей Hellenic. Не знает домен: знает, какие модули
установлены, как их позвать и как отдать generic-объекты модели по HTTP.
Headless — штатный режим.

## Что здесь есть

| Понятие | Смысл |
|---|---|
| `PluginManifest` | манифест плагина как данные: имя, вид, `requires_contract`, фабрика |
| `PluginRegistry` | discovery через entry points, проверка контракта, `rejected` с причиной |
| `AgoraApi` | HTTP `/api/v1`: generic-объекты, схема, провайдеры, `readonly` |
| `AgoraResolver` | встроенный provider-плагин `ledger` поверх `hellen-bridge` |
| `ENDPOINTS` | маршруты как данные; контрактный тест сверяет с реализацией |

Виды плагинов: `provider`, `storage`, `source`, `analyzer`. Группы entry
points: `hellen.provider`, `hellen.storage`, `hellen.source`,
`hellen.analyzer`. Плагин без `requires_contract` отклоняется — fail-closed.

## API v1

| Метод | Путь | Что |
|---|---|---|
| `GET` | `/api/v1` | версия, маршруты, провайдеры, rejected |
| `GET` | `/api/v1/schema` | схема модели провайдера |
| `GET` | `/api/v1/providers` | принятые и отклонённые плагины |
| `GET` | `/api/v1/entities` | объекты: `kind`, `text`, `limit`, `offset` |
| `GET` | `/api/v1/entities/{id}` | карточка и `ETag` |

`GET /health` — открытая проба живости. Все остальные методы — `405
readonly`: v1 не пишет.

Пример S1-запроса:

```bash
curl 'http://127.0.0.1:8765/api/v1/entities?kind=session&limit=20'
curl 'http://127.0.0.1:8765/api/v1/entities?kind=turn&text=контракт'
curl 'http://127.0.0.1:8765/api/v1/entities/t_...'
```

Клиент объявляет версию заголовком `X-Agora-Api` (`1` или `>=1,<2`);
несовместимый получает `400 api_version`, а не пустой экран.

## Сборка

```python
from pathlib import Path
from hellen_agora.psi.bootstrap import build_api

api = build_api(Path("/tmp/ledger"))
```

`build_api` собирает реестр с встроенным `ledger`-провайдером, создаёт
`IProvider` через фабрику и отдаёт `AgoraApi`. Сервер:

```python
from hellen_agora.gamma.public import serve

serve(api, port=8765).serve_forever()
```

## Границы

- Агора не импортирует ledger/axis напрямую: провайдер приходит плагином,
  объекты — через контракт модели.
- Никаких `if kind == "session"`: `kind` — обычный фильтр.
- UI — отдельный продукт; Агора отдаёт только HTTP-контракт.
- `readonly` — свойство API v1 и провайдера, а не флаг клиента.

## Чего пока нет

- Аутентификации, проектов, sync, артефактов, журнала/undo — следующие
  срезы.
- `readonly` в UI и сам UI (`hellen-ui`).
- Инкрементального индекса: провайдер читает логи при каждом запросе.

## Проверка

```bash
uv sync --extra dev
make check          # или: hellen check .
```

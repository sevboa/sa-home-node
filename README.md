# sa-home-node

Ядро распределённого домашнего роя машин на Python 3.11+. Каждая машина запускает автономный демон ноды (`sa_home_node/node.py`), который поддерживает P2P-сетку с соседями по протоколу v0, управляет жизненным циклом служб, координирует аренду синглтонов, реплицирует конфигурации, контент и пакеты плагинов, снимает телеметрию хоста и обслуживает запечатанные бэкапы.

Все прикладные подсистемы — интерфейсы взаимодействия, доменные службы и персональный контент — вынесены во внешние плагины, подключаемые через entry points `sa_home_node.plugins`.

## Экосистема `sa-home`

| Репозиторий | Доступ | Назначение |
|---|---|---|
| `sa-home-node` (этот репозиторий) | публичный | Ядро роя: супервизор, протокол v0, P2P-маршрутизация, аренда синглтонов с fencing, репликация конфигов/контента/wheel-пакетов, мониторинг (`monitor`), хаб метрик (`metrics`), запечатанные бэкапы, WoL, отложенные задачи (`tasks`), фиксапы хоста, API плагинов. |
| [`sa-home-telegram`](https://github.com/sevboa/sa-home-telegram) | публичный | Плагин Telegram-бота (`bot`). |
| [`sa-home-devlab`](https://github.com/sevboa/sa-home-devlab) | публичный | Плагин мастерской агентов (`devlab`). |
| Прикладные плагины и контент (`sa-home-plugins`, `sa-home-content`) | приватные | Персональные доменные плагины и файлы контента; подключаются через entry points `sa_home_node.plugins` и `[node].content_dir`. |
| [`sa-home-bot`](https://github.com/sevboa/sa-home-bot) | публичный (архив) | Исходный монолитный прототип, выведенный из эксплуатации после разделения архитектуры. |

## Архитектура

```mermaid
flowchart TD
    Daemon["Демон ноды (sa_home_node/node.py)"]
    Proto["ProtoServer (Unix 0600 / TCP auth)"]
    Swarm["Swarm (NodeRouter, PeerLink, EventRelay, PresenceWatcher)"]
    Discovery["SwarmDiscovery (UDP HMAC-SHA256)"]
    Sup["Supervisor (слоты назначений и автослужбы)"]
    InProc["InProcessService (задача asyncio)"]
    Proc["ProcessService (sa-home-node service --plugin=owner)"]
    Lease["LeaseManager (аренда синглтонов и fencing)"]
    Repl["Репликаторы (ConfigReplicator, ContentReplicator, WheelReplicator)"]
    Builtin["Встроенные плагины (monitor, tasks, metrics)"]
    External["Внешние плагины (entry points sa_home_node.plugins)"]

    Daemon --> Proto
    Daemon --> Swarm
    Daemon --> Sup
    Daemon --> Lease
    Daemon --> Repl
    Swarm --> Proto
    Swarm --> Discovery
    Sup --> InProc
    Sup --> Proc
    Lease -. управляет синглтонами .-> Sup
    Repl -. обновляет и перезапускает .-> Sup
    Builtin --> Sup
    External --> Sup
```

Основные подсистемы ядра:

- **Слой протокола и роя** (`proto/`, `swarm/`): NDJSON v0 поверх локального Unix-сокета и TCP, маршрутизация запросов с ретрансляцией по стоимости пути (`RTT + loss * penalty`) и гистерезисом, дедуплицируемая шина событий (`EventRelay`) и контроль присутствия (`PresenceWatcher`).
- **Супервизор и аренда** (`services/`): единая таблица служб (`ServiceTable`), процессные и встроенные слоты с экспоненциальной паузой перезапуска, автозапуск по предикату (`ServiceSpec.auto`), координация синглтонов (`LeaseManager`), репликация пакетов настроек (`ConfigReplicator`) и контента (`ContentReplicator`).
- **Встроенные плагины**:
  - `monitor` — датчики температур (CPU/GPU/диски), SMART, host-метрики `/proc`, политики порогов и baseline, встроенный Prometheus-экспортёр (`promexport.py`);
  - `tasks` — очередь отложенных задач на SQLite с упреждающим Wake-on-LAN прогревом цели и ожиданием событий роя;
  - `metrics` — служба `metrics-hub` и фиксапы развёртывания VictoriaMetrics + Grafana на выделенном хабе.

## Ключевые инженерные гарантии

- **Транспортная аутентификация**: TCP-соединения требуют первичного сообщения `auth` с проверкой токена роя за постоянное время (`hmac.compare_digest` в `proto/server.py`); датаграммы UDP-discovery подписаны HMAC-SHA256 (`swarm/discovery.py`); локальный Unix-сокет создаётся с правами `0600`. На обеих сторонах TCP выставляются `SO_KEEPALIVE` и `TCP_USER_TIMEOUT` (`TCP_MAXRT` на Windows) в дополнение к прикладному heartbeat.
- **Аренда синглтонов и fencing**: `LeaseManager` (`services/lease.py`) выбирает владельца по детерминированному рангу `(active/standby, priority, node_id)` после периода стабилизации линков (`lease_settle_s`). Служба, вытесненная конкурирующим экземпляром, поднимает `ServiceFenced` (код выхода `11`, `FENCED_EXIT_CODE`), после чего слот не перезапускается и аренда выдерживает `FENCED_HOLDOFF_S = 300 с`.
- **Отказоустойчивое хранение**: `Database` (`db.py`) открывает SQLite в режиме WAL с `foreign_keys=ON`, `busy_timeout=5000` и опциональной проверкой `PRAGMA quick_check`. Состояние ноды (`node-state.json`) и пакеты настроек пишутся через `atomic_write_bytes` (`files.py`): временный файл в целевом каталоге, `os.fsync` файла, `os.replace` и `fsync` родительского каталога.
- **Запечатанные бэкапы с защитой от затирания**: пакеты identity и снапшоты БД шифруются гибридной схемой X25519 + HKDF-SHA256 + ChaCha20-Poly1305 с заголовком в AAD (`backup/sealed.py`); на хранителе и источнике хранится только публичный ключ получателя. Публикация разрешена только при наличии локального маркера `backup-publish.ok` (`backup/hold.py`), а хранилище сохраняет историю версий и отдельный слот `last_nonempty`.
- **Разделение привилегий**: демон ноды не вызывает `sudo` и не меняет конфигурацию ОС. Системные донастройки применяются оператором вручную через интерактивный `sa-home-node fix` (`fixups/runner.py`), а дочерние службы используют только узкие sudoers-правила на конкретные бинарники через неинтерактивный `sudo -n` (`process.py`, `fixups/privileged.py`).
- **Изоляция процессных плагинов**: супервизор запускает `process=True` службы с флагом `--plugin=<владелец>` (`services/supervisor.py`), и `run_service` грузит только плагин-владелец (`plugins_visible_to` в `plugins.py`). Вместе с ленивой подгрузкой `LAZY_FIELDS` дочерний процесс не импортирует чужие зависимости.

## Установка и быстрый старт

Требования: **Python 3.11+**. Основные зависимости (`aiosqlite`, `cryptography`, `psutil`, `pydantic-settings`) ставятся автоматически.

```bash
# Установка как инструмента (рекомендуется для узлов)
pipx install "git+https://github.com/sevboa/sa-home-node.git"

# Или редактируемая установка для разработки
git clone https://github.com/sevboa/sa-home-node.git
cd sa-home-node
pip install -e ".[dev]"
```

Для развёртывания рабочей ноды используйте мастер инициализации и фиксапы хоста:

```bash
sa-home-node init
sa-home-node fix
```

Для локальной проверки без настройки юнитов достаточно минимального конфига и эталонного плагина `example` (идёт в комплекте с пакетом):

```toml
# config.toml
[node]
id = "demo-node"
plugins = ["example"]
assignments = ["hello"]

[example]
interval_s = 5
```

```toml
# content/example.toml
greeting = "Привет из sa-home-node!"
```

Запуск ноды и базовые проверки через консоль управления (в другом терминале):

```bash
# Запуск ноды (остановка: Ctrl+C)
sa-home-node run --config config.toml

# Проверка статуса, списка действий и вызов команды
nodectl --config config.toml status
nodectl --config config.toml describe node
nodectl --config config.toml call node example_ping text=hello
```

> По умолчанию конфиг ищется по пути `~/.config/sa-home-bot/config.toml` (`DEFAULT_CONFIG` в `config.py`, сохранён для совместимости раскладки). Его всегда можно переопределить флагом `--config`.

## Написание плагина

Плагин — обычный Python-пакет, регистрирующий объект `Plugin` в группе entry points `sa_home_node.plugins`:

```toml
# pyproject.toml плагина
[project.entry-points."sa_home_node.plugins"]
my_plugin = "my_pkg.plugin:PLUGIN"
```

```python
# my_pkg/plugin.py
import asyncio
from pydantic import BaseModel
from sa_home_node.plugins import Plugin, ServiceContext, ServiceSpec


class MyConfig(BaseModel):
    interval_s: float = 30.0
    socket: str = "./data/my-worker.sock"


async def run_worker(ctx: ServiceContext) -> None:
    while True:
        greeting = ctx.content.text("my_plugin.banner", node=ctx.node_id)
        if ctx.swarm is not None:
            await ctx.swarm.emit("my_heartbeat", {"banner": greeting})
        await asyncio.sleep(ctx.config.interval_s)


PLUGIN = Plugin(
    name="my_plugin",
    config_model=MyConfig,
    services=(
        ServiceSpec("my-worker", run_worker),
    ),
    content_keys=("my_plugin.banner",),
    # Поля из LAZY_FIELDS можно указывать строкой "модуль:атрибут" для ленивой загрузки:
    # bot, fixups, backup, scrape_jobs, dashboards, ctl_commands
    fixups="my_pkg.fixups:build_fixups",
    ctl_commands="my_pkg.ctl:COMMANDS",
)
```

Полный эталонный пример со встроенной и процессной службой, `NodeAction` и `CtlCommand` — [src/sa_home_node/example/__init__.py](src/sa_home_node/example/__init__.py). Подробный справочник контракта плагинов — [docs/plugins.md](docs/plugins.md).

## CLI (`sa-home-node` и `nodectl`)

Пакет устанавливает два консольных скрипта (`pyproject.toml`):

- **`sa-home-node`** (`sa_home_node.cli:main`) — полный CLI узла:
  - `run` — запуск демона ноды;
  - `service` — запуск отдельной процессной или внешней службы (`--instance`, `--plugin`);
  - `fix` — проверка и применение фиксапов хоста (`--list`, `--dry-run`, `--only`);
  - `plugins` / `plugins build` — список установленных плагинов и сборка wheel-пакетов в `wheels/`;
  - `backup` — управление ключами, просмотр копий, восстановление и публикация запечатанных бэкапов (`keygen`, `list`, `restore`, `stage`, `apply`, `release`);
  - `ctl` — консоль управления работающей нодой;
  - `init` — интерактивный и неинтерактивный мастер первичной настройки;
  - `migrate` — инструменты переезда и проверки миграции данных (`check`, `unit`, `snapshot`, `verify`, `stand`).
- **`nodectl`** (`sa_home_node.ctl.nodectl:main`) — самостоятельный псевдоним `sa-home-node ctl`. Предоставляет все встроенные команды управления (`status`, `start`, `stop`, `restart`, `assign`, `unassign`, `join`, `restart_node`, `poweroff`, `reboot`, `suspend`, `events`, `call`, `describe`, `check_update`, `update`) и автоматически подгружает команды плагинов из `Plugin.ctl_commands`.

Подробнее: [docs/cli.md](docs/cli.md) и [docs/ctl.md](docs/ctl.md).

## Документация

Полное оглавление и карта модулей: [docs/README.md](docs/README.md).

| Документ | Содержание |
|---|---|
| [docs/architecture.md](docs/architecture.md) | Архитектура ядра, связи модулей, порядок запуска и останова `run_node`. |
| [docs/config.md](docs/config.md) | Схема `config.toml`, секции ядра и встроенных плагинов, правила разрешения путей. |
| [docs/protocol.md](docs/protocol.md) | Протокол роя v0: транспорт, NDJSON-конверт, типы сообщений, действия `node`, коды ошибок. |
| [docs/swarm.md](docs/swarm.md) | `PeerLink`, маршрутизация с ретрансляцией, `EventRelay`, `PresenceWatcher`, UDP discovery. |
| [docs/services.md](docs/services.md) | Назначения, `Supervisor`, процессные и встроенные слоты, аренда синглтонов, репликация пакетов. |
| [docs/lifecycle.md](docs/lifecycle.md) | `ShutdownBudget`, питание и блокеры, отложенный рестарт с парковкой, обновления и репликация колёс. |
| [docs/plugins.md](docs/plugins.md) | Контракт `Plugin`, `ServiceSpec`, `ServiceContext`, изоляция процессов, общие утилиты ядра. |
| [docs/content.md](docs/content.md) | `ContentStore`, раскладка и валидация шаблонов, `ContentReplicator`. |
| [docs/monitor.md](docs/monitor.md) | Встроенный плагин `monitor`: датчики, SMART, host-метрики, политики, `/metrics`. |
| [docs/metrics.md](docs/metrics.md) | Хаб метрик (`metrics-hub`), VictoriaMetrics + Grafana, `ScrapeJobSpec` и `DashboardSpec`. |
| [docs/backup.md](docs/backup.md) | Запечатанные бэкапы identity и снапшотов БД, маркер публикации, восстановление по SSH. |
| [docs/tasks.md](docs/tasks.md) | Очередь отложенных задач `tasks`, виды задач `TaskKind`, прогрев и окно срабатывания. |
| [docs/wake.md](docs/wake.md) | Wake-on-LAN (`send_wol`), поиск LAN-будильщика и доведение службы до готовности. |
| [docs/fixups.md](docs/fixups.md) | Идемпотентные фиксапы хоста, привилегированные примитивы, порядок сбора. |
| [docs/host.md](docs/host.md) | Платформенный слой `Host` (`LinuxHost` и `WindowsHost`). |
| [docs/cli.md](docs/cli.md) | Подкоманды и коды возврата `sa-home-node`. |
| [docs/ctl.md](docs/ctl.md) | Консоль управления `ctl` / `nodectl` и мастер `init`. |
| [docs/migrate.md](docs/migrate.md) | Проверка конфигов, онлайн-снапшоты SQLite, верификация и разворачивание стенда. |
| [docs/neighbor.md](docs/neighbor.md) | `NeighborGate`: заморозка соседнего процесса на время тяжёлых CPU-задач. |

## Разработка и проверки

```bash
pip install -e ".[dev]"
pytest -q
ruff check src tests
python tools/check_types.py --base <ref>
```

Правила гигиены кода для `src/` и `tests/`:
- Докстринги и обычные пояснительные комментарии не используются; документация живёт в `docs/`.
- Допустимы только инструментальные прагмы (`# noqa`, `# type:`, `# pragma:`, `# fmt:`, `# ruff:`) и однострочные пометки `# WHY:` / `# INVARIANT:` длиной не более 100 символов, не более 5 на файл.

## Лицензия

[PolyForm Noncommercial 1.0.0](LICENSE): использование, модификация и распространение разрешены в некоммерческих целях; коммерческое использование и продажа не допускаются.

# Архитектура ядра (`sa_home_node`)

Ядро — демон ноды домашнего роя: читает TOML-конфиг, загружает встроенные и внешние плагины (группа entry points `sa_home_node.plugins`), проверяет их секции конфига и ключи контента, поднимает транспорт роя и управляет жизненным циклом служб.

```mermaid
flowchart LR
    Config["config.toml + NodeState"] --> Node["run_node (node.py)"]
    Plugins["Встроенные + внешние плагины"] --> Node
    Content["ContentStore"] --> Node
    Node --> Swarm["Swarm (ProtoServer, NodeRouter, EventRelay)"]
    Node --> Sup["Supervisor"]
    Node --> Repl["ConfigReplicator / ContentReplicator / WheelReplicator"]
    Node --> Lease["LeaseManager"]
    Sup --> InProc["InProcessService"]
    Sup --> Proc["ProcessService (run_service)"]
    Proc -. локальный PeerLink .-> Swarm
    InProc -. InProcessTarget .-> Swarm
```

## Модули и связи

- [config.md](config.md) — TOML-конфиг ноды (`NodeConfig`, `NodeSection`, `ContentSection`) и валидация секций плагинов по требованию.
- [content.md](content.md) — `ContentStore` по ключам `<плагин>.<имя>` и файловым ключам `<плагин>/<путь>`, плюс `ContentReplicator`.
- [plugins.md](plugins.md) — модель `Plugin`, `ServiceSpec`, загрузка entry points, сборка `ServiceContext` и изоляция подпроцессов.
- [swarm.md](swarm.md) — `Swarm`, `SwarmApi`, `PeerLink`, маршрутизация `NodeRouter`, `EventRelay`, `PresenceWatcher`, `SwarmDiscovery`.
- [host.md](host.md) — слой платформы `Host`: TCP-опции, uptime, процессы и сигналы, питание, самоперезапуск, обновление, `NodeUnit`.
- [services.md](services.md) — `services/`: назначения, `ServiceTable`, `Supervisor`, `ProcessService` и `InProcessService`, `LeaseManager`, `InstanceStore`, `ConfigReplicator`, вклад `register_supervisor` в службу `node`.
- [lifecycle.md](lifecycle.md) — `lifecycle/`: питание и блокеры (`power.py`), хуки (`hooks.py`), обновление (`update.py`), сборка и репликация колёс (`build.py`, `dist.py`), бюджет останова и сторож (`shutdown.py`).
- [protocol.md](protocol.md) — протокол роя v0: транспорт, NDJSON-конверт, типы сообщений, `ProtoServer`, `ProtoClient`, `ServiceLink`.
- [monitor.md](monitor.md) — встроенный плагин `monitor`: датчики температур, SMART, host-метрики, расписание, политики, экспорт `/metrics`.
- [metrics.md](metrics.md) — встроенный плагин `metrics`: служба `metrics-hub`, генерация целей `file_sd` и дашбордов Grafana, фиксапы VictoriaMetrics и Grafana.
- [tasks.md](tasks.md) — встроенный плагин `tasks`: очередь отложенных задач, прогрев цели, исполнение по видам `TaskKind` или прямой команде.
- [backup.md](backup.md) — запечатанные бэкапы identity и снапшотов БД на напарнике: X25519 + ChaCha20-Poly1305, история версий, маркер публикации, восстановление по SSH.
- [wake.md](wake.md) — Wake-on-LAN (`send_wol` в службе `node`), кэш реквизитов соседей, `ensure_service_ready`, фиксап `wol-enable`.
- [fixups.md](fixups.md) — идемпотентные фиксапы хоста (sudoers, polkit, юниты, linger, пакеты, стек метрик); применяются оператором через `sa-home-node fix`.
- [neighbor.md](neighbor.md) — `NeighborGate`: заморозка соседнего процесса на время CPU-задач.
- [cli.md](cli.md) и [ctl.md](ctl.md) — корневой CLI `sa-home-node`, консоль управления `ctl` / `nodectl` и мастер `init` (`wizard/`).
- [migrate.md](migrate.md) — `migrate.py`, `migrate_data.py`, `migrate_stand.py`: проверка конфига, генерация юнита, онлайн-снапшоты SQLite, верификация и разворачивание стенда.
- Общие примитивы ядра: `db.py` (SQLite WAL), `files.py` (атомарная запись с `fsync`), `process.py` (подпроцессы и `sudo -n`), `promexport.py` (Prometheus HTTP-экспортёр), `requirements.py` (диагностика системных зависимостей), `openwebui/` (опциональный модуль сжатия истории диалогов).

## Порядок старта и останова (`run_node`)

Подробно с обоснованием — [lifecycle.md](lifecycle.md). Сборка выполняется в `sa_home_node/node.py`:

1. Загрузка `NodeConfig`, `load_plugins(cfg.node.plugins)`, `ContentStore`, `ServiceTable`, `NodeState`, сборка `Swarm`. Действия `Plugin.node_actions` регистрируются в `node_service.actions` до старта сервера.
2. Сборка `ServiceContext` для каждого плагина через `make_context` (валидация секций конфига и ключей контента происходит до запуска первой службы) и создание каталогов `ctx.data_dir`.
3. Установка обработчиков сигналов остановки хоста (`install_stop_handlers`) до `swarm.start()`.
4. Создание `InstanceStore`, вычисление действующих назначений (`effective(cfg.node.assignments, state.assignments)`), создание `Supervisor(assignments, table, factory, auto=table.auto_names(cfg))`.
5. Инициализация репликаторов и аренды:
   - `ConfigReplicator` (с `Plugin.replication_hooks` и `backup_hooks(...)` для репликации пакетов identity; сам `SnapshotBackup` собирается внутри служб плагинов через `backup.snapsync.build_backup`);
   - `ContentReplicator` (с учётом `[content].source`);
   - `LeaseManager`.
6. Регистрация вкладов в службу `node`: `register_supervisor`, `content_files` и действие `get_content_file`, `register_power`, `register_wake` (кэши реквизитов WoL ведут потребители, например `tasks/run.py`), `register_update`, `WheelReplicator` и `register_dist`.
7. Старт подсистем в строгом порядке:
   - `swarm.start()`;
   - добавление локальных целей роутера (`local_target` для назначенных служб);
   - `replicator.start()`;
   - `content_replicator.start()`;
   - `supervisor.start_all()`;
   - `lease.start()`;
   - `wheel_replicator.start()`;
   - фоновый запуск команд `[node].on_start` (`run_hooks`).
8. Останов под `ShutdownBudget` и сторожем `arm_hard_exit`:
   - `swarm.farewell()` (`node_leaving`);
   - `lease.stop()`;
   - `replicator.stop()`;
   - `wheel_replicator.stop()`;
   - `content_replicator.stop()`;
   - `supervisor.stop_all()`;
   - остановка локальных линков `router.local_services`;
   - `swarm.stop()`.

Сборка ноды — `run_node`, точка входа процессной или внешней службы — `run_service`. Политику перезапуска упавшей службы (`restart_delay_s` с экспоненциальным ростом до 5 мин, `stop_timeout_s`) реализует слот (`ProcessService` или `InProcessService`). Встроенная служба останавливается отменой задачи asyncio, процессная — сигналом хоста (`host.terminate`).

## Быстрый старт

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
greeting = "Привет!"
```

```bash
sa-home-node run --config config.toml   # остановка: Ctrl+C
```

Плагин `example` запускает встроенную службу `hello`, которая раз в `interval_s` пишет приветствие из контента в журнал и отправляет событие `example_greeting` в рой.

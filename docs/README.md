# Документация `sa-home-node`

Справочник архитектуры, протоколов, контрактов и инструментов ядра.

## Разделы документации

### Архитектура и конфигурация
- [architecture.md](architecture.md) — обзор ядра, связи модулей, порядок старта и останова `run_node`.
- [config.md](config.md) — схема `config.toml`, секции ядра и встроенных плагинов, правила разрешения путей.
- [content.md](content.md) — `ContentStore`, раскладка и валидация шаблонов, `ContentReplicator`.
- [host.md](host.md) — платформенный слой `Host` (`LinuxHost`, `WindowsHost`), `NodeUnit`, сигналы.

### Рой, протокол и службы
- [protocol.md](protocol.md) — протокол роя v0: транспорт, конверт NDJSON, действия службы `node`, коды ошибок.
- [swarm.md](swarm.md) — `PeerLink`, маршрутизация и ретрансляция, `EventRelay`, `PresenceWatcher`, UDP discovery.
- [services.md](services.md) — назначения, `ServiceTable`, `Supervisor`, слоты, аренда синглтонов, пакеты настроек и их репликация.
- [lifecycle.md](lifecycle.md) — запуск и бюджет останова, питание, блокеры, отложенный рестарт с парковкой, обновления и репликация колёс.
- [plugins.md](plugins.md) — контракт `Plugin`, `ServiceSpec`, `ServiceContext`, изоляция процессов, общие утилиты ядра.

### Встроенные плагины и подсистемы
- [monitor.md](monitor.md) — встроенный плагин `monitor`: датчики температур, SMART, host-метрики, политики, экспорт `/metrics`.
- [metrics.md](metrics.md) — встроенный плагин `metrics`: служба `metrics-hub`, VictoriaMetrics, Grafana, `ScrapeJobSpec`, `DashboardSpec`.
- [tasks.md](tasks.md) — встроенный плагин `tasks`: очередь отложенных задач, виды `TaskKind`, прогрев и срабатывание.
- [backup.md](backup.md) — запечатанные бэкапы identity и снапшотов БД на напарнике, маркер публикации, восстановление.
- [wake.md](wake.md) — Wake-on-LAN (`send_wol`), поиск LAN-будильщика и доведение служб до готовности.
- [neighbor.md](neighbor.md) — `NeighborGate`: заморозка соседнего процесса на время тяжёлых CPU-задач.

### Эксплуатация и CLI
- [fixups.md](fixups.md) — идемпотентные фиксапы хоста (`sa-home-node fix`), привилегированные примитивы, порядок сбора.
- [cli.md](cli.md) — подкоманды и коды возврата `sa-home-node`.
- [ctl.md](ctl.md) — консоль управления (`sa-home-node ctl` / `nodectl`) и мастер инициализации (`sa-home-node init`).
- [migrate.md](migrate.md) — проверка конфигов, онлайн-снапшоты SQLite, верификация и разворачивание стенда.

## Карта модулей `src/sa_home_node/`

| Путь | Назначение |
|---|---|
| `node.py`, `cli.py`, `__main__.py` | Сборка и запуск ноды (`run_node`), вход процессной службы (`run_service`), корневой CLI. |
| `config.py`, `content.py`, `plugins.py` | Парсинг `config.toml`, хранилище контента `ContentStore`, загрузчик плагинов и `ServiceContext`. |
| `proto/` | Транспорт Unix/TCP, NDJSON-кадрирование, `ProtoServer`, `ProtoClient`, `ServiceLink`, `ActionTable`, порционная передача. |
| `swarm/` | `Swarm`, `SwarmApi`, `NodeRouter`, `PeerLink`, `EventRelay`, `PresenceWatcher`, `SwarmDiscovery`, `NodeService`, `NodeState`, `peerpath.py`. |
| `services/` | `Supervisor`, `ServiceTable`, `ProcessService`, `InProcessService`, `LeaseManager`, `InstanceStore`, `ConfigReplicator`, `ContentReplicator`, `ReadyMixin`. |
| `lifecycle/` | `ShutdownBudget` и `arm_hard_exit`, питание и блокеры (`power.py`), хуки (`hooks.py`), обновления (`update.py`), сборка и репликация колёс (`build.py`, `dist.py`). |
| `monitor/` | Встроенный плагин `monitor`: планировщик, воркер, сенсоры, SMART, host-метрики, политики, БД и рендер `/metrics`. |
| `metrics/` | Встроенный плагин `metrics`: `metrics-hub`, цели `file_sd`, генераторы конфига VictoriaMetrics и дашбордов Grafana. |
| `tasks/` | Встроенный плагин `tasks`: очередь SQLite, `TaskRunner`, встроенный `TIMER` и поддержка `Plugin.task_kinds`. |
| `backup/` | Запечатанные бэкапы X25519+ChaCha20-Poly1305, версионированное хранилище, маркер публикации, синхронизация снапшотов, восстановление по SSH, CLI. |
| `wake/`, `wol.py` | Построение/отправка magic packet, определение проводного интерфейса, `send_wol`, кэш реквизитов и `ensure_service_ready`. |
| `fixups/` | Каркас фиксапов хоста, предикаты `needs`, привилегированные примитивы `privileged.py`, фиксапы ядра, монитора, WoL и хаба метрик. |
| `host/` | Платформенный слой `Host` (`LinuxHost`, `WindowsHost`), `NodeUnit`, `install_stop_handlers`. |
| `ctl/`, `wizard/` | Консоль `ctl` / `nodectl`, рендер статусов и событий, мастер `init`. |
| `migrate.py`, `migrate_data.py`, `migrate_stand.py` | Проверка совместимости конфига, генерация юнита, онлайн-снапшоты SQLite, верификация и разворачивание стенда. |
| `neighbor.py` | `NeighborGate` и слежка за событиями CPU-задач по протоколу роя. |
| `db.py`, `files.py`, `process.py`, `promexport.py`, `requirements.py` | Общие инженерные примитивы: SQLite WAL `Database`, атомарная запись с `fsync`, запуск подпроцессов и `sudo -n`, HTTP-экспортёр `/metrics`, диагностика системных зависимостей. |
| `openwebui/` | Опциональный модуль сжатия истории диалогов (`OpenWebUIConfig`, `compact_history`, `HistoryCompactionHook`). |
| `netif.py`, `textfmt.py`, `time.py`, `toml_emit.py` | Определение туннельных интерфейсов, склонение числительных, `utc_now()`, сериализация TOML. |
| `example/` | Эталонный плагин `example` (entry point `example = "sa_home_node.example:PLUGIN"`). |

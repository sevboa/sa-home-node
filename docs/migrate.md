# Миграция и стенд (`sa_home_node.migrate`, `migrate_data`, `migrate_stand`)

Набор инструментов для проверки конфигурации, генерации пользовательского systemd-юнита, создания и верификации онлайн-снапшотов данных SQLite и разворачивания изолированного тестового стенда.

## Проверка конфига (`migrate.py:check`)

`check(raw: dict, plugins: Sequence[Plugin]) -> CheckReport` сверяет сырой словарь TOML-конфига с моделями ядра и переданных плагинов. `CheckReport` — неизменяемая структура:

- `assignments` — список `(служба, плагин | None)`: каждое имя из `[node].assignments` (суффикс `@…` отбрасывается при поиске) сопоставляется со `ServiceSpec.name` плагинов; `None`, если плагин не найден;
- `sections` — список `(секция, плагин | None)` для всех секций конфига, кроме `CORE_SECTIONS = ("node", "swarm", "backup")` (`NodeSection`, `SwarmSection`, `BackupConfig`);
- `unknown_keys` — имена неизвестных ключей без значений (секреты в вывод не попадают): секции сверяются со своими pydantic-моделями рекурсивно (`секция.ключ`, `секция.ключ[i].подключ`), а у неизвестной секции все ключи попадают в список потерь;
- `add_to_node` — отсутствующие в `[node]` ключи из `NODE_ADD_KEYS = ("plugins", "content_dir")`.

Свойство `clean` истинно, только когда `unknown_keys` пуст и все секции и назначения нашли владельца среди плагинов.

CLI: `sa-home-node migrate check --config ПУТЬ` (`cli.run_migrate_check`) загружает встроенные плагины ядра и установленные entry points из `available()`; коды выхода: `0` — `report.clean`, `1` — есть потери, `2` — файл конфига не найден.

## Генерация юнита (`migrate.py:unit`)

`unit(config_path: Path, write: bool, executable: str) -> str` формирует systemd-юнит пользователя (`~/.config/systemd/user/sa-home-node.service`) со следующими параметрами:

- `[Unit]`: `Description=sa-home-node (нода: супервизор monitor)`, `After=network.target`;
- `[Service]`: `Type=simple`, `WorkingDirectory` (из уже установленного юнита, если там есть такая строка, иначе каталог `config_path`), `ExecStart=<executable> run --config <config_path>`, `Restart=on-failure`, `RestartSec=5`, `TimeoutStartSec=300`, `KillSignal=SIGTERM`, `TimeoutStopSec=150`, `Environment=PATH=~/.local/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin`;
- `[Install]`: `WantedBy=default.target`.

При `write=True` файл записывается в `~/.config/systemd/user/sa-home-node.service` (каталог создаётся автоматически); если юнит уже существует, его копия сохраняется рядом под именем `.bak-<дата>-sa-home-node.service`. Конфиг не изменяется. При `write=False` диск не модифицируется.

CLI: `sa-home-node migrate unit --config ПУТЬ [--write]` (`cli.run_migrate_unit`), код выхода `0`.

## Онлайн-снапшот данных (`migrate_data.py:collect_snapshot`)

`collect_snapshot(config_path: Path, out_dir: Path, work_dir: Path | None = None) -> dict` снимает консистентную онлайн-копию данных работающей ноды в каталог `out_dir`:

- Базовый каталог для относительных `data_dir` и `state_path` — `work_dir`, если передан, иначе `config_path.parent`. При отсутствии `[node].data_dir` используется `data`, при отсутствии `[node].state_path` — `./data/node-state.json`.
- Каждый файл `*.sqlite` в каталоге данных копируется средствами SQLite (`sqlite3.Connection.backup`), чтобы живой WAL-журнал корректно попал в копию. Для каждой копии выполняются `PRAGMA integrity_check`, выгрузка схемы из `sqlite_master` (`name`, `sql`), подсчёт строк по таблицам и расчёт `sha256`.
- В `out_dir` копируются `config.toml` (как есть), каталог `instances/` (если существует), все `*.json` из `data_dir` и вложенных подкаталогов (кроме каталогов `media` и `away-media`) по тем же относительным путям, а также файл состояния ноды.
- Файлы с маркером `.bak-` в имени и каталоги `media`/`away-media` не копируются, а перечисляются в `manifest.json` в списке `excluded` с размерами (`{path, size}`).
- Записывается `manifest.json` со структурой `{"databases": {имя: {integrity_check, tables, schema, sha256}}, "excluded": [{path, size}]}`. Секреты конфига в манифест и консольный вывод не попадают.

При отсутствии файла конфига или каталога данных поднимается `SnapshotError`.

CLI: `sa-home-node migrate snapshot --config ПУТЬ --out КАТАЛОГ [--work-dir DIR]` (`cli.run_migrate_snapshot`) печатает сводку по БД и исключённым файлам; коды выхода: `0` — успех, `1` — `SnapshotError` (включая отсутствие конфига или каталога данных).

## Сверка снапшота (`migrate_data.py:verify_manifest`)

`verify_manifest(manifest_path: Path, config_path: Path, work_dir: Path | None = None) -> list[str]` сверяет живые базы данных в `data_dir` (относительно `work_dir` или `config_path.parent`) с манифестом:

- проверяется появление и исчезновение файлов `*.sqlite`;
- для каждой БД из манифеста проверяется `PRAGMA integrity_check` (включая malformed-файлы), состав таблиц и колонок по `CREATE TABLE` из `sqlite_master`, а также число строк в таблицах;
- уменьшение числа строк в таблице считается расхождением; рост числа строк расхождением не считается;
- при отсутствии манифеста, конфига или каталога данных поднимается `SnapshotError`.

CLI: `sa-home-node migrate verify --manifest ПУТЬ --config ПУТЬ [--work-dir DIR]` (`cli.run_migrate_verify`); коды выхода: `0` — расхождений нет, `1` — есть расхождения, `2` — `SnapshotError`.

## Изолированный стенд (`migrate_stand.py`)

Инструмент разворачивает снапшот в отдельный локальный рабочий каталог с безопасным конфигом стенда без сетевых адресов роя, чужих портов и секретов плагинов.

### `stand_config(snapshot: Path, workdir: Path, plugins: Sequence[Plugin] = ()) -> str`

Читает `snapshot/config.toml` и сериализует новый конфиг через `toml_emit.toml_tables`:

- `[node]`: `id` заменяется на `stand-<старый id>`, `listen` обнуляется (`[]`), `data_dir` указывает на `workdir`, `socket` и `state_path` переносятся в `workdir` с сохранением имени файла; остальные поля `[node]` сохраняются;
- `[swarm]`: генерируется новый случайный токен (`secrets.token_urlsafe(32)`), ключи `join`, `discovery` и `nodes` удаляются;
- секреты плагинов: для каждой секции плагина (его `config_model` и `Plugin.sections`) обнуляются (`""`) только поля, явно объявленные в `Plugin.stand_secrets`; остальные поля не изменяются;
- локальные порты: для секций, чьи модели известны по переданным плагинам, всем объявленным полям `*_port` назначаются свободные эфемерные порты на `127.0.0.1` (отличные от старого значения), а парные существующие поля `*_public_url` переписываются в `http://127.0.0.1:<новый порт>`.

### `deploy_stand(config_path: Path, workdir: Path, plugins: Sequence[Plugin], executable: str, *, force: bool) -> None`

- Если `workdir` уже существует, не пуст и не передан `force=True`, поднимает `StandError` без модификации диска. С `force=True` каталог дополняется, посторонние файлы не удаляются.
- Копирует содержимое каталога снапшота в `workdir` (кроме исходных `config.toml` и `manifest.json`), записывает сгенерированный `config.toml` и печатает команды ручного запуска ноды и `ctl status` (без секретов).

CLI: `sa-home-node migrate stand --config ПУТЬ --dir ПУТЬ [--force]` (`cli.run_migrate_stand`) использует встроенные и установленные плагины; коды выхода: `0` — успех, `1` — `StandError`, `2` — конфиг снапшота не найден.

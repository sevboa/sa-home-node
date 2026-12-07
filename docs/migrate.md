# Модуль migrate (`sa_home_node.migrate`)

Помощь при переезде ноды с прототипа (`sa-home-bot`) на ядро.

## `check(raw: dict, plugins: Sequence[Plugin]) -> CheckReport`

`CheckReport` — frozen dataclass:

- `assignments` — список `(служба, плагин | None)`: каждое имя из `[node].assignments`
  (суффикс `@…` отбрасывается при поиске) сопоставляется со `ServiceSpec.name` плагинов;
  `None` — плагин не найден.
- `sections` — список `(секция, плагин | None)` для всех секций конфига, кроме секций ядра
  (`[node]`, `[swarm]`, `[backup]`); `None` — секция не известна ядру.
- `unknown_keys` — имена ключей (без значений, секреты не выводятся), которые ядро не знает:
  `[node]` сверяется с `NodeSection`, `[swarm]` — с `SwarmSection`, `[backup]` — с `BackupConfig`, секция плагина — с её
  `config_model`; у неизвестной секции все ключи считаются потерянными. Вложенные
  pydantic-модели обходятся рекурсивно (`секция.ключ`, `секция.ключ[i].подключ`).
- `add_to_node` — ключи `[node]`, которые надо добавить (`plugins`, `content_dir`).

Известные секции — секции ядра (`CORE_SECTIONS`) и секции переданных плагинов (`Plugin.sections` и
`config_model`, имя секции = имя плагина); список секций в коде не держится. Свойство
`clean` — потерь нет (нет неизвестных ключей, каждая секция и назначение нашли плагин).

## `unit(config_path: Path, write: bool, executable: str) -> str`

Печатает systemd-юнит пользователя (`~/.config/systemd/user/sa-home-node.service`,
имя как у прототипа). Юнит равняется на юнит прототипа:
без изменений остаются Description/After, Type, Restart/RestartSec, тайм-ауты
(TimeoutStartSec=300, TimeoutStopSec=150), KillSignal, ExecStartPre-гейт DNS
и WantedBy. Под ядро меняются:

- `ExecStart` — `<executable> run --config <config>`; `executable` передаёт CLI
  (`str(Path(sys.argv[0]).resolve())`, как в `init`).
- `WorkingDirectory` — из установленного юнита, если там есть такая строка,
  иначе каталог конфига.
- `Environment=PATH` — `~/.local/bin` первым, дальше как в прототипе.

При `write=True` юнит записывается в `~/.config/systemd/user/sa-home-node.service`
(каталог создаётся), существующий файл сохраняется рядом как `.bak-<дата>-<имя>`
(дата — текущая, в самом юните даты нет). Конфиг не трогается; при `write=False`
диск не меняется. Секретов в юните нет.

## CLI

`sa-home-node migrate check --config ПУТЬ` (`cli.run_migrate_check`) читает TOML, зовёт
`check` со встроенными плагинами ядра и установленными из `available()` и печатает поля отчёта; код 0 только при
`report.clean`, иначе 1; файл не найден — 2.

`sa-home-node migrate unit --config ПУТЬ [--write]` (`cli.run_migrate_unit`) печатает
юнит из `unit`; с `--write` — записывает его в `~/.config/systemd/user/sa-home-node.service`
с `.bak`-копией старого файла. Код 0.

## Снапшот данных (`sa_home_node.migrate_data`, 2026-12-02)

`collect_snapshot(config_path, out_dir) -> dict` — онлайн-копия данных ноды в каталог
`out_dir` для переезда:

- каждый `*.sqlite` из каталога данных (`[node].data_dir`, относительно каталога конфига)
  копируется средствами SQLite через backup API (живой WAL попадает в копию, `cp` не годится);
- копия проверяется `PRAGMA integrity_check`, по каждой таблице считается число строк,
  считается sha256 файла копии, из `sqlite_master` сохраняется схема (`name`, `sql` таблиц);
- в `out` копируются `config.toml`, каталог `instances/`, `*.json` из каталога данных
  и файл состояния ноды (`[node].state_path`);
- `*.bak-*` и каталоги `media` не копируются, но перечисляются в манифесте с размерами
  (у каталога — сумма размеров файлов внутри);
- пишется `manifest.json`: `{"databases": {имя: {integrity_check, tables, schema, sha256}},
  "excluded": [{path, size}]}`; секреты конфига в манифест и вывод не попадают.

2026-12-03. Снапшот снимает данные и с ноды прототипа: если в `[node]` нет `data_dir`, каталог данных —
`data` рядом с конфигом; `*.json` копируются и из вложенных каталогов, по тем же относительным путям;
каталог `away-media/` (как и `media/`) не копируется, а перечисляется в `excluded` с суммарным размером;
конфиг копируется в снапшот как есть, секреты остаются только в копии `config.toml`.

## Сверка снапшота (`sa_home_node.migrate_data`, 2026-12-03)

`verify_manifest(manifest_path, config_path) -> list[str]` — сверяет живые данные ноды с
манифестом снапшота:

- каталог данных — `[node].data_dir` относительно каталога конфига (или `data`), как в snapshot;
- по каждому `*.sqlite` из каталога данных: `PRAGMA integrity_check` (в том числе на
  malformed-файле), схема из `sqlite_master` и число строк по таблицам сравниваются с манифестом;
- расхождения (по одному в строке, с именем таблицы или файла БД): файл БД появился после
  снапшота или пропал; таблица пропала или появилась; убранные и добавленные колонки
  (сравнение текста `CREATE TABLE` из `sqlite_master`); строк убилось. Строки только
  прибавились — расхождений нет;
- нет расхождений — пустой список (код 0); есть расхождения — список (код 1);
  нет манифеста, конфига или каталога данных — `SnapshotError`.

`migrate verify --manifest ПУТЬ --config ПУТЬ` (`cli.run_migrate_verify`) печатает
расхождения по одному в строке («расхождений нет», если их нет); код выхода 0 или 1,
ошибка манифеста/конфига/каталога данных — 2. Секреты конфига в вывод не попадают.

`SnapshotError` — нет конфига или каталога данных. `migrate snapshot --config ПУТЬ
--out КАТАЛОГ` (`cli.run_migrate_snapshot`) печатает по каждой БД имя, integrity_check,
число таблиц и строк, sha256, перечисляет не скопированное; код 0, ошибка — 1,
нет конфига — 2.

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

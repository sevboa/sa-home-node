# Команда `sa-home-node` (`sa_home_node.cli`)

Точка входа `sa_home_node.cli:main` (`[project.scripts]` в `pyproject.toml`). Функция `main(argv=None) -> int` возвращает код выхода процесса.

## Подкоманды

- `run [--config PATH]` — запуск ноды (`run_node` из `sa_home_node.node` через `asyncio.run`); перед запуском включается `logging.basicConfig(level=INFO)`. Если `run_node` вернул `True` (самоперезапуск), вызывается `host.current().self_restart(sys.argv)`. `ConfigError`, `ContentError`, `PluginError` печатаются в stderr строкой `ошибка: <текст>`, код `2`; остальные исключения не перехватываются.
- `service NAME [--instance I] [--config PATH] [--plugin PLUGIN]` — вход процессной или внешней службы (`run_service`); супервизор запускает его автоматически с `--plugin=<имя плагина-владельца>` для изоляции загрузки плагинов, вручную используется для отладки или запуска внешних юнитов. Коды выхода: `0` — штатно, `11` — служба вытеснена (`ServiceFenced`), `2` — ошибка конфига, контента или плагина. Подробнее — [services.md](services.md).
- `fix [--config PATH] [--list] [--dry-run] [--only ID[,ID]]` — фиксапы хоста ([fixups.md](fixups.md)): загружает конфиг и плагины (рой и службы не поднимаются), собирает фиксапы под действующие назначения и тип ноды, печатает заголовок «Нужно проверить N фикс(ов) под назначения [...]:» и запускает их. Флаги:
  - `--list` — по строке `<id><TAB><title>` на каждый фиксап списка, без проверок, код `0`;
  - `--dry-run` — только проверки: отрицательные печатаются как «нужно применить», `apply` не вызывается;
  - `--only` — только перечисленные id через запятую; неизвестный id — ошибка со списком доступных.

  Коды выхода: `0` — всё применено или уже применено; `1` — есть сбои (строка «Не применилось: a, b — см. вывод выше.»); `2` — ошибка конфига или плагинов (`ошибка: <текст>` в stderr; ничего не применяется); `3` — только с `--dry-run`, если остались неприменённые. `sudo` запрашивается интерактивно, поэтому `fix` запускают из терминала.
- `plugins` — печатает имена из `plugins.available()` по одному в строке (или `плагины не установлены`), код `0`.
  - `plugins build КЛОН ТЕГ [--out КАТАЛОГ]` — собирает wheel-пакет плагина из git-клона на теге (`sa_home_node.lifecycle.build`): `git checkout --detach ТЕГ`, чтение имени и версии из `pyproject.toml`, `python -m build --wheel --no-isolate --output .`, перенос `.whl` в выходной каталог и запись `{package, version, sha256, файл}` в `wheels.json` (повтор той же версии пропускается). Каталог по умолчанию — `~/.config/sa-home-bot/wheels`. Коды выхода: `0` — построено или уже есть, `2` — сбой `git checkout` или сборки. Модуль также доступен под псевдонимом `sa_home_node.wheels`.
- `ctl` — консоль управления работающей нодой ([ctl.md](ctl.md)).
- `init` — мастер первичной инициализации ([ctl.md](ctl.md)).
- `nodectl` — отдельный консольный скрипт (`sa_home_node.ctl.nodectl:main`), синоним `sa-home-node ctl` ([ctl.md](ctl.md)).
- `backup [--config PATH] keygen|list|restore|stage|apply|release` — бэкап и восстановление службы ноды из копии напарника ([backup.md](backup.md)). Конфиг требуется для всех подкоманд, кроме `keygen`.
  - `keygen [--out ПУТЬ]` — генерация пары ключей получателя: приватный пишется с правами `0600` (по умолчанию `~/.config/sa-home-bot/backup.key`, существующий не затирается), публичный печатается для `[backup].recipient_public_key`.
  - `list НОДА [--holder]` — список копий (identity и снапшоты) у хранителя с метками и признаком пустого снапшота. `--holder` задаёт ноду-хранитель явно (по умолчанию ищется первый живой пир с копией).
  - `restore НОДА (--dry-run КАТАЛОГ | --apply) [--snapshot last_nonempty|latest|МЕТКА] [--identity МЕТКА] [--no-snapshot] [--holder] [--ssh-host] [--remote-nodectl] [--wipe-db] [--yes]` — сбор бандла восстановления у хранителя и расшифровка приватным ключом; `--dry-run` раскладывает бандл в каталог (`0700`/`0600`) без изменений на нодах, `--apply` доставляет по SSH и запускает `<remote> backup apply --yes` на целевой ноде (интерактивный `sudo`, tty; `--remote-nodectl` задаёт бинарник на цели, например `sa-home-node` для выполнения `sa-home-node backup apply`). Пустой `latest` при наличии `last_nonempty` отклоняется с подсказкой выбрать метку явно. `--wipe-db` очищает таблицы снапшота перед загрузкой.
  - `stage` — принять бандл со stdin (`0600`) в `restore-bundle.json` рядом с файлом состояния.
  - `apply [--bundle ПУТЬ] [--yes] [--wipe-db]` — применить бандл локально (печатает сводку, запрашивает подтверждение без `--yes`; интерактивный `sudo`).
  - `release` — разрешить этой ноде публиковать бэкап напарнику (создаёт маркер `backup-publish.ok`).

  Коды выхода: `0` — успех, `1` — ошибка выполнения или связи, `2` — ошибка конфига или плагинов.
- `migrate` — инструменты переезда и проверки миграции данных ([migrate.md](migrate.md)):
  - `check --config ПУТЬ` — отчёт о совместимости конфига (`sa_home_node.migrate:check`) по встроенным и установленным плагинам: назначения, секции, неизвестные ключи (без значений), недостающие поля `[node]`. Коды выхода: `0` — потерь нет, `1` — есть потери, `2` — файл конфига не найден.
  - `unit --config ПУТЬ [--write]` — печатает systemd-юнит пользователя (`~/.config/systemd/user/sa-home-node.service`) для `run --config ПУТЬ`; `WorkingDirectory` наследуется из установленного юнита или берётся из каталога конфига. С `--write` сохраняет предыдущий файл рядом как `.bak-<дата>-<имя>`. Код выхода: `0`.
  - `snapshot --config ПУТЬ --out КАТАЛОГ [--work-dir DIR]` — онлайн-копия данных ноды (`sa_home_node.migrate_data:collect_snapshot`): копии `*.sqlite` через SQLite backup API с `PRAGMA integrity_check`, схемой из `sqlite_master`, числом строк и `sha256`; копии `config.toml`, `instances/`, `*.json` и файла состояния; исключённые `*.bak-*` и каталоги `media`/`away-media` перечисляются с размерами; формируется `manifest.json`. `--work-dir` задаёт базовый каталог для относительных `data_dir` и `state_path` (по умолчанию — каталог конфига). Коды выхода: `0` — успех, `1` — ошибка (`SnapshotError`, включая отсутствие конфига или каталога данных).
  - `verify --manifest ПУТЬ --config ПУТЬ [--work-dir DIR]` — сверка живых БД ноды с манифестом снапшота (`sa_home_node.migrate_data:verify_manifest`): проверяются `integrity_check`, схема и число строк по таблицам; `--work-dir` задаёт базовый каталог данных. Коды выхода: `0` — расхождений нет, `1` — есть расхождения, `2` — `SnapshotError` (нет манифеста, конфига или каталога данных).
  - `stand --config ПУТЬ --dir ПУТЬ [--force]` — разворачивание снапшота в изолированный локальный каталог стенда (`sa_home_node.migrate_stand:deploy_stand`): генерирует `config.toml` с новым токеном роя, пустым `listen`, обнулёнными `Plugin.stand_secrets` и свободными локальными портами. Коды выхода: `0` — успех, `1` — ошибка `StandError` (например, целевой каталог не пуст без `--force`), `2` — конфиг снапшота не найден.
- Без подкоманды — вывод справки (`parser.print_help()`) и код `2`.

## Примеры

```bash
sa-home-node run --config config.toml
sa-home-node plugins
sa-home-node fix --dry-run
sa-home-node fix --only node-linger
sa-home-node backup --config config.toml list peer-1
sa-home-node migrate stand --config ./snap/config.toml --dir ./stand
```

from __future__ import annotations

import string
import tomllib
from collections.abc import Iterable, Mapping
from pathlib import Path

from sa_home_node.textfmt import plural_form


class ContentError(ValueError):
    pass


_MISSING = object()


class ContentStore:
    def __init__(self, root: Path):
        self._root = root
        self._cache: dict[str, Mapping[str, object]] = {}
        self._files: dict[str, str] = {}

    def reload(self) -> None:
        self._cache.clear()
        self._files.clear()

    def get(self, key: str, default: object = None) -> object:
        value = self._lookup(key)
        return default if value is _MISSING else value

    def __contains__(self, key: str) -> bool:
        return self._lookup(key) is not _MISSING

    def require(self, keys: Iterable[str], templates: Mapping[str, Iterable[str]] | None = None) -> None:
        templates = templates or {}
        wanted = list(dict.fromkeys([*keys, *templates]))
        missing = [k for k in wanted if not self._exists(k)]
        problems = [] if not missing else ["Нет ключей контента: " + ", ".join(missing)]
        for key, allowed in templates.items():
            if key in missing:
                continue
            try:
                extra = sorted(set(self.placeholders(key)) - set(allowed))
            except ContentError as e:
                problems.append(str(e))
                continue
            if extra:
                problems.append(f"{key}: лишние поля шаблона: {', '.join(extra)}")
        if problems:
            raise ContentError("; ".join(problems))

    def text(self, key: str, **fields: object) -> str:
        template = self._template(key)
        try:
            return template.format(**fields)
        except (KeyError, IndexError) as e:
            raise ContentError(f"{key}: нет поля шаблона {e}") from e

    def table(self, key: str) -> Mapping[str, object]:
        value = self._value(key)
        if not isinstance(value, Mapping):
            raise ContentError(f"{key}: не таблица")
        return value

    def seq(self, key: str) -> tuple[str, ...]:
        value = self._value(key)
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise ContentError(f"{key}: не список строк")
        return tuple(value)

    def forms(self, key: str) -> tuple[str, str, str]:
        value = self.seq(key)
        if len(value) != 3:
            raise ContentError(f"{key}: нужны три формы числительного")
        return value[0], value[1], value[2]

    def plural(self, key: str, n: int) -> str:
        return plural_form(n, *self.forms(key))

    def placeholders(self, key: str) -> list[str]:
        names = {field for _, field, _, _ in string.Formatter().parse(self._template(key)) if field}
        return sorted({name.split(".")[0].split("[")[0] for name in names})

    def leaves(self, prefix: str) -> list[str]:
        if "." in prefix:
            node = self._value(prefix)
        else:
            node = self._plugin(prefix)
        found: list[str] = []
        _collect(node, prefix, found)
        return sorted(found)

    def file(self, key: str) -> Path:
        root = self._root.resolve()
        path = (root / key).resolve()
        if "/" not in key or not path.is_relative_to(root):
            raise ContentError(f"Ключ файла контента должен быть вида '<плагин>/<путь>': {key!r}")
        if not path.is_file():
            raise ContentError(f"Нет файла контента: {key}")
        return path

    def file_text(self, key: str) -> str:
        if key not in self._files:
            self._files[key] = self.file(key).read_text(encoding="utf-8")
        return self._files[key]

    def _exists(self, key: str) -> bool:
        if "/" in key:
            try:
                self.file(key)
            except ContentError:
                return False
            return True
        return key in self

    def _template(self, key: str) -> str:
        if "/" in key:
            return self.file_text(key)
        value = self._value(key)
        if not isinstance(value, str):
            raise ContentError(f"{key}: не строка")
        return value

    def _value(self, key: str) -> object:
        value = self._lookup(key)
        if value is _MISSING:
            raise ContentError(f"Нет ключа контента: {key}")
        return value

    def _lookup(self, key: str) -> object:
        plugin, sep, rest = key.partition(".")
        parts = rest.split(".")
        if not sep or not plugin or not all(parts):
            raise ContentError(f"Ключ контента должен быть вида '<плагин>.<имя>': {key!r}")
        node: object = self._plugin(plugin)
        for part in parts:
            if not isinstance(node, Mapping) or part not in node:
                return _MISSING
            node = node[part]
        return node

    def _plugin(self, plugin: str) -> Mapping[str, object]:
        if plugin not in self._cache:
            self._cache[plugin] = self._load(plugin)
        return self._cache[plugin]

    def _load(self, plugin: str) -> Mapping[str, object]:
        main = self._root / f"{plugin}.toml"
        folder = self._root / plugin
        if not main.is_file() and not folder.is_dir():
            raise ContentError(f"Файл контента не найден: {main}")
        data = _read(main) if main.is_file() else {}
        for path in sorted(folder.rglob("*.toml")) if folder.is_dir() else ():
            rel = path.relative_to(folder)
            _graft(data, rel.with_suffix("").parts, _read(path), f"{main.name} и {plugin}/{rel.as_posix()}")
        return data


def _read(path: Path) -> dict[str, object]:
    try:
        with path.open("rb") as f:
            return tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        raise ContentError(f"Файл контента битый: {path}: {e}") from e


def _graft(data: dict[str, object], parts: tuple[str, ...], table: dict[str, object], sources: str) -> None:
    node = data
    for part in parts[:-1]:
        child = node.setdefault(part, {})
        if not isinstance(child, dict):
            raise ContentError(f"Конфликт контента: {sources} задают один путь")
        node = child
    if parts[-1] in node:
        raise ContentError(f"Конфликт контента: {sources} задают один путь")
    node[parts[-1]] = table


def _collect(node: object, path: str, found: list[str]) -> None:
    if isinstance(node, Mapping):
        for name, child in node.items():
            _collect(child, f"{path}.{name}", found)
    else:
        found.append(path)

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from importlib import import_module
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

import yaml

from harbor.plugins.kernel import Context, Plugin, PluginContext, PluginError

ROW_ID: Final = re.compile(r"^[a-z][a-z0-9-]{0,62}$")
BASE_KEYS: Final = frozenset({"profile", "description", "plugins"})
PATCH_KEYS: Final = frozenset({"profile", "description", "replace", "insert"})
ROW_KEYS: Final = frozenset({"id", "plugin", "config", "disabled"})
REPLACE_KEYS: Final = frozenset({"id", "config", "disabled"})
INSERT_KEYS: Final = frozenset({"id", "plugin", "config", "disabled", "after"})
ORDER_KEYS: Final = frozenset({"after", "before", "position", "order"})


@dataclass(frozen=True, slots=True)
class Row:
    id: str
    plugin: str
    config: Mapping[str, Any]
    disabled: bool
    origin: str


@dataclass(frozen=True, slots=True)
class Profile:
    name: str
    description: str
    rows: tuple[Row, ...]
    sources: tuple[str, ...]

    def row(self, row_id: str) -> Row:
        return next(row for row in self.rows if row.id == row_id)


@dataclass(frozen=True, slots=True)
class Mounted:
    row: Row
    plugin: Plugin
    services: tuple[str, ...]
    events: tuple[str, ...]


class Catalog:
    def __init__(self, entries: Mapping[str, Plugin | str]) -> None:
        self._entries = dict(entries)

    def resolve(self, name: str, source: str) -> Plugin:
        entry = self._entries.get(name)
        target = entry if isinstance(entry, str) else name if entry is None else None
        if isinstance(entry, Plugin):
            return entry
        if target is None or ":" not in target:
            raise PluginError(f"{source}: unknown plugin '{name}'")
        module, _, attribute = target.partition(":")
        try:
            plugin = getattr(import_module(module), attribute)
        except (ImportError, AttributeError) as exc:
            raise PluginError(f"{source}: cannot import '{target}' ({exc})") from None
        if not isinstance(plugin, Plugin):
            raise PluginError(f"{source}: '{target}' is not a Plugin")
        if entry is not None:
            self._entries[name] = plugin
        return plugin

    def mandatory(self) -> tuple[str, ...]:
        return tuple(name for name in self._entries if self.resolve(name, "catalog").mandatory)


def _layer(path: Path, allowed: frozenset[str]) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise PluginError(f"{path}: cannot read profile layer ({exc.strerror})") from None
    except yaml.YAMLError as exc:
        raise PluginError(f"{path}: invalid YAML ({exc})") from None
    if not isinstance(data, dict):
        raise PluginError(f"{path}: a profile layer must be a mapping")
    for key in data:
        if key not in allowed:
            raise PluginError(f"{path}: unknown key '{key}'")
    return data


def _rows(path: Path, value: Any, field: str) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise PluginError(f"{path}: '{field}' must be a list of rows")
    return value


def _row(path: Path, data: dict[str, Any], keys: frozenset[str], catalog: Catalog) -> Row:
    row_id = data.get("id")
    if not isinstance(row_id, str) or not ROW_ID.fullmatch(row_id):
        raise PluginError(f"{path}: row id must be lowercase letters, digits and hyphens")
    for key in data:
        if key in ORDER_KEYS and key not in keys:
            raise PluginError(f"{path}: row '{row_id}' cannot be reordered; patches only insert")
        if key not in keys:
            raise PluginError(f"{path}: row '{row_id}' has unknown key '{key}'")
    config = data.get("config", {})
    if not isinstance(config, dict):
        raise PluginError(f"{path}: row '{row_id}' config must be a mapping")
    disabled = data.get("disabled", False)
    if not isinstance(disabled, bool):
        raise PluginError(f"{path}: row '{row_id}' disabled must be true or false")
    plugin = data.get("plugin", "")
    if "plugin" in keys and (not isinstance(plugin, str) or not plugin):
        raise PluginError(f"{path}: row '{row_id}' needs a plugin name")
    if plugin:
        catalog.resolve(plugin, f"{path}: row '{row_id}'")
    return Row(row_id, plugin, MappingProxyType(config), disabled, str(path))


def compose(base: Path, patches: Sequence[Path], catalog: Catalog) -> Profile:
    data = _layer(base, BASE_KEYS)
    name, description = str(data.get("profile", base.stem)), str(data.get("description", ""))
    rows: list[Row] = []
    for item in _rows(base, data.get("plugins"), "plugins"):
        row = _row(base, item, ROW_KEYS, catalog)
        if any(existing.id == row.id for existing in rows):
            raise PluginError(f"{base}: duplicate row id '{row.id}'")
        rows.append(row)
    for row in rows:
        if catalog.resolve(row.plugin, str(base)).mandatory and (row.disabled or row.config):
            raise PluginError(f"{base}: mandatory row '{row.id}' must be enabled and unconfigured")
    present = {row.plugin for row in rows}
    for mandatory in catalog.mandatory():
        if mandatory not in present:
            raise PluginError(f"{base}: mandatory plugin '{mandatory}' is missing")
    for patch in patches:
        layer = _layer(patch, PATCH_KEYS)
        name = str(layer.get("profile", name))
        description = str(layer.get("description", description))
        for item in _rows(patch, layer.get("replace"), "replace"):
            change = _row(patch, item, REPLACE_KEYS, catalog)
            index = next((i for i, row in enumerate(rows) if row.id == change.id), None)
            if index is None:
                raise PluginError(f"{patch}: no row '{change.id}' to replace")
            current = rows[index]
            if catalog.resolve(current.plugin, str(patch)).mandatory:
                if item.get("disabled") is True:
                    raise PluginError(f"{patch}: mandatory plugin '{change.id}' cannot be disabled")
                if "config" in item:
                    raise PluginError(
                        f"{patch}: configuration of mandatory plugin '{change.id}' is locked"
                    )
            rows[index] = replace(
                current,
                config=change.config if "config" in item else current.config,
                disabled=change.disabled if "disabled" in item else current.disabled,
                origin=str(patch),
            )
        for item in _rows(patch, layer.get("insert"), "insert"):
            row = _row(patch, item, INSERT_KEYS, catalog)
            if any(existing.id == row.id for existing in rows):
                raise PluginError(f"{patch}: duplicate row id '{row.id}'")
            if catalog.resolve(row.plugin, str(patch)).mandatory:
                raise PluginError(
                    f"{patch}: row '{row.id}': mandatory plugins come only from the base profile"
                )
            after = item.get("after")
            if after is None:
                rows.append(row)
                continue
            index = next((i for i, existing in enumerate(rows) if existing.id == after), None)
            if index is None:
                raise PluginError(f"{patch}: row '{row.id}' is after unknown row '{after}'")
            rows.insert(index + 1, row)
    return Profile(name, description, tuple(rows), (str(base), *map(str, patches)))


def _same(before: Sequence[tuple[str, object]], after: Sequence[tuple[str, object]]) -> bool:
    return len(before) == len(after) and all(
        name == other and item is current
        for (name, item), (other, current) in zip(before, after, strict=True)
    )


def mount(ctx: Context, profile: Profile, catalog: Catalog) -> tuple[Mounted, ...]:
    pending = [
        (row, catalog.resolve(row.plugin, row.origin)) for row in profile.rows if not row.disabled
    ]
    provided: set[str] = set()
    mounted: list[Mounted] = []
    guarded: dict[str, tuple[Sequence[tuple[str, object]], Sequence[tuple[str, object]]]] = {}
    while pending:
        ready = next((entry for entry in pending if set(entry[1].requires) <= provided), None)
        if ready is None:
            row, plugin = pending[0]
            missing = next(name for name in plugin.requires if name not in provided)
            raise PluginError(
                f"{row.origin}: row '{row.id}' ({plugin.name}) requires service '{missing}' "
                "which no enabled plugin provides"
            )
        pending.remove(ready)
        row, plugin = ready
        try:
            with ctx.scope(row.id, mandatory=plugin.mandatory):
                plugin.apply(PluginContext(ctx), row.config)
        except PluginError as exc:
            raise PluginError(f"{row.origin}: row '{row.id}': {exc}") from None
        except Exception as exc:
            raise PluginError(
                f"{row.origin}: row '{row.id}' failed to apply ({type(exc).__name__}: {exc})"
            ) from None
        services = ctx.services_of(row.id)
        for declared in plugin.provides:
            if declared not in services:
                raise PluginError(
                    f"{row.origin}: row '{row.id}' declares service '{declared}' but did not "
                    "provide it"
                )
        provided.update(plugin.provides)
        mounted.append(Mounted(row, plugin, services, ctx.events_of(row.id)))
        if plugin.mandatory:
            guarded[row.id] = ctx.registrations(row.id)
    for owner, (services, listeners) in guarded.items():
        now_services, now_listeners = ctx.registrations(owner)
        if not (_same(services, now_services) and _same(listeners, now_listeners)):
            raise PluginError(
                f"mandatory plugin '{owner}' had its registrations changed while the "
                "profile mounted"
            )
    intruders = ctx.reserved_owners() - set(guarded)
    if intruders:
        raise PluginError(
            f"optional rows {sorted(intruders)} hold reserved policy registrations after mounting"
        )
    ctx.freeze()
    return tuple(mounted)

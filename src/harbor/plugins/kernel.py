from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from inspect import isawaitable
from typing import Any, Generic, Literal, TypeVar, cast

T = TypeVar("T")
Role = Literal["core", "model", "tool", "policy", "context", "loop", "observer"]
Config = Mapping[str, Any]
Listener = Callable[..., Any]


class PluginError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class ServiceKey(Generic[T]):
    name: str


@dataclass(frozen=True, slots=True)
class Plugin:
    name: str
    role: Role
    description: str
    apply: Callable[["PluginContext", Config], None]
    provides: tuple[str, ...] = ()
    requires: tuple[str, ...] = ()
    mandatory: bool = False
    version: str = "1"


async def _settle(value: Any) -> Any:
    return await value if isawaitable(value) else value


class Context:
    def __init__(self, reserved: frozenset[str] = frozenset()) -> None:
        self._reserved = reserved
        self._services: dict[str, tuple[str, object]] = {}
        self._listeners: dict[str, list[tuple[str, Listener]]] = {}
        self._disposers: dict[str, list[Callable[[], object]]] = {}
        self._owner: tuple[str, bool] | None = None
        self._frozen = False

    def freeze(self) -> None:
        self._frozen = True

    @contextmanager
    def scope(self, owner: str, *, mandatory: bool) -> Iterator["Context"]:
        previous, self._owner = self._owner, (owner, mandatory)
        self._disposers.setdefault(owner, [])
        try:
            yield self
        finally:
            self._owner = previous

    def _claim(self, name: str) -> str:
        if self._frozen:
            raise PluginError(
                f"Registration of '{name}' after mounting; plugins register only in apply"
            )
        if self._owner is None:
            raise PluginError(f"Registration of '{name}' outside a plugin scope")
        owner, mandatory = self._owner
        if name in self._reserved and not mandatory:
            raise PluginError(f"'{name}' is reserved for mandatory policy plugins; {owner} is not")
        return owner

    def current_owner(self) -> str:
        if self._owner is None:
            raise PluginError("No plugin scope is active")
        return self._owner[0]

    def effect(self, dispose: Callable[[], object]) -> None:
        if self._frozen:
            raise PluginError("Registration after mounting; plugins register only in apply")
        if self._owner is None:
            raise PluginError("Effect registered outside a plugin scope")
        self._disposers[self._owner[0]].append(dispose)

    def provide(self, key: ServiceKey[T], service: T) -> None:
        owner = self._claim(key.name)
        if key.name in self._services:
            raise PluginError(
                f"Service '{key.name}' already provided by {self._services[key.name][0]}"
            )
        self.effect(lambda: self._services.pop(key.name, None))
        self._services[key.name] = (owner, service)

    def on(self, event: str, listener: Listener, *, prepend: bool = False) -> None:
        owner = self._claim(event)
        entries = self._listeners.setdefault(event, [])
        entry = (owner, listener)
        self.effect(lambda: entries.remove(entry))
        if prepend:
            entries.insert(0, entry)
        else:
            entries.append(entry)

    def find(self, key: ServiceKey[T]) -> T | None:
        found = self._services.get(key.name)
        return None if found is None else cast(T, found[1])

    def get(self, key: ServiceKey[T]) -> T:
        found = self._services.get(key.name)
        if found is None:
            raise PluginError(f"No plugin provides service '{key.name}'")
        return cast(T, found[1])

    def provider(self, name: str) -> str | None:
        found = self._services.get(name)
        return None if found is None else found[0]

    def services_of(self, owner: str) -> tuple[str, ...]:
        return tuple(name for name, (who, _) in self._services.items() if who == owner)

    def events_of(self, owner: str) -> tuple[str, ...]:
        return tuple(
            event
            for event, entries in self._listeners.items()
            if any(o == owner for o, _ in entries)
        )

    def registrations(
        self, owner: str
    ) -> tuple[list[tuple[str, object]], list[tuple[str, Listener]]]:
        services = [
            (name, service) for name, (who, service) in self._services.items() if who == owner
        ]
        listeners = [
            (event, listener)
            for event, entries in self._listeners.items()
            for who, listener in entries
            if who == owner
        ]
        return services, listeners

    def reserved_owners(self) -> set[str]:
        owners = {who for name, (who, _) in self._services.items() if name in self._reserved}
        return owners | {
            who
            for event, entries in self._listeners.items()
            if event in self._reserved
            for who, _ in entries
        }

    def unload(self, owner: str) -> None:
        for dispose in reversed(self._disposers.pop(owner, [])):
            dispose()

    def _snapshot(self, event: str) -> list[Listener]:
        return [listener for _, listener in self._listeners.get(event, [])]

    def emit(self, event: str, *args: Any) -> None:
        for listener in self._snapshot(event):
            result = listener(*args)
            if isawaitable(result):
                close = getattr(result, "close", None)
                if close is not None:
                    close()
                raise PluginError(
                    f"Listener on '{event}' is async; emit runs listeners synchronously"
                )

    async def serial(self, event: str, *args: Any) -> list[Any]:
        return [await _settle(listener(*args)) for listener in self._snapshot(event)]

    async def bail(self, event: str, *args: Any) -> Any:
        for listener in self._snapshot(event):
            result = await _settle(listener(*args))
            if result is not None:
                return result
        return None

    async def waterfall(self, event: str, value: T, *args: Any) -> T:
        listeners = self._snapshot(event)

        async def call(index: int, current: T) -> T:
            if index == len(listeners):
                return current

            async def next_(updated: T) -> T:
                return await call(index + 1, updated)

            return cast(T, await _settle(listeners[index](current, *args, next_)))

        return await call(0, value)


class PluginContext:
    """The part of the kernel a plugin's apply may use. It cannot unload or impersonate
    other plugins, and it stops accepting registrations once mounting has finished."""

    def __init__(self, kernel: Context) -> None:
        self._kernel = kernel

    def provide(self, key: ServiceKey[T], service: T) -> None:
        self._kernel.provide(key, service)

    def on(self, event: str, listener: Listener, *, prepend: bool = False) -> None:
        self._kernel.on(event, listener, prepend=prepend)

    def effect(self, dispose: Callable[[], object]) -> None:
        self._kernel.effect(dispose)

    def current_owner(self) -> str:
        return self._kernel.current_owner()

    def find(self, key: ServiceKey[T]) -> T | None:
        return self._kernel.find(key)

    def get(self, key: ServiceKey[T]) -> T:
        return self._kernel.get(key)

    def emit(self, event: str, *args: Any) -> None:
        self._kernel.emit(event, *args)

    async def serial(self, event: str, *args: Any) -> list[Any]:
        return await self._kernel.serial(event, *args)

    async def bail(self, event: str, *args: Any) -> Any:
        return await self._kernel.bail(event, *args)

    async def waterfall(self, event: str, value: T, *args: Any) -> T:
        return await self._kernel.waterfall(event, value, *args)

from pathlib import Path

import pytest

from harbor.plugins import Catalog, Context, Plugin, PluginError, ServiceKey, compose, mount

pytestmark = pytest.mark.anyio

NUMBERS: ServiceKey[list[int]] = ServiceKey("numbers")


def plugin(name: str, *, mandatory: bool = False, provides=(), requires=()) -> Plugin:
    def apply(ctx: Context, config: object) -> None:
        for service in provides:
            ctx.provide(ServiceKey(service), name)

    return Plugin(
        name=name,
        role="observer",
        description=f"{name} test plugin",
        apply=apply,
        provides=tuple(provides),
        requires=tuple(requires),
        mandatory=mandatory,
    )


async def test_services_events_and_reverse_disposal() -> None:
    ctx = Context()
    order: list[str] = []
    with ctx.scope("first", mandatory=False):
        ctx.provide(NUMBERS, [1])
        ctx.on("tick", lambda value: order.append(f"first:{value}"))
        ctx.effect(lambda: order.append("dispose:first:a"))
        ctx.effect(lambda: order.append("dispose:first:b"))
    with ctx.scope("second", mandatory=False):
        ctx.on("tick", lambda value: order.append(f"second:{value}"))
    ctx.emit("tick", 1)
    assert ctx.get(NUMBERS) == [1]
    assert order == ["first:1", "second:1"]
    ctx.unload("first")
    assert order[-2:] == ["dispose:first:b", "dispose:first:a"]
    assert ctx.find(NUMBERS) is None
    ctx.emit("tick", 2)
    assert order[-1] == "second:2"
    with pytest.raises(PluginError, match="No plugin provides service 'numbers'"):
        ctx.get(NUMBERS)


async def test_dispatch_modes() -> None:
    ctx = Context()

    async def double(value: int, next_):
        return await next_(value * 2)

    async def plus_one(value: int, next_):
        return await next_(value + 1)

    async def refuse(value: int):
        return None if value < 0 else f"bail:{value}"

    with ctx.scope("p", mandatory=False):
        ctx.on("shape", double)
        ctx.on("shape", plus_one)
        ctx.on("first", refuse)
        ctx.on("steps", lambda value: value + 10)
    assert await ctx.waterfall("shape", 3) == 7
    assert await ctx.bail("first", 4) == "bail:4"
    assert await ctx.bail("first", -1) is None
    assert await ctx.serial("steps", 1) == [11]


async def test_reserved_names_require_a_mandatory_owner_and_registration_requires_a_scope() -> None:
    ctx = Context(reserved=frozenset({"answer_validator", "tool/before"}))
    with ctx.scope("extra", mandatory=False):
        with pytest.raises(PluginError, match="reserved for mandatory"):
            ctx.provide(ServiceKey("answer_validator"), object())
        with pytest.raises(PluginError, match="reserved for mandatory"):
            ctx.on("tool/before", lambda: None)
    with ctx.scope("policy", mandatory=True):
        ctx.provide(ServiceKey("answer_validator"), object())
    with pytest.raises(PluginError, match="outside a plugin scope"):
        ctx.on("anything", lambda: None)
    with ctx.scope("again", mandatory=True), pytest.raises(PluginError, match="already provided"):
        ctx.provide(ServiceKey("answer_validator"), object())


def write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def catalog() -> Catalog:
    return Catalog(
        {
            "test/core": plugin("test/core", mandatory=True, provides=["core"]),
            "test/user": plugin("test/user", requires=["core"], provides=["user"]),
            "test/late": plugin("test/late", requires=["user"]),
            "test/extra": plugin("test/extra"),
        }
    )


BASE = """
profile: base
plugins:
  - id: late
    plugin: test/late
  - id: core
    plugin: test/core
  - id: user
    plugin: test/user
    config: {limit: 3}
  - id: extra
    plugin: test/extra
    disabled: true
"""


async def test_profile_layers_and_dependency_ordering(tmp_path: Path) -> None:
    base = write(tmp_path / "base.yml", BASE)
    patch = write(
        tmp_path / "patch.yml",
        "replace:\n  - id: user\n    config: {limit: 5}\n  - id: extra\n    disabled: false\n",
    )
    overlay = write(
        tmp_path / "overlay.yml", "profile: qa\ninsert:\n  - id: added\n    plugin: test/extra\n"
    )
    profile = compose(base, (patch, overlay), catalog())
    assert profile.name == "qa"
    assert [row.id for row in profile.rows] == ["late", "core", "user", "extra", "added"]
    assert dict(profile.row("user").config) == {"limit": 5}
    ctx = Context()
    mounted = mount(ctx, profile, catalog())
    assert [entry.row.id for entry in mounted] == ["core", "user", "late", "extra", "added"]


@pytest.mark.parametrize(
    ("patch", "message"),
    [
        ("replace: [\n  - id: core\n", "invalid YAML"),
        ("insert:\n  - id: new\n    plugin: test/missing\n", "unknown plugin 'test/missing'"),
        (
            "replace:\n  - id: core\n    disabled: true\n",
            "mandatory plugin 'core' cannot be disabled",
        ),
        (
            "replace:\n  - id: core\n    config: {x: 1}\n",
            "configuration of mandatory plugin 'core' is locked",
        ),
        ("replace:\n  - id: core\n    after: user\n", "cannot be reordered"),
        ("replace:\n  - id: nowhere\n", "no row 'nowhere'"),
        ("insert:\n  - id: core\n    plugin: test/extra\n", "duplicate row id 'core'"),
        (
            "insert:\n  - id: c2\n    plugin: test/core\n",
            "mandatory plugins come only from the base profile",
        ),
        ("remove: [core]\n", "unknown key 'remove'"),
        ("replace:\n  - id: user\n    disabled: true\n", "requires service 'user'"),
    ],
)
async def test_invalid_patches_fail_with_a_named_cause(
    tmp_path: Path, patch: str, message: str
) -> None:
    base = write(tmp_path / "base.yml", BASE)
    bad = write(tmp_path / "bad.yml", patch)
    with pytest.raises(PluginError, match=message) as error:
        mount(Context(), compose(base, (bad,), catalog()), catalog())
    assert "bad.yml" in str(error.value) or "requires service" in str(error.value)


async def test_base_profile_must_include_every_mandatory_plugin(tmp_path: Path) -> None:
    base = write(
        tmp_path / "base.yml", "profile: thin\nplugins:\n  - id: extra\n    plugin: test/extra\n"
    )
    with pytest.raises(PluginError, match="mandatory plugin 'test/core' is missing"):
        compose(base, (), catalog())


async def test_import_path_plugins_are_resolved_from_local_code(tmp_path: Path) -> None:
    module = tmp_path / "local_plugin_module.py"
    module.write_text(
        "from harbor.plugins import Plugin\n"
        "plugin = Plugin(name='local', role='observer', description='local',\n"
        "                apply=lambda c, k: None)\n",
        encoding="utf-8",
    )
    import sys

    sys.path.insert(0, str(tmp_path))
    try:
        base = write(tmp_path / "base.yml", BASE)
        overlay = write(
            tmp_path / "overlay.yml",
            "insert:\n  - id: local\n    plugin: local_plugin_module:plugin\n",
        )
        mounted = mount(Context(), compose(base, (overlay,), catalog()), catalog())
        assert mounted[-1].plugin.name == "local"
        missing = write(
            tmp_path / "missing.yml", "insert:\n  - id: x\n    plugin: nope_module:plugin\n"
        )
        with pytest.raises(PluginError, match="cannot import 'nope_module:plugin'"):
            compose(base, (missing,), catalog())
    finally:
        sys.path.remove(str(tmp_path))


async def test_emit_refuses_async_listeners_and_registration_closes_after_freeze() -> None:
    ctx = Context()

    async def late(value: int) -> None:
        return None

    with ctx.scope("p", mandatory=False):
        ctx.on("tick", late)
    with pytest.raises(PluginError, match="is async"):
        ctx.emit("tick", 1)
    ctx.freeze()
    with ctx.scope("q", mandatory=False), pytest.raises(PluginError, match="after mounting"):
        ctx.on("tick", lambda value: None)

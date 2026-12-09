from collections.abc import Iterable
from typing import Any

import pytest
from sqlalchemy import Select, false
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import source_policy
from harbor.auth import Identity
from harbor.source_policy import AllowAll


class DenyAll:
    readable: frozenset[str] | None = frozenset()

    def reads(self, source_id: str | None) -> bool:
        return False

    def allows(self, sources: Iterable[str]) -> bool:
        return False

    def objects(self, statement: Select[Any], table: Any = None) -> Select[Any]:
        return statement.where(false())

    def links(self, statement: Select[Any], table: Any = None) -> Select[Any]:
        return statement.where(false())

    def assertions(self, statement: Select[Any], table: Any = None) -> Select[Any]:
        return statement.where(false())

    def evidence(self, statement: Select[Any], table: Any = None) -> Select[Any]:
        return statement.where(false())

    def uploads(self, statement: Select[Any], table: Any = None) -> Select[Any]:
        return statement.where(false())


def deny_all(monkeypatch: pytest.MonkeyPatch) -> None:
    async def visibility(session: AsyncSession, user: Identity) -> DenyAll:
        return DenyAll()

    monkeypatch.setattr(source_policy, "visibility_for", visibility)


class HideLinks(AllowAll):
    def links(self, statement: Select[Any], table: Any = None) -> Select[Any]:
        return statement.where(false())


def hide_links(monkeypatch: pytest.MonkeyPatch) -> None:
    async def visibility(session: AsyncSession, user: Identity) -> HideLinks:
        return HideLinks()

    monkeypatch.setattr(source_policy, "visibility_for", visibility)

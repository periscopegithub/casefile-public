import json
from typing import Final
from uuid import NAMESPACE_URL, UUID, uuid5

ONTOGRAPH_NAMESPACE: Final[UUID] = uuid5(NAMESPACE_URL, "https://ontograph.invalid/v1")


def stable_id(*parts: str) -> str:
    return str(uuid5(ONTOGRAPH_NAMESPACE, json.dumps(parts)))

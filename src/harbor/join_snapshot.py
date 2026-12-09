import json
from hashlib import sha256

from harbor.join_contracts import ReferenceSnapshot


def reference_digest(snapshot: ReferenceSnapshot) -> str:
    payload = snapshot.model_dump(mode="json", exclude={"manifest": {"snapshot_sha256"}})
    canonical = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    return sha256(canonical.encode()).hexdigest()

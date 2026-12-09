import httpx
from preproduction_manifest import Manifest, PreflightError
from preproduction_runtime import settings_for, verify_schema

# Case memberships were removed with Ontograph: users come from admin-add and Team access is
# set in Admin, so the kit has no grant path left to call.
GRANT_RETIRED = "grant is retired: add users with admin-add, then set Team access in Admin"


def health(manifest: Manifest) -> None:
    verify_schema(settings_for(manifest))
    with httpx.Client(timeout=3, follow_redirects=False, trust_env=False) as client:
        response = client.get(
            f"http://127.0.0.1:{manifest.listener_port}/health",
            headers={
                "Origin": manifest.preproduction_origin,
                "X-Origin-Secret": manifest.preproduction_origin_secret.get_secret_value(),
            },
        )
    if response.status_code != 200 or response.json() != "ok":
        raise PreflightError("Selected API process is unavailable")

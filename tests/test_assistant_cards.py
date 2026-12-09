import json
from hashlib import sha256
from pathlib import Path

import httpx
import pytest

from harbor.assistant.cards import card_asset
from harbor.config import Settings
from harbor.main import create_app


@pytest.fixture(autouse=True)
def without_environment_files(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(Settings.model_config, "env_file", None)


@pytest.mark.anyio
async def test_enabled_cards_have_content_addressed_javascript(settings: Settings) -> None:
    # Given an isolated local app with an empty switch table and no model connection.
    app = create_app(settings.model_copy(update={"personal_ai_enabled": False}))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://127.0.0.1",
            headers={"Sec-Fetch-Site": "same-origin"},
        ) as client,
    ):
        # When a browser requests the built-in evidence card.
        response = await client.get("/api/assistant/cards/tool-search-evidence")
        # Then the immutable module is served, not a page or arbitrary source path.
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/javascript")
        assert response.headers["x-content-type-options"] == "nosniff"
        assert '"' in response.headers["etag"]
        assert "Card" in response.text
        digest = sha256(response.content).hexdigest()
        assert (
            await client.get(f"/api/assistant/cards/tool-search-evidence/{digest}")
        ).content == response.content
        assert (
            await client.get(f"/api/assistant/cards/tool-search-evidence/{'0' * 64}")
        ).status_code == 404
        assert (await client.get("/api/assistant/cards/tool-case-timeline")).status_code == 200
        assert (await client.get("/api/assistant/cards/no-such-tool")).status_code == 404
        assert (
            await client.get(
                "/api/assistant/cards/tool-search-evidence",
                headers={"Sec-Fetch-Site": "cross-site"},
            )
        ).status_code == 403


def test_tested_release_serves_only_matching_card_inventory(tmp_path: Path) -> None:
    from harbor.assistant.cards import ROOT

    root = ROOT.parents[3]
    directory = ROOT / "search_evidence"
    paths = [directory / name for name in ("plugin.yml", "card.js", "card.tsx", "tool.py")]
    entries = [
        {
            "path": p.relative_to(root).as_posix(),
            "bytes": len(p.read_bytes()),
            "sha256": sha256(p.read_bytes()).hexdigest(),
        }
        for p in paths
    ]
    manifest = tmp_path / "release.json"
    release = {"releaseId": "reviewed-release", "backend": {"inventory": {"files": entries}}}
    manifest.write_text(json.dumps(release))
    settings = Settings(data_dir=tmp_path).model_copy(
        update={
            "deployment_profile": "preproduction",
            "preproduction_release_id": "reviewed-release",
            "assistant_card_release_manifest": manifest,
        }
    )
    result = card_asset(settings, "tool-search-evidence")
    assert result is not None
    entries[1]["sha256"] = "0" * 64
    manifest.write_text(json.dumps(release))
    result = card_asset(settings, "tool-search-evidence")
    assert result is None


def test_preproduction_refuses_cards_without_tested_inventory(tmp_path: Path) -> None:
    # Given a release profile without a tested-release manifest.
    settings = Settings(data_dir=tmp_path).model_copy(
        update={"deployment_profile": "preproduction"}
    )
    # When resolving a shipped card, missing inventory is a closed gate.
    result = card_asset(settings, "tool-search-evidence")
    assert result is None


def test_preproduction_rejects_installed_card_switch(tmp_path: Path) -> None:
    # Given a profile that tries to bypass validation by copying settings.
    settings = Settings(data_dir=tmp_path).model_copy(
        update={
            "deployment_profile": "preproduction",
            "assistant_allow_installed_cards": True,
        }
    )
    # When the app is constructed, unsafe card loading must still fail closed.
    with pytest.raises(ValueError, match="installed cards"):
        create_app(settings)


@pytest.mark.parametrize("enabled", [False, True])
def test_installed_cards_require_explicit_local_opt_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, enabled: bool
) -> None:
    # Given an installed tool explicitly present in the local profile.
    (tmp_path / "qa_card_plugin.py").write_text(
        "from harbor.plugins import Plugin\n"
        'PLUGIN = Plugin(name="qa/experiment", role="tool", description="QA", '
        "apply=lambda ctx, config: None)\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    overlay = tmp_path / "overlay.yml"
    overlay.write_text("insert:\n  - id: experiment\n    plugin: qa_card_plugin:PLUGIN\n")
    card_dir = tmp_path / "card"
    card_dir.mkdir()
    (card_dir / "plugin.yml").write_text(
        'id: qa/experiment\nrole: tool\nversion: "1"\ncard: card.js\n'
        'supported_tool_versions: ["1"]\n'
    )
    (card_dir / "card.js").write_text("export function Card(){return null;}")
    settings = Settings(
        data_dir=tmp_path,
        assistant_profile_overlay=overlay,
        assistant_allow_installed_cards=enabled,
        assistant_installed_card_directories=(card_dir,),
    )
    # When resolving its card, only an opted-in local environment gets the module.
    result = card_asset(settings, "experiment")
    assert (result is not None) is enabled

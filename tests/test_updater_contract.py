from __future__ import annotations

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_tauri_updater_is_signed_and_points_to_github_releases() -> None:
    config = json.loads(
        (ROOT / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8")
    )
    updater = config["plugins"]["updater"]

    assert config["bundle"]["createUpdaterArtifacts"] is True
    assert updater["pubkey"].startswith("dW50cnVzdGVkIGNvbW1lbnQ6")
    assert updater["endpoints"] == [
        "https://github.com/bobthecomputer/Neyvia/"
        "releases/latest/download/latest.json"
    ]
    serialized = json.dumps(config)
    assert "PRIVATE_KEY" not in serialized
    assert "SIGNING_PRIVATE" not in serialized


def test_desktop_capability_grants_only_required_update_operations() -> None:
    capability = json.loads(
        (ROOT / "src-tauri" / "capabilities" / "desktop.json").read_text(
            encoding="utf-8"
        )
    )

    assert capability["platforms"] == ["macOS", "windows", "linux"]
    # Updates, relaunch, and notifications with their click listener. The permissions that showed, restored or
    # focused a window were taken out on purpose (edb80275f), and only Neyvia's own window has any of these.
    assert set(capability["permissions"]) == {
        "updater:default",
        "process:default",
        "notification:default",
        "notification:allow-register-listener",
    }
    assert capability["webviews"] == ["main"]
    assert "remote" not in capability


def test_release_workflow_requires_signing_secrets_and_updater_json() -> None:
    workflow = (
        ROOT / ".github" / "workflows" / "publish-desktop-release.yml"
    ).read_text(encoding="utf-8")

    assert "TAURI_SIGNING_PRIVATE_KEY" in workflow
    assert "TAURI_SIGNING_PRIVATE_KEY_PASSWORD" in workflow
    assert "nsis/latest.json" in workflow  # the list that installed apps read
    assert "gh release create" in workflow and "--draft" in workflow


def test_settings_surface_has_large_real_update_action() -> None:
    panel = (
        ROOT / "web" / "src" / "neyvia" / "next" / "NxUpdate.jsx"
    ).read_text(encoding="utf-8")

    # One button: it looks for a release first, then names the version it would install. Looking alone installs nothing.
    assert "onClick={() => void run(" in panel and "disabled={busy}" in panel
    assert '`Download and install ${update.version}` : "Check for a release"}' in panel
    assert "await update.downloadAndInstall(" in panel
    assert "await relaunch()" in panel
    assert "Downloading the signed update" in panel
    assert "until you say so" in panel or "you install it here" in panel

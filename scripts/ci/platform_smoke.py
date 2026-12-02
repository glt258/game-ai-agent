"""Run the small source-install portability contract on one CI runner."""

from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from persistence import PersistenceUnitOfWork
from runtime_paths import resolve_app_data_directory
from web.app import create_app
from web.schemas.character_skill import CharacterSkillDesignRequestDTO
from web.services.character_skill_design import CharacterSkillDesignApplication
from web.services.skill_playground import SkillPlaygroundApplication


def _unified_cli_command() -> list[str]:
    scripts_dir = Path(sysconfig.get_path("scripts"))
    for candidate in (
        scripts_dir / "game-ai-agent",
        scripts_dir / "game-ai-agent.exe",
        scripts_dir / "game-ai-agent.cmd",
    ):
        if candidate.is_file():
            if candidate.suffix.lower() == ".cmd":
                return [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", str(candidate)]
            return [str(candidate)]
    raise RuntimeError(f"game-ai-agent console script not found in {scripts_dir}")


def _run_unified_cli(
    *args: str, fake_secret: str | None = None
) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    for key in ("NPC_LLM_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY"):
        environment.pop(key, None)
    if fake_secret is not None:
        environment["OPENAI_API_KEY"] = fake_secret
    environment["NPC_RUN_LIVE_SMOKE"] = "0"
    return subprocess.run(
        [*_unified_cli_command(), *args],
        cwd=Path.cwd(),
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="strict",
        check=False,
    )


def _assert_unified_cli() -> None:
    help_result = _run_unified_cli("--help")
    if help_result.returncode != 0 or "doctor" not in help_result.stdout:
        raise RuntimeError(f"game-ai-agent --help failed: {help_result.stderr}")
    version_result = _run_unified_cli("--version")
    if version_result.returncode != 0 or not version_result.stdout.strip():
        raise RuntimeError(f"game-ai-agent --version failed: {version_result.stderr}")
    human_doctor_result = _run_unified_cli("doctor")
    if human_doctor_result.returncode != 0 or "Core runtime:" not in human_doctor_result.stdout:
        raise RuntimeError(f"game-ai-agent doctor failed: {human_doctor_result.stderr}")
    doctor_result = _run_unified_cli("doctor", "--json")
    if doctor_result.returncode != 0:
        raise RuntimeError(f"game-ai-agent doctor failed: {doctor_result.stderr}")
    payload = json.loads(doctor_result.stdout)
    if payload.get("core_ready") is not True:
        raise RuntimeError(f"game-ai-agent doctor did not report core_ready: {payload}")
    secret = "W4-S5D-FAKE-SECRET-DO-NOT-LEAK"
    secret_human = _run_unified_cli("doctor", fake_secret=secret)
    secret_json = _run_unified_cli("doctor", "--json", fake_secret=secret)
    if secret_human.returncode != 0 or secret_json.returncode != 0:
        raise RuntimeError("doctor secret smoke failed")
    if secret in f"{secret_human.stdout}\n{secret_human.stderr}\n{secret_json.stdout}\n{secret_json.stderr}":
        raise RuntimeError("doctor secret smoke leaked the fake secret")


def _expect(response, status_code: int, label: str) -> dict[str, Any]:
    if response.status_code != status_code:
        raise RuntimeError(f"{label} returned {response.status_code}: {response.text}")
    payload = response.json()
    if not isinstance(payload, dict):
        raise RuntimeError(f"{label} did not return a JSON object")
    return payload


def _assert_runtime_path_contract() -> None:
    root = Path(tempfile.mkdtemp(prefix="along-street-platform-测试-"))
    try:
        app_data = resolve_app_data_directory(
            platform=sys.platform,
            environ={
                "LOCALAPPDATA": str(root / "LocalAppData"),
                "XDG_DATA_HOME": str(root / "xdg"),
            },
            home=root / "home",
        )
        platform_name = sys.platform.lower()
        if platform_name == "win32":
            expected = root / "LocalAppData" / "game-ai-agent"
        elif platform_name == "darwin":
            expected = root / "home" / "Library" / "Application Support" / "game-ai-agent"
        else:
            expected = root / "xdg" / "game-ai-agent"
        if app_data != expected:
            raise RuntimeError(f"unexpected app-data path: {app_data} != {expected}")
    finally:
        root.rmdir()


def _save_payload(
    generated: dict[str, object], association: dict[str, object]
) -> dict[str, object]:
    return {
        "schema_version": "web-saved-character-save/0.1",
        "request": generated["request"],
        "draft": generated["draft"],
        "plan": generated["plan"],
        "associations": [association],
    }


def main() -> int:
    _assert_unified_cli()
    _assert_runtime_path_contract()
    with tempfile.TemporaryDirectory(prefix="along-street-platform-测试-") as temp_name:
        database_path = Path(temp_name) / "中文" / "studio.db"
        app = create_app(
            database_path=database_path,
            generation_mode="offline",
        )
        studio_origin = "http://127.0.0.1:3000"
        with TestClient(
            app,
            base_url="http://127.0.0.1",
            client=("127.0.0.1", 50000),
        ) as client:
            _expect(client.get("/api/system/health"), 200, "health")
            _expect(client.get("/openapi.json"), 200, "OpenAPI")
            generated = _expect(
                client.post(
                    "/api/characters/generate",
                    headers={"Origin": studio_origin},
                    json={
                        "brief": "Design a support character.",
                        "combat_role_profile": {"primary_role": "support", "secondary_roles": []},
                        "request_id": "platform_smoke",
                    },
                ),
                200,
                "character generation",
            )
            skill_request = CharacterSkillDesignRequestDTO.model_validate({
                "character": {
                    "request": generated["request"],
                    "draft": generated["draft"],
                    "plan": generated["plan"],
                },
                "skill": {
                    "family": "support",
                    "mode": "active",
                    "brief": "Protect allies",
                    "constraints": [],
                    "preset_id": "character_support_skill_v1",
                    "execution_mode": "offline",
                },
            })
            # The retired single-skill API is no longer mounted. Build only the
            # synthetic artifact used to exercise saved association persistence.
            skill = CharacterSkillDesignApplication(
                skill_playground=SkillPlaygroundApplication()
            ).design(skill_request).model_dump(mode="json")
            association = {
                "association_id": f"session-skill:primary:{skill['artifact_digest']}",
                "artifact": skill["artifact"],
                "binding": skill["binding"],
                "artifact_compatibility": skill["artifact_compatibility"],
                "slot": "primary",
                "order": 0,
                "family": "support",
                "mode": "active",
                "display_summary": "Protect allies",
            }
            saved = _expect(
                client.post("/api/saved-characters", json=_save_payload(generated, association)),
                201,
                "character save",
            )["saved"]
            if not isinstance(saved, dict) or not saved["current_kit_assignment_id"]:
                raise RuntimeError("saved Character did not receive a CharacterKit assignment")

        with PersistenceUnitOfWork(database_path) as unit:
            if unit.schema_version != 11:
                raise RuntimeError("platform smoke did not bootstrap schema v11")

        reopened_app = create_app(database_path=database_path, generation_mode="offline")
        with TestClient(
            reopened_app,
            base_url="http://127.0.0.1",
            client=("127.0.0.1", 50000),
        ) as client:
            opened = _expect(
                client.get(f"/api/saved-characters/{saved['character_id']}"),
                200,
                "character reopen",
            )
            if (
                opened["associations"][0]["association_id"]
                != saved["associations"][0]["association_id"]
            ):
                raise RuntimeError("Character Skill association did not survive reopen")
            if opened["kit"]["kit_digest"] != saved["kit"]["kit_digest"]:
                raise RuntimeError("CharacterKit did not survive reopen")

    print(
        json.dumps(
            {
                "platform": platform.system(),
                "machine": platform.machine(),
                "python": platform.python_version(),
                "schema": 4,
                "character_skill_kit_round_trip": True,
                "temporary_unicode_path_cleanup": True,
                "live_calls": 0,
                "unified_cli": True,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Command-line runner for Story Generation V1 (offline or live provider).

Examples:
    py -m story_generation.cli --mode offline --preset premiere_rescue --out-dir tmp/story_run
    py -m story_generation.cli --mode live --stage concepts --preset premiere_rescue
    py -m story_generation.cli --mode live --stage full --preset premiere_rescue --select dir_1 --out-dir tmp/story_live
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path

import yaml  # type: ignore[import-untyped]

from agents.errors import ModelConfigurationError
from agents.live_llm import LiveLLMAdapter
from agents.model_factory import LiveLLMSettings
from agents.openai_provider import OpenAIChatClient
from web.services.llm_provider_settings import LLMProviderSettingsService

from .contracts import StoryBriefContract, StoryGenerationError
from .presets import PRESET_BRIEFS
from .workflow import DeterministicStoryGenerationModel, StoryGenerationV1Workflow


def load_brief(preset: str | None, brief_file: str | None) -> StoryBriefContract:
    if preset is not None:
        if preset not in PRESET_BRIEFS:
            raise ValueError(f"Unknown preset '{preset}'. Available: {sorted(PRESET_BRIEFS)}")
        return StoryBriefContract.model_validate(PRESET_BRIEFS[preset])
    if brief_file is None:
        raise ValueError("Provide either --preset or --brief-file")
    raw_text = Path(brief_file).read_text(encoding="utf-8")
    loaded = yaml.safe_load(raw_text)
    if not isinstance(loaded, dict):
        raise ValueError("--brief-file must contain a JSON or YAML object")
    return StoryBriefContract.model_validate(loaded)


def _resolve_live_model(
    *,
    environment: dict[str, str],
    provider_override: str | None = None,
    model_override: str | None = None,
    timeout_seconds: float = 180.0,
) -> LiveLLMAdapter:
    """Resolve live model: explicit CLI override -> saved Studio setting -> environment."""

    env = dict(environment)
    if provider_override:
        env["NPC_LLM_PROVIDER"] = provider_override
    if model_override:
        env["NPC_LLM_MODEL"] = model_override
    env.setdefault("NPC_LLM_TIMEOUT_SECONDS", str(min(max(timeout_seconds, 5.0), 300.0)))

    if not provider_override and not model_override:
        try:
            service = LLMProviderSettingsService(environment=env)
            resolved = service.resolve_for_live(operation="character_generation")
            client = OpenAIChatClient(
                api_key=resolved.api_key,
                model=resolved.route.model_id,
                base_url=resolved.route.base_url,
                timeout_seconds=min(max(timeout_seconds, 5.0), 300.0),
                profile=resolved.route.profile,
            )
            return LiveLLMAdapter(
                client,
                provider=resolved.route.provider_id,
                model=resolved.route.model_id,
                profile=resolved.route.profile,
                timeout_seconds=min(max(timeout_seconds, 5.0), 300.0),
                max_retries=2,
                route=resolved.route,
            )
        except Exception:
            pass

    settings = LiveLLMSettings.from_environment(env, operation="character_generation")

    client = OpenAIChatClient(
        api_key=settings.api_key,
        model=settings.model,
        base_url=settings.base_url,
        timeout_seconds=settings.timeout_seconds,
        profile=settings.profile,
    )
    return LiveLLMAdapter(
        client,
        provider=settings.provider,
        model=settings.model,
        profile=settings.profile,
        timeout_seconds=settings.timeout_seconds,
        max_retries=settings.max_retries,
        route=settings.route,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run Story Generation V1 (Brief -> Concepts -> Blueprint -> Scene Scripts)."
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--preset", choices=sorted(PRESET_BRIEFS), help="Built-in Along Street quest preset")
    source.add_argument("--brief-file", help="Path to a JSON/YAML StoryBriefContract file")
    parser.add_argument("--mode", choices=("offline", "live"), default="offline")
    parser.add_argument("--stage", choices=("concepts", "full"), default="full")
    parser.add_argument("--select", dest="selected_concept_id", help="Concept ID to expand (e.g. dir_1)")
    parser.add_argument("--provider", help="Live provider override")
    parser.add_argument("--model-name", help="Live model override")
    parser.add_argument("--timeout", type=float, default=180.0, help="Per-attempt live timeout seconds")
    parser.add_argument("--out-dir", help="Optional output directory for JSON + Studio Markdown files")
    args = parser.parse_args(argv)

    try:
        brief = load_brief(args.preset, args.brief_file)
        model = (
            DeterministicStoryGenerationModel()
            if args.mode == "offline"
            else _resolve_live_model(
                environment=dict(os.environ),
                provider_override=args.provider,
                model_override=args.model_name,
                timeout_seconds=args.timeout,
            )
        )
        workflow = StoryGenerationV1Workflow(model)

        if args.stage == "concepts":
            concepts, _ = workflow.run_concept_search(brief)
            output_json = concepts.model_dump(mode="json")
            if args.out_dir:
                out = Path(args.out_dir)
                out.mkdir(parents=True, exist_ok=True)
                (out / "concepts.json").write_text(
                    json.dumps(output_json, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            print(json.dumps(output_json, ensure_ascii=False, indent=2))
            return 0

        package = workflow.run_full_pipeline(
            brief,
            selected_concept_id=args.selected_concept_id,
        )
        markdown = package.to_markdown()
        studio_draft = package.to_studio_draft_payload()
        if args.out_dir:
            out = Path(args.out_dir)
            out.mkdir(parents=True, exist_ok=True)
            (out / "package.json").write_text(
                json.dumps(package.model_dump(mode="json"), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            (out / "studio_draft.json").write_text(
                json.dumps(studio_draft, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            (out / "script.md").write_text(markdown, encoding="utf-8")
            print(f"Wrote package.json, studio_draft.json, and script.md to {out}")
        else:
            print(markdown)
        return 0
    except (ValueError, StoryGenerationError, ModelConfigurationError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

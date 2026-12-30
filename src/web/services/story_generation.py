"""Local Studio web service bridging Story Generation V1 with Studio provider settings."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable

from agents.errors import ModelConfigurationError, ModelError
from agents.live_llm import LiveLLMAdapter
from agents.model_protocol import AgentModel
from agents.openai_provider import OpenAIChatClient
from knowledge.loader import (
    Resource,
    default_data_dir,
    join_resource,
    load_canon,
    normalize_resource,
)
from story_generation.context import StoryPlanningContextAssembler
from story_generation.contracts import StoryBriefContract, StoryGenerationError
from story_generation.presets import PRESET_BRIEFS
from story_generation.workflow import (
    DeterministicStoryGenerationModel,
    StoryGenerationV1Workflow,
    _audit_summary,
)

from ..errors import WebApplicationError, map_generation_exception
from ..schemas.story_generation import (
    GenerationMode,
    StoryBlueprintRequest,
    StoryBlueprintResponse,
    StoryConceptSearchRequest,
    StoryConceptSearchResponse,
    StoryGenerationCharacterOption,
    StoryGenerationFactionOption,
    StoryGenerationMetaResponse,
    StoryGenerationPresetOption,
    StoryGenerationProviderStatus,
    StorySceneScriptRequest,
    StorySceneScriptResponse,
)
from .llm_provider_settings import LLMProviderSettingsError, LLMProviderSettingsService

LOGGER = logging.getLogger(__name__)
_DISTRICT_LINE_PATTERN = re.compile(r"- \*\*(.+?)\*\*：\s*(.+)")

_PRESET_LABELS: dict[str, str] = {
    "premiere_rescue": "返场快门（新河区 · 夜莺 / 帕菲）",
    "nanzhan_audit": "拒赔回执（南栈 · 维斯珀 / 唐栖）",
}


class StoryGenerationWebApplication:
    """Stateless, non-Canon 3-stage Story Generation V1 application for Studio `/stories`."""

    def __init__(
        self,
        *,
        provider_settings: LLMProviderSettingsService | None = None,
        data_dir: Resource | str | None = None,
        live_model_factory: Callable[[], AgentModel] | None = None,
        live_timeout_seconds: float = 150.0,
    ) -> None:
        self._provider_settings = provider_settings or LLMProviderSettingsService()
        self._data_dir = None if data_dir is None else normalize_resource(data_dir)
        self._assembler = StoryPlanningContextAssembler(data_dir=self._data_dir)
        self._live_model_factory = live_model_factory
        self._live_timeout_seconds = min(max(live_timeout_seconds, 10.0), 170.0)

    def _provider_status(self) -> StoryGenerationProviderStatus:
        if self._live_model_factory is not None:
            return StoryGenerationProviderStatus(
                configured=True,
                provider="injected",
                model="test-live",
                source="injected",
            )
        try:
            resolved = self._provider_settings.resolve_for_live(operation="character_generation")
            return StoryGenerationProviderStatus(
                configured=True,
                provider=resolved.route.provider_id,
                model=resolved.route.model_id,
                source=resolved.source,
            )
        except (LLMProviderSettingsError, ModelConfigurationError) as error:
            return StoryGenerationProviderStatus(
                configured=False,
                error_message=str(error),
            )

    def _build_model(self, mode: GenerationMode) -> AgentModel:
        if mode == "offline":
            return DeterministicStoryGenerationModel()
        if self._live_model_factory is not None:
            return self._live_model_factory()
        try:
            resolved = self._provider_settings.resolve_for_live(operation="character_generation")
        except LLMProviderSettingsError as error:
            raise WebApplicationError(
                error.code,
                error.message,
                status_code=error.status_code,
                stage="story_generation",
                retryable=False,
            ) from error
        except ModelConfigurationError as error:
            raise WebApplicationError(
                "STORY_LIVE_PROVIDER_NOT_CONFIGURED",
                "尚未配置可用的 Live 模型。请先在 Studio 设置页保存 Provider 与 API Key，或切到离线模式试用。",
                status_code=400,
                stage="story_generation",
                retryable=False,
            ) from error

        client = OpenAIChatClient(
            api_key=resolved.api_key,
            model=resolved.route.model_id,
            base_url=resolved.route.base_url,
            timeout_seconds=self._live_timeout_seconds,
            profile=resolved.route.profile,
        )
        return LiveLLMAdapter(
            client,
            provider=resolved.route.provider_id,
            model=resolved.route.model_id,
            profile=resolved.route.profile,
            timeout_seconds=self._live_timeout_seconds,
            max_retries=1,
            route=resolved.route,
        )

    def _workflow(self, mode: GenerationMode) -> StoryGenerationV1Workflow:
        return StoryGenerationV1Workflow(
            self._build_model(mode),
            context_assembler=self._assembler,
        )

    @staticmethod
    def _translate_error(error: Exception, *, stage: str) -> WebApplicationError:
        if isinstance(error, WebApplicationError):
            return error
        if isinstance(error, StoryGenerationError):
            status = 422 if error.code.startswith(("UNKNOWN_", "FORBIDDEN_", "SCENE_LACKS_")) else 502
            return WebApplicationError(
                error.code,
                error.message,
                status_code=status,
                stage=stage,
                retryable=status >= 500,
            )
        if isinstance(error, (ModelError, ModelConfigurationError)):
            return map_generation_exception(error)
        LOGGER.error("story_generation_unexpected_error stage=%s type=%s", stage, type(error).__name__)
        return WebApplicationError(
            "STORY_GENERATION_FAILED",
            "剧情生成过程出现异常，请稍后重试。",
            status_code=500,
            stage=stage,
            retryable=True,
        )

    def metadata(self) -> StoryGenerationMetaResponse:
        root = default_data_dir() if self._data_dir is None else self._data_dir
        raw = load_canon(root)
        characters: list[StoryGenerationCharacterOption] = []
        for record in raw["characters"]:
            name_block = record.get("name") if isinstance(record.get("name"), dict) else {}
            basic = record.get("basic_profile") if isinstance(record.get("basic_profile"), dict) else {}
            identity = record.get("identity") if isinstance(record.get("identity"), dict) else {}
            gameplay = record.get("gameplay") if isinstance(record.get("gameplay"), dict) else {}
            characters.append(
                StoryGenerationCharacterOption(
                    id=str(record["id"]),
                    display_name=str(name_block.get("display_name") or record["id"]),
                    occupation=str(basic.get("occupation") or ""),
                    faction_id=identity.get("faction_id"),
                    playable=bool(gameplay.get("playable", True)),
                )
            )
        factions = [
            StoryGenerationFactionOption(
                id=str(record["id"]),
                name=str(record.get("name") or record["id"]),
            )
            for record in raw["factions"]
        ]
        world_bible_path = join_resource(root, "canon", "world_bible.md")
        districts: list[str] = []
        if world_bible_path.is_file():
            text = world_bible_path.read_text(encoding="utf-8")
            start = text.find("## 3. 故事发生城市")
            if start >= 0:
                end = text.find("\n## ", start + 1)
                section = text[start : end if end >= 0 else len(text)]
                districts = [m.group(1).strip() for m in _DISTRICT_LINE_PATTERN.finditer(section)]
        if not districts:
            districts = ["南栈街区", "新河区", "中央湾", "槐庭区", "东港带"]

        valid_char_ids = {c.id for c in characters}
        valid_faction_ids = {f.id for f in factions}
        presets: list[StoryGenerationPresetOption] = []
        for preset_id, raw_brief in PRESET_BRIEFS.items():
            brief = StoryBriefContract.model_validate(raw_brief)
            if (
                set(brief.featured_character_ids).issubset(valid_char_ids)
                and set(brief.support_character_ids).issubset(valid_char_ids)
                and set(brief.forbidden_character_ids).issubset(valid_char_ids)
                and set(brief.faction_ids).issubset(valid_faction_ids)
            ):
                presets.append(
                    StoryGenerationPresetOption(
                        id=preset_id,
                        label=_PRESET_LABELS.get(preset_id, preset_id),
                        brief=brief,
                    )
                )

        return StoryGenerationMetaResponse(
            characters=characters,
            factions=factions,
            districts=districts,
            presets=presets,
            provider_status=self._provider_status(),
        )

    def generate_concepts(self, payload: StoryConceptSearchRequest) -> StoryConceptSearchResponse:
        try:
            workflow = self._workflow(payload.mode)
            context = workflow.assemble_context(payload.brief)
            concepts, audit = workflow.run_concept_search(payload.brief, context=context)
            return StoryConceptSearchResponse(
                mode=payload.mode,
                context_fingerprint=context.context_fingerprint,
                reference_ids=list(context.reference_ids),
                concept_search=concepts,
                audit=_audit_summary("stage_1_concept_search", audit),
            )
        except Exception as error:
            raise self._translate_error(error, stage="story_generation_concepts") from error

    def generate_blueprint(self, payload: StoryBlueprintRequest) -> StoryBlueprintResponse:
        try:
            workflow = self._workflow(payload.mode)
            context = workflow.assemble_context(payload.brief)
            blueprint, audit = workflow.run_blueprint(
                payload.brief,
                payload.selected_concept,
                context=context,
                human_feedback=payload.human_feedback,
            )
            return StoryBlueprintResponse(
                mode=payload.mode,
                context_fingerprint=context.context_fingerprint,
                reference_ids=list(context.reference_ids),
                blueprint=blueprint,
                audit=_audit_summary("stage_2_blueprint", audit),
            )
        except Exception as error:
            raise self._translate_error(error, stage="story_generation_blueprint") from error

    def generate_scene(self, payload: StorySceneScriptRequest) -> StorySceneScriptResponse:
        try:
            workflow = self._workflow(payload.mode)
            context = workflow.assemble_context(payload.brief)
            script, audit = workflow.run_scene_script(
                payload.brief,
                payload.blueprint,
                payload.scene_id,
                context=context,
                prior_handoff=payload.prior_handoff,
                human_feedback=payload.human_feedback,
            )
            return StorySceneScriptResponse(
                mode=payload.mode,
                scene_script=script,
                rendered_script=script.render_script_text(),
                audit=_audit_summary(f"stage_3_{payload.scene_id}", audit),
            )
        except Exception as error:
            raise self._translate_error(error, stage="story_generation_scene") from error

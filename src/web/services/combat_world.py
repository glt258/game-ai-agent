"""Allowlisted read/write adapter for local character combat records."""

from __future__ import annotations

import copy
import hashlib
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Mapping

import yaml
from yaml.nodes import MappingNode, ScalarNode, SequenceNode

from along_street_resources import data_root
from character_intelligence.combat_skillkit_creative_ir import (
    CANON_STANDARD_GROWTH_CURVE_ID,
)
from character_intelligence.combat_skillkit_v2 import (
    ALL_SKILL_SLOTS,
    CombatSkillKitV2,
    CombatSkillV2,
)

from .canon_storage import (
    CanonResourceWriteConflictError,
    atomic_write_canon_resource,
)
from .character_profile_documents import (
    LocalCharacterProfileGuide,
    default_character_profile_guide_path,
)

_CHARACTER_REGISTRY = Path("characters") / "characters.yaml"
_PROTAGONIST_RECORD = Path("characters") / "player_protagonist.yaml"
_PLAYER_CHARACTER_ID = "player_defined_protagonist"
_FORMAL_PROFESSIONS = frozenset(
    {"assault", "breaker", "catalyst", "coordinator", "amplifier", "guard"}
)


class CombatWorldError(ValueError):
    """Safe error for local Canon lookup, validation, and write conflicts."""


@dataclass(frozen=True)
class SkillDesignProgress:
    """Active Canon design and its provenance, independent of local draft progress."""

    status: str
    kind: str | None = None
    design_id: str | None = None
    draft_id: str | None = None
    revision: int | None = None


@dataclass(frozen=True)
class CombatWorldCharacter:
    character_id: str
    display_name: str
    source_fingerprint: str
    source_status: str
    kit: dict[str, Any]
    context: dict[str, Any]
    creative_design: dict[str, Any] | None = None
    retired_skill_design_id: str | None = None

    @property
    def skill_design(self) -> SkillDesignProgress:
        return resolve_skill_design(self.kit, self.creative_design, self.retired_skill_design_id)

    @property
    def active_runtime_kit(self) -> dict[str, Any] | None:
        """A retained runtime kit may have been retired or superseded by a creative design."""
        source = self.kit.get("authoring_source")
        if not isinstance(source, dict):
            return None
        active = self.skill_design
        if active.kind == "CREATIVE":
            # Re-finalizing the same draft can reuse its design ID across versions.
            creative = self.creative_design or {}
            if (
                creative.get("content_version") != source["content_version"]
                or creative.get("content_digest") != source["content_digest"]
            ):
                return None
        if (
            active.design_id == source.get("design_id")
            and active.draft_id == source.get("authoring_draft_id")
            and self.kit.get("validation_metadata", {}).get("review_state") == "VALIDATED"
        ):
            return self.kit
        return None


class LocalCombatWorldAdapter:
    """Read two fixed character resources and write only to their source record."""

    def __init__(
        self,
        *,
        root: Path | None = None,
        character_profile_guide_path: Path | None = None,
        use_default_design_catalog: bool = False,
    ) -> None:
        resource_root = data_root() if root is None else root
        if not isinstance(resource_root, Path):
            resource_root = Path(str(resource_root))
        self._root = resource_root.resolve()
        # An explicit world uses its own catalog. The default can use public resources.
        self.design_catalog_root = self._root if root is not None and not use_default_design_catalog else None
        # A configured data root selects read data; write access still requires
        # an explicit adapter construction by the production app or a test.
        self._write_enabled = root is not None
        guide_path = character_profile_guide_path
        if guide_path is None and root is None:
            guide_path = default_character_profile_guide_path()
        self._character_profile_guide = (
            LocalCharacterProfileGuide(guide_path) if guide_path is not None else None
        )

    def list_characters(self) -> list[dict[str, Any]]:
        """List combat roles with one registry read, independent of roster size.

        WHY: resolving every ID through ``_record`` reparsed the whole YAML
        registry for each role. The roster is a single source document, so each
        role can be normalized directly from that already validated document.
        """

        registry, registry_raw = self._read_yaml_resource(_CHARACTER_REGISTRY)
        entries = registry.get("characters") if isinstance(registry, dict) else None
        if not isinstance(entries, list):
            raise CombatWorldError("角色 Registry 格式错误。")

        result: list[dict[str, Any]] = []
        for record in entries:
            if not isinstance(record, dict):
                continue
            character_id = record.get("id")
            profile = record.get("combat")
            if not isinstance(character_id, str) or not isinstance(profile, dict):
                continue
            result.append(
                self._character_summary(
                    character_id,
                    record,
                    registry_raw,
                    "combat",
                    profile,
                )
            )

        protagonist, protagonist_raw = self._read_yaml_resource(_PROTAGONIST_RECORD)
        if isinstance(protagonist, dict) and protagonist.get("id") == _PLAYER_CHARACTER_ID:
            profile_key = (
                "combat_profile"
                if isinstance(protagonist.get("combat_profile"), dict)
                else "combat"
            )
            profile = protagonist.get(profile_key)
            if isinstance(profile, dict):
                result.append(
                    self._character_summary(
                        _PLAYER_CHARACTER_ID,
                        protagonist,
                        protagonist_raw,
                        profile_key,
                        profile,
                    )
                )
        return result

    def _character_summary(
        self,
        character_id: str,
        record: dict[str, Any],
        raw: bytes,
        profile_key: str,
        profile: dict[str, Any],
    ) -> dict[str, Any]:
        fingerprint = _sha256(raw)
        kit = self._kit_from_record(character_id, record, fingerprint, profile_key, profile)
        design = resolve_skill_design(
            kit.model_dump(mode="json"), profile.get("creative_design"), profile.get("retired_skill_design_id")
        )
        return {
            "character_id": character_id,
            "display_name": kit.display_name,
            "source_status": "CANON",
            "source_fingerprint": fingerprint,
            "combat_identity": kit.combat_identity.model_dump(),
            "design_version": kit.design_version,
            "skill_design_status": design.status,
            "published_design_draft_id": design.draft_id,
        }

    def get_character(self, character_id: str) -> CombatWorldCharacter:
        record, raw, profile_key, profile = self._record(character_id)
        fingerprint = _sha256(raw)
        kit = self._kit_from_record(character_id, record, fingerprint, profile_key, profile)
        creative_design = (
            copy.deepcopy(profile["creative_design"])
            if isinstance(profile.get("creative_design"), dict)
            else None
        )
        return CombatWorldCharacter(
            character_id=character_id,
            display_name=kit.display_name,
            source_fingerprint=fingerprint,
            source_status="CANON",
            kit=kit.model_dump(mode="json"),
            context=_character_context(record),
            creative_design=creative_design,
            retired_skill_design_id=profile.get("retired_skill_design_id"),
        )

    def get_character_profile_document(
        self,
        character_id: str,
        *,
        expected_source_version: str | None = None,
    ) -> dict[str, Any]:
        """Read only a unique, role-specific private guide section."""

        if self._character_profile_guide is None:
            return LocalCharacterProfileGuide.unavailable_result(
                "NOT_CONFIGURED",
                character_id,
            )

        record, _raw, _profile_key, _profile = self._record(character_id)
        candidate_titles = _unique_profile_heading_candidates(
            character_id,
            record,
            self._load_file(_CHARACTER_REGISTRY),
            self._load_file(_PROTAGONIST_RECORD),
        )
        return self._character_profile_guide.read_for_character(
            character_id,
            candidate_titles,
            expected_source_version=expected_source_version,
        )

    def standard_skill_growth_curve(
        self, character_id: str | None = None
    ) -> dict[str, Any] | None:
        """Return a selected character's curve, or an unambiguous shared curve."""

        if character_id is not None:
            _record, _raw, _profile_key, profile = self._record(character_id)
            progression = profile.get("progression") if isinstance(profile, dict) else None
            scale = progression.get("level_scale") if isinstance(progression, dict) else None
            if scale is None:
                return None
            return {
                "curve_id": CANON_STANDARD_GROWTH_CURVE_ID,
                "factors": [str(value) for value in _parse_level_scale(scale)],
            }

        registry = self._load_file(_CHARACTER_REGISTRY)
        protagonist = self._load_file(_PROTAGONIST_RECORD)
        documents = [registry, protagonist]
        curves: list[tuple[Decimal, ...]] = []
        for document in documents:
            records = document.get("characters", []) if isinstance(document, dict) else []
            if isinstance(document, dict) and document.get("id") == _PLAYER_CHARACTER_ID:
                records = [document]
            if not isinstance(records, list):
                continue
            for record in records:
                if not isinstance(record, dict):
                    continue
                for profile_key in ("combat", "combat_profile"):
                    profile = record.get(profile_key)
                    progression = profile.get("progression") if isinstance(profile, dict) else None
                    scale = progression.get("level_scale") if isinstance(progression, dict) else None
                    if scale is None:
                        continue
                    curves.append(_parse_level_scale(scale))

        if not curves:
            return None
        if any(curve != curves[0] for curve in curves[1:]):
            # A global default is unavailable when copies disagree. The
            # selected character can still provide its own curve explicitly.
            return None
        return {
            "curve_id": CANON_STANDARD_GROWTH_CURVE_ID,
            "factors": [str(value) for value in curves[0]],
        }

    def preview_writeback(
        self,
        character_id: str,
        kit_payload: dict[str, Any],
        *,
        expected_fingerprint: str,
    ) -> dict[str, Any]:
        record, raw, _profile_key, _profile = self._record(character_id)
        actual_fingerprint = _sha256(raw)
        if actual_fingerprint != expected_fingerprint:
            raise CombatWorldError("世界观角色资料已变化，请重新载入后再预览。")
        kit = _validate_writeback_kit(character_id, kit_payload, actual_fingerprint)
        canon_field = "combat_profile" if "combat_profile" in record else "combat"
        if canon_field not in record or not isinstance(record[canon_field], dict):
            raise CombatWorldError("角色资料没有可安全写入的战斗设定字段。")
        old_kit = record[canon_field].get("skillkit_v2")
        return {
            "character_id": character_id,
            "source_fingerprint": actual_fingerprint,
            "target_section": canon_field,
            "previous_v2_kit": old_kit,
            "proposed_v2_kit": kit.model_dump(mode="json"),
            "writeback_confirmation": "CONFIRM_COMBAT_SKILLKIT_V2_CANON_WRITEBACK",
        }

    def writeback(
        self,
        character_id: str,
        kit_payload: dict[str, Any],
        *,
        expected_fingerprint: str,
        confirmation: str,
    ) -> CombatWorldCharacter:
        if confirmation != "CONFIRM_COMBAT_SKILLKIT_V2_CANON_WRITEBACK":
            raise CombatWorldError("必须通过明确确认操作才能写入正式世界观。")
        if not self._write_enabled:
            raise CombatWorldError("正式世界观写入仅对显式配置的本地数据根开放。")
        preview = self.preview_writeback(
            character_id, kit_payload, expected_fingerprint=expected_fingerprint
        )
        record, raw, profile_key, _profile = self._record(character_id)
        if _sha256(raw) != expected_fingerprint:
            raise CombatWorldError("世界观角色资料在写入前发生变化，未执行保存。")
        original = copy.deepcopy(record)
        serialized = _replace_skillkit_yaml_block(
            raw.decode("utf-8"),
            character_id,
            profile_key,
            preview["proposed_v2_kit"],
        )
        updated_document = yaml.safe_load(serialized)
        updated_record = self._find_record(updated_document, character_id)
        if not isinstance(updated_record, dict):
            raise CombatWorldError("世界观文件序列化校验失败，未执行保存。")
        persisted_kit = updated_record[profile_key].get("skillkit_v2")
        if persisted_kit != preview["proposed_v2_kit"]:
            raise CombatWorldError("世界观保存预检失败，未执行保存。")
        # All source values except the one explicit skillkit_v2 field must survive.
        before_without_kit = copy.deepcopy(original)
        before_without_kit[profile_key].pop("skillkit_v2", None)
        after_without_kit = copy.deepcopy(updated_record)
        after_without_kit[profile_key].pop("skillkit_v2", None)
        if after_without_kit != before_without_kit:
            raise CombatWorldError("非战斗角色资料无法完整保留，已取消写入。")
        path = self._path_for_id(character_id)
        _atomic_write(path, serialized.encode("utf-8"), expected_original=raw)
        return self.get_character(character_id)

    def write_creative_design(
        self,
        character_id: str,
        creative_design_payload: dict[str, Any],
        *,
        expected_fingerprint: str,
        confirmation: str,
    ) -> tuple[CombatWorldCharacter, dict[str, Any]]:
        """Atomically persist a human-finalized creative combat design under combat.creative_design.

        Explicitly separate from Runtime-verified ``combat.skillkit_v2``: never modifies
        ``skillkit_v2`` or any non-combat Canon field, and always marks Runtime status
        honestly as unverified.
        """
        if confirmation != "CONFIRM_COMBAT_CREATIVE_DESIGN_CANON_WRITEBACK":
            raise CombatWorldError("必须通过明确确认操作才能将策划定稿写入正式世界观。")
        if not self._write_enabled:
            raise CombatWorldError("正式世界观写入仅对显式配置的本地数据根开放。")
        record, raw, profile_key, _profile = self._record(character_id)
        if _sha256(raw) != expected_fingerprint:
            raise CombatWorldError("世界观角色资料在写入前发生变化，未执行保存。")
        original = copy.deepcopy(record)
        serialized = _replace_combat_yaml_field(
            raw.decode("utf-8"),
            character_id,
            profile_key,
            "creative_design",
            creative_design_payload,
        )
        updated_document = yaml.safe_load(serialized)
        updated_record = self._find_record(updated_document, character_id)
        if not isinstance(updated_record, dict):
            raise CombatWorldError("世界观文件序列化校验失败，未执行保存。")
        persisted = updated_record[profile_key].get("creative_design")
        if persisted != creative_design_payload:
            raise CombatWorldError("策划定稿保存预检失败，未执行保存。")
        before_without_design = copy.deepcopy(original)
        before_without_design[profile_key].pop("creative_design", None)
        after_without_design = copy.deepcopy(updated_record)
        after_without_design[profile_key].pop("creative_design", None)
        if after_without_design != before_without_design:
            raise CombatWorldError("非策划定稿角色资料无法完整保留，已取消写入。")
        path = self._path_for_id(character_id)
        _atomic_write(path, serialized.encode("utf-8"), expected_original=raw)
        return self.get_character(character_id), copy.deepcopy(updated_record)

    def write_authoring_design(
        self,
        character_id: str,
        kit_payload: dict[str, Any],
        *,
        expected_fingerprint: str,
    ) -> CombatWorldCharacter:
        """Reject the retired authoring-to-Canon write path explicitly."""

        raise CombatWorldError(
            "创作定稿只保存在 Authoring Draft；只有 Runtime 验证通过的 SkillKit 才能写回 Canon。"
        )

    def _record(self, character_id: str) -> tuple[dict[str, Any], bytes, str, dict[str, Any]]:
        path = self._path_for_id(character_id)
        try:
            raw = path.read_bytes()
        except OSError as error:
            raise CombatWorldError("无法读取本地世界观角色资料。") from error
        try:
            document = yaml.safe_load(raw.decode("utf-8"))
        except (UnicodeDecodeError, yaml.YAMLError) as error:
            raise CombatWorldError("本地世界观角色资料无法解析。") from error
        record = self._find_record(document, character_id)
        if not isinstance(record, dict):
            raise CombatWorldError("未找到该角色或其资料结构无效。")
        profile_key = "combat_profile" if isinstance(record.get("combat_profile"), dict) else "combat"
        profile = record.get(profile_key)
        if not isinstance(profile, dict):
            raise CombatWorldError("该角色没有可用的战斗设定。")
        return record, raw, profile_key, profile

    def _load_document_for_id(self, character_id: str) -> dict[str, Any]:
        document = self._load_file(_PROTAGONIST_RECORD if character_id == _PLAYER_CHARACTER_ID else _CHARACTER_REGISTRY)
        if not isinstance(document, dict):
            raise CombatWorldError("本地世界观文件根节点必须是对象。")
        return document

    def _load_file(self, relative_path: Path) -> Any:
        document, _raw = self._read_yaml_resource(relative_path)
        return document

    def _read_yaml_resource(self, relative_path: Path) -> tuple[Any, bytes]:
        path = self._safe_path(relative_path)
        try:
            raw = path.read_bytes()
        except OSError as error:
            raise CombatWorldError("无法读取本地世界观角色资料。") from error
        try:
            document = yaml.safe_load(raw.decode("utf-8"))
        except (UnicodeDecodeError, yaml.YAMLError) as error:
            raise CombatWorldError("本地世界观角色资料无法解析。") from error
        return document, raw

    def _path_for_id(self, character_id: str) -> Path:
        if character_id == _PLAYER_CHARACTER_ID:
            return self._safe_path(_PROTAGONIST_RECORD)
        registry = self._load_file(_CHARACTER_REGISTRY)
        entries = registry.get("characters") if isinstance(registry, dict) else None
        if isinstance(entries, list) and any(
            isinstance(item, dict) and item.get("id") == character_id for item in entries
        ):
            return self._safe_path(_CHARACTER_REGISTRY)
        raise CombatWorldError("未找到该角色或其资料不在允许读取的角色 Registry 中。")

    def _safe_path(self, relative_path: Path) -> Path:
        if relative_path not in {_CHARACTER_REGISTRY, _PROTAGONIST_RECORD}:
            raise CombatWorldError("不允许访问此世界观资源。")
        path = (self._root / relative_path).resolve()
        if self._root not in path.parents or not path.is_file():
            raise CombatWorldError("允许的世界观角色文件不存在。")
        return path

    @staticmethod
    def _find_record(document: Any, character_id: str) -> dict[str, Any] | None:
        if not isinstance(document, dict):
            return None
        if character_id == _PLAYER_CHARACTER_ID:
            return document if document.get("id") == character_id else None
        entries = document.get("characters")
        if not isinstance(entries, list):
            return None
        return next(
            (item for item in entries if isinstance(item, dict) and item.get("id") == character_id),
            None,
        )

    def _kit_from_record(
        self,
        character_id: str,
        record: dict[str, Any],
        fingerprint: str,
        profile_key: str,
        profile: dict[str, Any],
    ) -> CombatSkillKitV2:
        stored = profile.get("skillkit_v2")
        if isinstance(stored, dict):
            payload = dict(stored)
            payload["source_fingerprint"] = fingerprint
            payload["display_name"] = _display_name(record, character_id)
            return CombatSkillKitV2.model_validate(payload)
        return _normalize_native_profile(record, profile, profile_key, character_id, fingerprint)


def _active_creative_design(creative: Any, retired_id: str | None) -> bool:
    if not isinstance(creative, Mapping) or creative.get("status") != "CREATIVE_FINALIZED":
        return False
    design_id = creative.get("design_id")
    return isinstance(design_id, str) and bool(design_id) and design_id != retired_id


def resolve_skill_design(
    kit: Mapping[str, Any], creative: Mapping[str, Any] | None, retired_id: str | None,
) -> SkillDesignProgress:
    """Resolve the effective design for the roster, draft details and Canon consumers."""
    # The roster and all detail views must use the same precedence. Retirement
    # targets one design, so its history can coexist with a published replacement.
    if creative is not None and _active_creative_design(creative, retired_id):
        draft_id = creative.get("source_authoring_draft_id")
        return SkillDesignProgress(
            "CANON_FINALIZED", "CREATIVE", creative["design_id"],
            draft_id if isinstance(draft_id, str) else None, creative.get("source_authoring_revision"),
        )

    source = kit.get("authoring_source")
    legacy = kit.get("authoring_design")
    design = source or legacy
    if retired_id and isinstance(design, Mapping) and design.get("design_id") == retired_id:
        return SkillDesignProgress("REDESIGN_REQUIRED")
    if isinstance(legacy, Mapping) and not source and legacy.get("status") == "CANON_FINALIZED":
        return SkillDesignProgress(
            "CANON_FINALIZED", "LEGACY", legacy["design_id"],
            legacy.get("source_authoring_draft_id"), legacy.get("source_authoring_revision"),
        )
    metadata = kit.get("validation_metadata")
    if isinstance(metadata, Mapping) and metadata.get("review_state") == "VALIDATED":
        if isinstance(source, Mapping):
            return SkillDesignProgress(
                "CANON_FINALIZED", "RUNTIME", source.get("design_id"),
                source.get("authoring_draft_id"), source.get("authoring_draft_revision"),
            )
        return SkillDesignProgress("CANON_FINALIZED")
    return SkillDesignProgress("REDESIGN_REQUIRED" if retired_id else "NOT_FINALIZED")


def _normalize_native_profile(
    record: dict[str, Any],
    profile: dict[str, Any],
    profile_key: str,
    character_id: str,
    fingerprint: str,
) -> CombatSkillKitV2:
    source_skills = profile.get("skills") if isinstance(profile.get("skills"), dict) else {}
    progression = profile.get("progression") if isinstance(profile.get("progression"), dict) else {}
    native_slots = {
        "basic_attack": "normal_attack",
        "passive": "passive",
        "e": "e",
        "q": "q",
        "support": "support",
        "r": "r",
    }
    skills: dict[str, CombatSkillV2] = {}
    level_table = progression.get("damage_multiplier_percent_atk_by_effective_level", {})
    bonus_level_table = progression.get("damage_bonus_percent_by_effective_level", {})
    base_levels = progression.get("upgradeable_skill_base_levels", {})
    if not isinstance(level_table, dict):
        level_table = {}
    if not isinstance(bonus_level_table, dict):
        bonus_level_table = {}
    for slot, native_slot in native_slots.items():
        native = source_skills.get(native_slot)
        if not isinstance(native, dict):
            skills[slot] = CombatSkillV2(status="NO_SKILL" if slot == "r" else "UNRESOLVED")
            continue
        if slot == "r" and native.get("configured") is False:
            skills[slot] = CombatSkillV2(status="NO_SKILL")
            continue
        level_scaling: dict[str, list[float]] = {}
        multiplier_key = native.get("multiplier_key")
        candidate_keys = _native_multiplier_keys(slot, native, level_table, multiplier_key)
        for key in candidate_keys:
            values = _level_values(level_table, key)
            if values:
                level_scaling[key] = values
        mode_bonus_keys = _native_mode_bonus_keys(slot, native, bonus_level_table)
        for key in mode_bonus_keys:
            values = _level_values(bonus_level_table, key)
            if values:
                level_scaling[key] = values
        mode_sources = {
            key: value for key, value in native.items()
            if key in {"tap", "hold"} and isinstance(value, dict)
        }
        modes = {
            key: {
                "name": str(value.get("name") or key),
                "description": _human_summary(value),
                "source_details": copy.deepcopy(value),
            }
            for key, value in mode_sources.items()
        }
        name = native.get("name") if isinstance(native.get("name"), str) else None
        if not name:
            skills[slot] = CombatSkillV2(status="UNRESOLVED", source_details=copy.deepcopy(native))
            continue
        skills[slot] = CombatSkillV2(
            status="DEFINED",
            name=name,
            description=_human_summary(native),
            input_type=_input_type(slot, native),
            conditions=[],
            target=_target_summary(native),
            effects=_native_effects(character_id, slot, native, candidate_keys),
            resource_rules=_native_resource_rules(profile, slot, native, character_id),
            state_transitions=_native_state_transitions(profile, slot, native),
            cooldown_seconds=_cooldown_seconds(native),
            charges=_charge_count(native),
            modes=modes,
            level_scaling=level_scaling,
            base_level=(
                int(base_levels.get("normal_attack" if slot == "basic_attack" else slot, 1))
                if isinstance(base_levels, dict)
                and isinstance(base_levels.get("normal_attack" if slot == "basic_attack" else slot, 1), int)
                and not isinstance(base_levels.get("normal_attack" if slot == "basic_attack" else slot, 1), bool)
                else 1
            ),
            source_details=copy.deepcopy(native),
        )
    default_name = _display_name(record, character_id)
    identity = _identity(profile, profile_key)
    return CombatSkillKitV2(
        character_id=character_id,
        display_name=default_name,
        design_version=str(profile.get("versions", {}).get("combat", "source-native"))
        if isinstance(profile.get("versions"), dict) else "source-native",
        source_world="local_canon",
        source_fingerprint=fingerprint,
        combat_identity=identity,
        skills=skills,
        resources=[],
        states=[],
        triggers=[],
        timelines=[],
        level_scaling=copy.deepcopy(progression),
        constellations=copy.deepcopy(profile.get("constellations", []))
        if isinstance(profile.get("constellations"), list) else [],
        team_synergy=_team_synergy(profile),
        validation_metadata={
            "review_state": "REVIEW_REQUIRED",
            "source_field": profile_key,
            "source_details_preserved": True,
            "findings": [],
        },
    )


def _parse_level_scale(raw_scale: Any) -> tuple[Decimal, ...]:
    if not isinstance(raw_scale, dict):
        raise CombatWorldError("正式角色的标准成长曲线格式无效。")
    levels: dict[int, Decimal] = {}
    try:
        for raw_level, raw_factor in raw_scale.items():
            if isinstance(raw_level, bool):
                raise CombatWorldError("正式角色的标准成长曲线等级无效。")
            level = int(raw_level)
            if str(raw_level) not in {str(level), f"{level}.0"}:
                raise CombatWorldError("正式角色的标准成长曲线等级无效。")
            if level in levels or not 1 <= level <= 15:
                raise CombatWorldError("正式角色的标准成长曲线等级重复或越界。")
            if isinstance(raw_factor, bool) or not isinstance(raw_factor, (int, float, str, Decimal)):
                raise CombatWorldError("正式角色的标准成长系数类型无效。")
            factor = Decimal(str(raw_factor))
            if not factor.is_finite() or factor <= 0:
                raise CombatWorldError("正式角色的标准成长系数必须是有限正数。")
            levels[level] = factor
    except (InvalidOperation, TypeError, ValueError) as error:
        if isinstance(error, CombatWorldError):
            raise
        raise CombatWorldError("正式角色的标准成长曲线无法解析。") from None
    if set(levels) != set(range(1, 16)) or levels.get(1) != Decimal("1"):
        raise CombatWorldError("正式角色的标准成长曲线必须包含等级 1–15，且等级 1 系数为 1。")
    return tuple(levels[level] for level in range(1, 16))


def _identity(profile: dict[str, Any], profile_key: str):
    from character_intelligence.combat_skillkit_v2 import CombatIdentityV2

    raw_element = profile.get("element")
    element = raw_element if isinstance(raw_element, str) else "unresolved"
    raw_profession = profile.get("profession_mechanic")
    if not isinstance(raw_profession, str):
        raw_profession = profile.get("profession_mechanic_name")
    if not isinstance(raw_profession, str):
        direction = str(profile.get("mechanic_direction", ""))
        raw_profession = "coordinator" if "协击" in direction else "unresolved"
    profession = _profession_id(raw_profession)
    raw_role = profile.get("combat_role", profile.get("role"))
    team_role = str(raw_role) if isinstance(raw_role, str) and raw_role else "unresolved"
    creative_design = profile.get("creative_design")
    creative_identity = (
        creative_design.get("combat_identity")
        if _active_creative_design(creative_design, profile.get("retired_skill_design_id"))
        else None
    )
    if isinstance(creative_identity, dict):
        if element == "unresolved" and isinstance(creative_identity.get("element"), str) and creative_identity["element"]:
            element = creative_identity["element"]
        if profession == "unresolved" and isinstance(creative_identity.get("combat_profession"), str) and creative_identity["combat_profession"]:
            profession = _profession_id(creative_identity["combat_profession"])
        if team_role == "unresolved" and isinstance(creative_identity.get("team_role"), str) and creative_identity["team_role"]:
            team_role = creative_identity["team_role"]
    return CombatIdentityV2(
        element=element,
        combat_profession=profession,
        team_role=team_role,
    )


def _profession_id(value: str) -> str:
    if value in _FORMAL_PROFESSIONS:
        return value
    for key, label in {
        "assault": "强袭",
        "breaker": "破势",
        "catalyst": "触媒",
        "coordinator": "协击",
        "amplifier": "增幅",
        "guard": "防护",
    }.items():
        if label in value:
            return key
    return "unresolved"


def _display_name(record: dict[str, Any], character_id: str) -> str:
    name = record.get("name")
    if isinstance(name, dict) and isinstance(name.get("display_name"), str):
        return name["display_name"]
    # Player-defined identities store alternate defaults in the data source,
    # so the adapter must not embed a particular world's protagonist names.
    identity = record.get("identity")
    defaults = identity.get("default_names") if isinstance(identity, dict) else None
    if isinstance(defaults, dict):
        names = [
            defaults[key]
            for key in ("male", "female")
            if isinstance(defaults.get(key), str) and defaults[key]
        ]
        if names:
            return "／".join(names)
    return character_id


def _character_context(record: dict[str, Any]) -> dict[str, Any]:
    fields = (
        "summary",
        "identity",
        "basic_profile",
        "personality",
        "life",
        "ability",
        "weapon_design",
        "gameplay",
        "social_identity",
        "narrative",
        "relationships",
        "interests",
        "speech_style",
        "communication_style",
        "emotional_expression",
        "aesthetic",
        "canon_constraints",
        "character_hook",
        "agent_profile",
        "motivation",
        "history",
        "official_contact",
        "office_entry",
    )
    context = {key: copy.deepcopy(record[key]) for key in fields if key in record}
    combat = record.get("combat")
    if isinstance(combat, dict):
        combat_context = {
            key: copy.deepcopy(combat[key])
            for key in ("combat_participation_reason", "tentative_role", "notes")
            if key in combat
        }
        if any(_has_profile_value(value) for value in combat_context.values()):
            context["combat_context"] = combat_context
    return context


def _unique_profile_heading_candidates(
    character_id: str,
    record: dict[str, Any],
    registry: Any,
    protagonist: Any,
) -> list[str]:
    """Use only an exact current name or alias that maps to one stable ID."""

    records = registry.get("characters", []) if isinstance(registry, dict) else []
    if not isinstance(records, list):
        records = []
    if isinstance(protagonist, dict) and protagonist.get("id") == _PLAYER_CHARACTER_ID:
        records = [*records, protagonist]

    title_owners: dict[str, set[str]] = {}
    for candidate in records:
        if not isinstance(candidate, dict) or not isinstance(candidate.get("id"), str):
            continue
        candidate_id = candidate["id"]
        name = candidate.get("name")
        if not isinstance(name, dict):
            continue
        titles = [name.get("display_name")]
        aliases = name.get("aliases")
        if isinstance(aliases, list):
            titles.extend(aliases)
        for title in titles:
            if isinstance(title, str) and title.strip():
                normalized = _normalize_profile_title(title)
                title_owners.setdefault(normalized, set()).add(candidate_id)

    name = record.get("name")
    if not isinstance(name, dict):
        return []
    candidates = [name.get("display_name")]
    aliases = name.get("aliases")
    if isinstance(aliases, list):
        candidates.extend(aliases)

    unique: list[str] = []
    seen: set[str] = set()
    for title in candidates:
        if not isinstance(title, str) or not title.strip():
            continue
        normalized = _normalize_profile_title(title)
        if title_owners.get(normalized) != {character_id} or normalized in seen:
            continue
        seen.add(normalized)
        unique.append(title)
    return unique


def _normalize_profile_title(value: str) -> str:
    return " ".join(value.split()).casefold()


def _has_profile_value(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, dict):
        return any(_has_profile_value(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_has_profile_value(item) for item in value)
    return value is not None


def _human_summary(value: Any) -> str:
    if isinstance(value, str):
        return value
    found: list[str] = []

    def visit(item: Any) -> None:
        if isinstance(item, str):
            found.append(item)
        elif isinstance(item, dict):
            for child in item.values():
                visit(child)
        elif isinstance(item, list):
            for child in item:
                visit(child)

    visit(value)
    return "；".join(dict.fromkeys(found))[:800]


def _input_type(slot: str, native: dict[str, Any]) -> str:
    if "tap" in native or "hold" in native:
        return "tap_or_hold"
    if slot == "basic_attack":
        return "basic"
    if slot == "support":
        return "support_switch"
    if slot == "passive":
        return "passive"
    return "skill"


def _target_summary(native: dict[str, Any]) -> dict[str, Any] | None:
    for key in ("target_mark", "valid_targets", "target", "full_axis_target"):
        if key in native:
            return {"source_field": key, "source_value": copy.deepcopy(native[key])}
    return None


def _native_multiplier_keys(
    slot: str,
    native: dict[str, Any],
    level_table: dict[Any, Any],
    multiplier_key: Any,
) -> list[str]:
    keys: list[str] = []
    first_level = level_table.get(1, level_table.get("1", {}))
    if isinstance(multiplier_key, str):
        keys.append(multiplier_key)
    if slot == "basic_attack":
        hits = native.get("hits")
        if isinstance(hits, list):
            keys.extend(
                item["multiplier_key"]
                for item in hits
                if isinstance(item, dict) and isinstance(item.get("multiplier_key"), str)
            )
    if slot == "q" and isinstance(first_level, dict):
        keys.extend(key for key in first_level if key.startswith("passive_") or key == "c6_followup")
    afterglow = native.get("afterglow")
    if isinstance(afterglow, dict) and isinstance(afterglow.get("multiplier_key"), str):
        keys.append(afterglow["multiplier_key"])
    if slot == "passive" and isinstance(first_level, dict):
        keys.extend(
            key for key in first_level
            if key.startswith("passive_")
        )
    return list(dict.fromkeys(key for key in keys if _level_key_exists(level_table, key)))


def _native_mode_bonus_keys(
    slot: str,
    native: dict[str, Any],
    bonus_level_table: dict[Any, Any],
) -> list[str]:
    """Keep axis damage bonuses on their own level curves, separate from ATK damage."""

    if slot != "q":
        return []
    keys: list[str] = []
    for mode_name in ("tap", "hold"):
        mode = native.get(mode_name)
        if not isinstance(mode, dict):
            continue
        for field in ("first_beat_damage_bonus_key", "second_beat_damage_bonus_key"):
            key = mode.get(field)
            if isinstance(key, str):
                keys.append(key)
    first_level = bonus_level_table.get(1, bonus_level_table.get("1", {}))
    settlement = native.get("bonus_settlement")
    if (
        isinstance(first_level, dict)
        and "crystallize_harmony" in first_level
        and isinstance(settlement, str)
        and "晶裂合拍" in settlement
    ):
        keys.append("crystallize_harmony")
    return list(dict.fromkeys(key for key in keys if _level_key_exists(bonus_level_table, key)))


def _level_values(level_table: dict[Any, Any], key: str) -> list[float]:
    values: list[float] = []
    for level in range(1, 16):
        row = level_table.get(level, level_table.get(str(level), {}))
        value = row.get(key) if isinstance(row, dict) else None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return []
        values.append(float(value))
    return values


def _level_key_exists(level_table: dict[Any, Any], key: str) -> bool:
    first_level = level_table.get(1, level_table.get("1", {}))
    return isinstance(first_level, dict) and key in first_level


def _native_effects(
    character_id: str,
    slot: str,
    native: dict[str, Any],
    multiplier_keys: list[str],
) -> list[dict[str, Any]]:
    skill_id = str(native.get("id") or slot)
    effects = [
        {
            "effect_id": f"{skill_id}-{key}",
            "event": _multiplier_event(slot, key),
            "operation": "deal_damage",
            "target": "event_target",
            "unit": "ATK_PERCENT",
            "source": {
                "owner_actor_id": character_id,
                "source_skill_id": skill_id,
            },
            "once_per_action": key.startswith("passive_") or key == "c6_followup",
            "details": {"multiplier_key": key, "origin": "canon_source"},
        }
        for key in multiplier_keys if not key.startswith("q_afterglow")
    ]
    afterglow = native.get("afterglow")
    if isinstance(afterglow, dict) and isinstance(afterglow.get("multiplier_key"), str):
        effects.append(
            {
                "effect_id": f"{skill_id}-afterglow",
                "event": "next_actor_legal_direct_hit",
                "operation": "deal_damage",
                "target": "event_target",
                "unit": "ATK_PERCENT",
                "source": {
                    "owner_actor_id": character_id,
                    "source_skill_id": skill_id,
                },
                "once_per_action": True,
                "details": {
                    "multiplier_key": afterglow["multiplier_key"],
                    "maximum_followups": afterglow.get("maximum_followups"),
                    "duration_seconds": afterglow.get("duration_seconds"),
                    "no_recursive_followup": afterglow.get("no_recursive_followup"),
                    "origin": "canon_source",
                },
            }
        )
    return effects


def _multiplier_event(slot: str, key: str) -> str:
    if slot == "support":
        return "legal_support_switch"
    if key.startswith("q_afterglow"):
        return "next_actor_legal_direct_hit"
    if key.startswith("passive_"):
        return "state_consumed"
    if key == "c6_followup":
        return "axis_second_beat_after_legal_reaction"
    return "direct_hit"


def _native_resource_rules(
    profile: dict[str, Any],
    slot: str,
    native: dict[str, Any],
    character_id: str,
) -> list[dict[str, Any]]:
    meter = profile.get("support_meter")
    if not isinstance(meter, dict):
        return []
    if slot == "basic_attack":
        amount = meter.get("normal_attack_per_legal_direct_action")
    elif slot == "e":
        amount = meter.get("e_legal_direct_hit")
    elif slot == "q":
        amount = meter.get("q_legal_direct_hit")
    else:
        amount = None
    rules: list[dict[str, Any]] = []
    if isinstance(amount, (int, float)) and not isinstance(amount, bool) and amount > 0:
        rules.append(
            {
                "resource_id": "support_meter",
                "operation": "gain",
                "amount": amount,
                "event": "direct_hit",
                "once_per_action": True,
                "source_owner_id": character_id,
                "source_skill_id": native.get("id"),
            }
        )
    if slot == "e":
        bonus = meter.get("e_consuming_seam_bonus")
        if isinstance(bonus, (int, float)) and not isinstance(bonus, bool) and bonus > 0:
            rules.append(
                {
                    "resource_id": "support_meter",
                    "operation": "gain_if_state_consumed",
                    "amount": bonus,
                    "state_id": "seam",
                    "event": "direct_hit",
                    "once_per_action": True,
                    "source_owner_id": character_id,
                    "source_skill_id": native.get("id"),
                }
            )
    return rules


def _native_state_transitions(
    profile: dict[str, Any],
    slot: str,
    native: dict[str, Any],
) -> list[dict[str, Any]]:
    transitions: list[dict[str, Any]] = []
    passive = profile.get("skills", {}).get("passive", {})
    if isinstance(passive, dict) and passive.get("status_name") == "衔接":
        if slot == "e":
            transitions.append(
                {
                    "state_id": "seam",
                    "display_name": passive["status_name"],
                    "operation": "consume_then_refresh",
                    "event": "direct_hit",
                    "duration_seconds": passive.get("status_duration_seconds"),
                    "maximum_consumptions": 1,
                    "source_details": {
                        "next_e": passive.get("next_e"),
                        "one_status_one_consumption": passive.get("one_status_one_consumption"),
                    },
                }
            )
        if slot == "q":
            transitions.append(
                {
                    "state_id": "seam",
                    "operation": "consume_on_direct_hit",
                    "event": "direct_hit",
                    "derived_effect": "passive_q_followup",
                    "source_details": {
                        "next_q": passive.get("next_q"),
                        "one_status_one_consumption": passive.get("one_status_one_consumption"),
                    },
                }
            )
    mark = native.get("target_mark")
    if isinstance(mark, dict) and mark.get("created_only_after_legal_direct_hit") is True:
        transitions.append(
            {
                "state_id": "marked_target",
                "display_name": mark.get("name"),
                "operation": "create_after_legal_hit",
                "event": "direct_hit",
                "duration_seconds": mark.get("duration_seconds"),
                "maximum_targets": mark.get("maximum_marked_targets"),
            }
        )
    afterglow = native.get("afterglow")
    if isinstance(afterglow, dict):
        transitions.append(
            {
                "state_id": "afterglow",
                "operation": "create_after_direct_hit",
                "event": "direct_hit",
                "duration_seconds": afterglow.get("duration_seconds"),
                "maximum_consumptions": afterglow.get("maximum_followups"),
                "trigger_event": "next_actor_legal_direct_hit",
                "no_recursive_followup": afterglow.get("no_recursive_followup") is True,
            }
        )
    if slot == "q" and native.get("valid_e_mark_converts_to_full_axis") is True:
        transitions.append(
            {
                "state_id": "axis",
                "operation": "create_if_marked_target_exists",
                "event": "skill_release",
                "target_selector": native.get("full_axis_target"),
                "modes": {
                    name: copy.deepcopy(value)
                    for name, value in native.items()
                    if name in {"tap", "hold"} and isinstance(value, dict)
                },
                "first_beat": copy.deepcopy(native.get("first_beat")),
                "second_beat": copy.deepcopy(native.get("second_beat")),
                "consumption": copy.deepcopy(native.get("consumption")),
                "bonus_settlement": native.get("bonus_settlement"),
            }
        )
    if slot == "support" and native.get("requires_explicit_support_switch") is True:
        transitions.append(
            {
                "state_id": "support_entry",
                "operation": "execute_only_on_legal_support_switch",
                "event": "legal_support_switch",
                "ordinary_switch_auto_cast": native.get("ordinary_switch_auto_cast") is True,
                "source_skill_id": native.get("id"),
            }
        )
    return transitions


def _team_synergy(profile: dict[str, Any]) -> dict[str, Any]:
    return {
        "preferred_team": copy.deepcopy(profile.get("preferred_team")),
        "core_loop": copy.deepcopy(profile.get("core_loop")),
        "standard_rotation": copy.deepcopy(profile.get("standard_rotation")),
        "specialty": copy.deepcopy(profile.get("specialty")),
        "support_meter": copy.deepcopy(profile.get("support_meter")),
    }


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _integer(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return None
    return value


def _cooldown_seconds(native: dict[str, Any]) -> float | None:
    cooldown = _number(native.get("cooldown_seconds"))
    if cooldown is not None:
        return cooldown
    charges = native.get("charges")
    if isinstance(charges, dict):
        return _number(charges.get("recovery_seconds_per_charge"))
    return None


def _charge_count(native: dict[str, Any]) -> int | None:
    charges = native.get("charges")
    if isinstance(charges, dict):
        return _integer(charges.get("maximum"))
    return _integer(charges)


def _validate_writeback_kit(
    character_id: str,
    payload: dict[str, Any],
    actual_fingerprint: str,
) -> CombatSkillKitV2:
    try:
        kit = CombatSkillKitV2.model_validate(payload)
    except Exception as error:
        raise CombatWorldError("战斗技能组结构校验失败，未写入世界观。") from error
    if kit.character_id != character_id or kit.source_fingerprint != actual_fingerprint:
        raise CombatWorldError("角色 ID 或世界观版本不匹配，未写入世界观。")
    if kit.validation_metadata.get("review_state") != "VALIDATED":
        raise CombatWorldError("战斗技能组尚未通过人工审核与正式检查。")
    if any(kit.skills[slot].status != "DEFINED" for slot in ALL_SKILL_SLOTS if slot != "r"):
        raise CombatWorldError("必需技能尚未全部完成。")
    if kit.skills["r"].status not in {"DEFINED", "NO_SKILL"}:
        raise CombatWorldError("R 技能尚未明确为已设计或 NO_SKILL。")
    findings = kit.validation_metadata.get("findings", [])
    if not isinstance(findings, list) or any(
        isinstance(item, dict) and item.get("blocking") is True for item in findings
    ):
        raise CombatWorldError("战斗技能组仍有阻断问题。")
    return kit


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _atomic_write(
    path: Path,
    payload: bytes,
    *,
    expected_original: bytes,
) -> None:
    try:
        atomic_write_canon_resource(
            path,
            payload,
            expected_original=expected_original,
        )
    except CanonResourceWriteConflictError as error:
        raise CombatWorldError(
            "世界观角色资料在保存时发生变化，未覆盖新的 Canon 内容。"
        ) from error
    except OSError as error:
        raise CombatWorldError("无法安全保存世界观角色资料。") from error


def _replace_skillkit_yaml_block(
    source: str,
    character_id: str,
    profile_key: str,
    kit_payload: dict[str, Any],
) -> str:
    """Change only the allowlisted nested skillkit_v2 field, preserving surrounding YAML."""
    return _replace_combat_yaml_field(
        source, character_id, profile_key, "skillkit_v2", kit_payload,
    )


def _replace_combat_yaml_field(
    source: str,
    character_id: str,
    profile_key: str,
    field_name: str,
    field_payload: dict[str, Any],
) -> str:
    """Change only one allowlisted nested combat field, preserving surrounding YAML."""

    try:
        root_node = yaml.compose(source)
    except yaml.YAMLError as error:
        raise CombatWorldError("本地世界观角色资料无法解析。") from error
    if not isinstance(root_node, MappingNode):
        raise CombatWorldError("本地世界观文件根节点必须是对象。")
    record_node = _find_character_node(root_node, character_id)
    profile_node = _node_mapping_value(record_node, profile_key)
    if not isinstance(profile_node, MappingNode):
        raise CombatWorldError("战斗设定字段结构错误，未执行写入。")

    lines = source.splitlines(keepends=True)
    field_pair = next(
        (
            (key_node, value_node)
            for key_node, value_node in profile_node.value
            if isinstance(key_node, ScalarNode) and key_node.value == field_name
        ),
        None,
    )
    block = yaml.safe_dump(
        {field_name: field_payload},
        allow_unicode=True,
        sort_keys=False,
        width=120,
    )
    if field_pair is not None:
        key_node, value_node = field_pair
        start_line = key_node.start_mark.line
        next_lines = [
            key.start_mark.line
            for key, _value in profile_node.value
            if key.start_mark.line > key_node.start_mark.line
        ]
        end_line = min(next_lines) if next_lines else profile_node.end_mark.line
        indent = _line_indent(lines[start_line])
        replacement = _indent_block(block, indent)
        lines[start_line:end_line] = [replacement]
    else:
        if not profile_node.value:
            raise CombatWorldError("空的战斗设定结构无法安全扩展。")
        first_key = profile_node.value[0][0]
        indent = _line_indent(lines[first_key.start_mark.line])
        insertion_line = profile_node.end_mark.line
        if insertion_line < len(lines) and lines[insertion_line].strip():
            replacement = _indent_block(block, indent)
            lines.insert(insertion_line, replacement)
        else:
            if lines and not lines[-1].endswith(("\n", "\r")):
                lines[-1] += "\n"
            lines.append(_indent_block(block, indent))
    return "".join(lines)


def _find_character_node(root: MappingNode, character_id: str) -> MappingNode:
    if character_id == _PLAYER_CHARACTER_ID:
        candidate = _node_mapping_value(root, "id")
        if isinstance(candidate, ScalarNode) and candidate.value == character_id:
            return root
    characters = _node_mapping_value(root, "characters")
    if isinstance(characters, SequenceNode):
        for item in characters.value:
            if not isinstance(item, MappingNode):
                continue
            identifier = _node_mapping_value(item, "id")
            if isinstance(identifier, ScalarNode) and identifier.value == character_id:
                return item
    raise CombatWorldError("未找到允许修改的角色记录。")


def _node_mapping_value(node: MappingNode, key: str):
    for key_node, value_node in node.value:
        if isinstance(key_node, ScalarNode) and key_node.value == key:
            return value_node
    return None


def _line_indent(line: str) -> str:
    return line[: len(line) - len(line.lstrip(" "))]


def _indent_block(block: str, indent: str) -> str:
    return "".join(f"{indent}{line}" if line.strip() else line for line in block.splitlines(keepends=True))


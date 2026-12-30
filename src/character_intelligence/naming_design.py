"""Bounded naming proposal, ownership, hard validation, and quality observations."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from enum import Enum
from typing import Any

from .taste_guard import evaluate_character_name_taste


class NamingDesignError(ValueError):
    """Raised when a Planner naming proposal cannot be used safely."""

    def __init__(
        self,
        message: str,
        *,
        reason_code: str = "naming_contract_invalid",
        field_path: str = "character_naming",
        validation_rule_id: str = "NAMING.CONTRACT",
        missing_fields: Sequence[str] | None = None,
        extra_fields: Sequence[str] | None = None,
    ) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.field_path = field_path
        self.validation_rule_id = validation_rule_id
        self.missing_fields = tuple(missing_fields) if missing_fields is not None else None
        self.extra_fields = tuple(extra_fields) if extra_fields is not None else None


class NamingIntent(str, Enum):
    """Creative responsibility, independent of identity/Canon authority."""

    NEW = "NEW"
    REDESIGN = "REDESIGN"
    POLISH = "POLISH"


def naming_generation_guidance(intent: NamingIntent) -> str:
    """Shared creative contract; domain-specific identity/structure rules still apply."""
    common = (
        "提供 3–5 个真正不同的命名构思，每个简述表达角度及人物/效果依据；"
        "不是换词、调序或沿用同一句式。可用生活细节、隐喻、叙事、文学、幽默等，"
        "但不强制类别、字数、语言或文化来源。保留人物与设计关联，不必逐字解释机制。"
        "用户拒绝的候选不得再次提供。"
    )
    instructions = {
        NamingIntent.NEW: "新名称生成：没有原名，从实际创作上下文提出独立候选。",
        NamingIntent.REDESIGN: "重新设计名称，不是润色：换用新的表达角度，不重复原名、机械重排、添加修饰或表面同义改写。原名只供比较和排除锚定，不是正面模仿样本。",
        NamingIntent.POLISH: "名称润色：仅因用户明确要求保留原意象或风格，才允许接近原名；说明保留与改善之处。",
    }
    return instructions[NamingIntent(intent)] + common


def naming_candidate_diagnostics(
    name: str,
    *,
    intent: NamingIntent = NamingIntent.NEW,
    original_name: str = "",
    rejected_names: Sequence[str] = (),
    other_names: Sequence[str] = (),
    field_path: str = "name",
) -> list[dict[str, str]]:
    """Reject demonstrable edits only; lexical similarity cannot prove a creative idea.

    Character identity and combat separator rules remain in their domain validators.
    In particular a shared bigram or approximate similarity NEVER becomes a hard error.
    """
    intent = NamingIntent(intent)
    key = _name_key(unicodedata.normalize("NFKC", name))
    original = _name_key(unicodedata.normalize("NFKC", original_name))
    issues: list[dict[str, str]] = []

    def report(severity: str, code: str, message: str) -> None:
        issues.append({"severity": severity, "rule_code": code, "field_path": field_path, "message": message})

    if not key:
        report("HARD_ERROR", "NAME_EMPTY", "名称没有可展示的文字。")
    elif key in {_name_key(unicodedata.normalize("NFKC", item)) for item in rejected_names if item.strip()}:
        report("HARD_ERROR", "NAME_PREVIOUSLY_REJECTED", "该名称已被用户明确拒绝；请提出新构思。")
    elif intent == NamingIntent.REDESIGN and original:
        # Only exact block rotations (both blocks >=2 characters), or reordered
        # explicit words, provide deterministic evidence of mechanical rearrangement.
        original_words = re.findall(r"[^\W_]+", original_name.casefold())
        candidate_words = re.findall(r"[^\W_]+", name.casefold())
        word_reorder = len(original_words) > 1 and Counter(original_words) == Counter(candidate_words)
        block_reorder = any(key == original[index:] + original[:index] for index in range(2, len(original) - 1))
        decorative = ("新", "新版", "全新", "改", "改版", "强化", "加强", "升级", "真", "超", "new", "ex", "v2")
        if key == original:
            report("HARD_ERROR", "NAME_UNCHANGED", "重新设计候选与当前名称完全相同。")
        elif word_reorder or block_reorder:
            report("HARD_ERROR", "NAME_MECHANICAL_REORDER", "候选仅将原名的完整词组机械调序。")
        elif any(key in {affix + original, original + affix} for affix in decorative):
            report("HARD_ERROR", "NAME_DECORATIVE_AFFIX", "候选仅给原名添加版本或强化修饰。")
        elif _names_need_creative_review(key, original):
            report("DESIGN_WARNING", "NAME_CLOSE_TO_ORIGINAL", "与当前名共享词片段或表达形式；可能是浅层改写，也可能是不同构思，请比较命名理由。")
    similar = [item for item in other_names if _names_need_creative_review(key, _name_key(item))]
    if similar:
        report("DESIGN_WARNING", "NAME_POOL_SIMILARITY", "与其他候选或已确定名称共享词片段/形式，请审阅构思差异：" + "、".join(similar[:5]))
    for finding in evaluate_character_name_taste(name, field_path=field_path):
        report("DESIGN_WARNING", finding.rule_id, finding.message)
    return issues


def _names_need_creative_review(left: str, right: str) -> bool:
    """A review signal, deliberately unable to judge synonyms or literary intent."""
    return bool(left and right) and (
        SequenceMatcher(None, left, right).ratio() >= 0.65
        or any(left[index:index + 2] in right for index in range(len(left) - 1))
    )


_RATIONALE_FIELDS = frozenset({
    "identity_rationale", "naming_style", "cultural_inspiration",
    "phonetic_rationale", "character_alignment", "tradeoffs",
})
# Internal-only shape created by the versioned Proposal adapter; it is not a wire schema.
_VALIDATED_NAMING_INPUT_FIELDS = frozenset(
    {"candidates", "selected_candidate_id", "selection_reasons", "rejected_candidates"}
)


class CharacterNamingOwner(str, Enum):
    PLANNER = "PLANNER"
    USER_SPECIFIED = "USER_SPECIFIED"


class CharacterNameKind(str, Enum):
    PERSONAL_NAME = "PERSONAL_NAME"
    ALIAS = "ALIAS"
    CODENAME = "CODENAME"
    HONORIFIC_TITLE = "HONORIFIC_TITLE"
    OCCUPATION_DESCRIPTION = "OCCUPATION_DESCRIPTION"
    PLACEHOLDER = "PLACEHOLDER"


@dataclass(frozen=True)
class NamingCandidateV1:
    """One proposal whose name is the intended player-facing display form."""

    candidate_id: str
    name: str
    identity_kind: CharacterNameKind
    identity_rationale: str
    naming_style: str
    cultural_inspiration: str
    phonetic_rationale: str
    character_alignment: str
    tradeoffs: str

    def __post_init__(self) -> None:
        for field_name in self.__dataclass_fields__:
            if field_name == "identity_kind":
                continue
            path = f"character_naming.candidates[*].{field_name}"
            cleaner = _explanation_text if field_name in _RATIONALE_FIELDS else _required_text
            object.__setattr__(self, field_name, cleaner(getattr(self, field_name), path))
        try:
            object.__setattr__(self, "identity_kind", CharacterNameKind(self.identity_kind))
        except (TypeError, ValueError) as error:
            raise NamingDesignError(
                "candidate identity_kind is unsupported",
                reason_code="naming_identity_kind_invalid",
                field_path="character_naming.candidates[*].identity_kind",
                validation_rule_id="NAMING.IDENTITY_KIND",
            ) from error

    def to_dict(self) -> dict[str, str]:
        return {
            field_name: (
                getattr(self, field_name).value
                if isinstance(getattr(self, field_name), Enum)
                else getattr(self, field_name)
            )
            for field_name in self.__dataclass_fields__
        }


@dataclass(frozen=True)
class NamingCandidateRejectionV1:
    candidate_id: str
    name: str
    reason: str

    def __post_init__(self) -> None:
        for field_name in self.__dataclass_fields__:
            path = f"character_naming.rejected_candidates[*].{field_name}"
            cleaner = _explanation_text if field_name == "reason" else _required_text
            object.__setattr__(self, field_name, cleaner(getattr(self, field_name), path))

    def to_dict(self) -> dict[str, str]:
        return {field_name: getattr(self, field_name) for field_name in self.__dataclass_fields__}


@dataclass(frozen=True)
class NamingQualityObservationV1:
    dimension: str
    status: str
    observation: str

    def to_dict(self) -> dict[str, str]:
        return {
            "dimension": self.dimension,
            "status": self.status,
            "observation": self.observation,
        }


@dataclass(frozen=True)
class CharacterNamingDesignV1:
    """Freeze name authority, not quality approval; observations retain human review."""

    candidates: tuple[NamingCandidateV1, ...]
    selected_name: str
    selected_candidate_id: str
    owner: CharacterNamingOwner
    selection_reasons: tuple[str, ...]
    rejected_candidates: tuple[NamingCandidateRejectionV1, ...]
    hard_validation: str
    quality_observations: tuple[NamingQualityObservationV1, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "candidates", tuple(self.candidates))
        object.__setattr__(self, "rejected_candidates", tuple(self.rejected_candidates))
        object.__setattr__(self, "quality_observations", tuple(self.quality_observations))
        try:
            object.__setattr__(self, "owner", CharacterNamingOwner(self.owner))
        except (TypeError, ValueError) as error:
            raise NamingDesignError(
                "naming owner is unsupported",
                reason_code="naming_owner_invalid",
                field_path="character_naming.owner",
                validation_rule_id="NAMING.OWNER",
            ) from error
        if not 3 <= len(self.candidates) <= 5:
            raise NamingDesignError(
                "naming design must retain three to five valid candidates",
                reason_code="naming_valid_candidate_count_invalid",
                field_path="character_naming.candidates",
                validation_rule_id="NAMING.VALID_CANDIDATE_COUNT",
            )
        for field_name in ("selected_name", "selected_candidate_id"):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), f"character_naming.{field_name}"),
            )
        if self.hard_validation != "PASS":
            raise NamingDesignError(
                "a frozen naming design must pass hard validation",
                reason_code="naming_hard_validation_failed",
                field_path="character_naming.hard_validation",
                validation_rule_id="NAMING.FROZEN_HARD_STATUS",
            )
        object.__setattr__(self, "selection_reasons", _clean_strings(self.selection_reasons))

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidates": [item.to_dict() for item in self.candidates],
            "selected_name": self.selected_name,
            "selected_candidate_id": self.selected_candidate_id,
            "owner": self.owner.value,
            "selection_reasons": list(self.selection_reasons),
            "rejected_candidates": [item.to_dict() for item in self.rejected_candidates],
            "hard_validation": self.hard_validation,
            "quality_observations": [item.to_dict() for item in self.quality_observations],
        }

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "CharacterNamingDesignV1":
        if not isinstance(value, Mapping):
            raise NamingDesignError(
                "naming design must be an object",
                reason_code="naming_object_type_invalid",
                validation_rule_id="NAMING.OBJECT_TYPE",
            )
        allowed = {
            "candidates",
            "selected_name",
            "selected_candidate_id",
            "owner",
            "selection_reasons",
            "rejected_candidates",
            "hard_validation",
            "quality_observations",
        }
        unknown = set(value) - allowed
        if unknown:
            raise NamingDesignError(
                "naming design has unknown fields",
                reason_code="naming_object_fields_invalid",
                validation_rule_id="NAMING.OBJECT_FIELDS",
                missing_fields=(),
                extra_fields=sorted(unknown),
            )
        candidates = _mapping_sequence(value.get("candidates"), "candidates")
        rejected = _mapping_sequence(value.get("rejected_candidates", ()), "rejected_candidates")
        observations = _mapping_sequence(
            value.get("quality_observations", ()), "quality_observations"
        )
        return cls(
            candidates=tuple(
                _candidate_from_mapping(item, index) for index, item in enumerate(candidates)
            ),
            selected_name=_required_text(value.get("selected_name"), "selected_name"),
            selected_candidate_id=_required_text(
                value.get("selected_candidate_id"), "selected_candidate_id"
            ),
            owner=value.get("owner"),
            selection_reasons=_clean_strings(value.get("selection_reasons")),
            rejected_candidates=tuple(
                _rejection_from_mapping(item, index) for index, item in enumerate(rejected)
            ),
            hard_validation=_required_text(value.get("hard_validation"), "hard_validation"),
            quality_observations=tuple(
                NamingQualityObservationV1(
                    **_exact_mapping(item, NamingQualityObservationV1.__dataclass_fields__)
                )
                for item in observations
            ),
        )


_PLACEHOLDERS = frozenset(
    {
        "未命名",
        "未命名角色",
        "待定",
        "待命名",
        "角色a",
        "角色1",
        "npc001",
        "npc1",
        "unnamed",
        "unnamedcharacter",
        "character",
        "charactera",
    }
)
_OCCUPATION_TITLES = (
    "女仆长|调查官|调查员|城市协理人|战斗队长|维修工程师|情报人员|情报官|工程师|指挥官|管理员|"
    "教师|医生|医师|侦探|警官|队长|维修员|学者|战士|骑士|护士|技师|官员|将军|秘书|舰长|船长|店长|调查组长|"
    "head maid|maid captain|maid|investigator|city liaison|combat captain|repair engineer|engineer|commander|"
    "administrator|teacher|doctor|detective|officer|captain|mechanic|scholar|warrior|knight|nurse|secret agent"
)
_OCCUPATION_RE = re.compile(_OCCUPATION_TITLES, re.IGNORECASE)
# Only bind a name after a positive naming relation (or a quoted preservation
# request). The connector boundary prevents `角色名字必须...` from matching the
# shorter `角色名` prefix and consuming the remainder as a user-owned name.
_EXPLICIT_PERSON_NAME_MARKERS = (
    re.compile(
        r"(?:角色|人物|主角)(?:的)?(?:姓名|名字|名称|名(?!字))"
        r"(?=\s*(?:是|为|叫(?:做)?|[:：]|[「『“‘\"']))"
        r"\s*(?:是|为|叫(?:做)?|[:：])?",
    ),
    re.compile(r"(?:角色|人物|主角)?名叫(?:做)?\s*"),
    re.compile(r"(?:角色|人物|主角)\s*叫(?:做)?\s*"),
    re.compile(r"(?:姓名|名字|角色名)\s*(?:是|为|叫(?:做)?|[:：])"),
    re.compile(r"(?:角色|人物|主角)?(?:的)?(?:命名为|取名为)\s*"),
    re.compile(
        r"(?:保留|使用|沿用|采用)\s*(?:角色|人物|主角)?(?:的)?(?:姓名|名字|角色名)"
        r"\s*(?:是|为|[:：])?(?=\s*[「『“‘\"'])"
    ),
    re.compile(r"\b(?:character\s+)?name\s*(?:is|[:=])\s*", re.IGNORECASE),
    re.compile(r"\b(?:named|called)\s+", re.IGNORECASE),
)
_EXPLICIT_ALIAS_MARKERS = (
    re.compile(r"(?:角色|人物|主角)(?:的)?(?:代号|代称|别名|呼号)\s*(?:是|为|叫|[:：])"),
    re.compile(r"(?:只)?(?:指定|保留|使用|采用)\s*(?:角色|人物|主角)?(?:的)?(?:代号|代称|别名|呼号)\s*(?=[「『“‘\"'])"),
)
_NAME_QUOTE_PAIRS = {
    "「": "」",
    "『": "』",
    "“": "”",
    "‘": "’",
    "\"": "\"",
    "'": "'",
}
# Unquoted names stop at clear punctuation and common clause starters; a quoted
# value preserves long or unusual forms that contain those characters.
_NAME_TERMINATORS = re.compile(
    r"[，,。；;!?！？、()（）\r\n]|的|作为|并且|同时|但是|而且|以及|"
    r"她|他|其|这位|该角色|\s+(?:is|as|the|a|an|and|with|who|whose|from|for|please)\b",
    re.IGNORECASE,
)
# These are broad naming-form categories, not a list of approved names. Free
# prose after the prefix stays visible for human review; unknown labels remain
# unclassified instead of being guessed into a family.
_NAMING_STYLE_FAMILY_ALIASES = (
    ("中文意象名", ("中文意象名", "中文意象式", "概念名", "概念代称", "概念称呼", "双关名", "Chinese imagery name")),
    ("自然中文姓名", ("自然中文姓名", "自然中文名", "风格化本名", "风格本名", "纯风格本名", "无姓单名", "单名", "natural Chinese personal name", "stylized personal name", "mononym")),
    ("外语姓名", ("外语姓名", "外文名", "外语名", "外语词", "foreign-language name")),
    ("音译姓名", ("音译姓名", "外语音译姓名", "外语音译式", "外语音译", "音译", "独立音译名", "独立音译", "跨语种音译", "transliterated name", "transliteration")),
    ("原创幻想构词", ("原创幻想构词", "原创幻想式", "纯音韵创作", "音韵创作", "音韵", "original fantasy coinage", "phonetic")),
    ("代号式命名", ("代号式命名", "代号式", "代号", "行动代号", "圈内别称", "别称", "昵称", "codename", "alias")),
    ("象征性称号", ("象征性称号", "艺名", "舞台艺名", "称号", "symbolic title", "stage name", "honorific")),
    ("特定文化命名", ("特定文化命名", "culture-specific name")),
)
_STYLE_LABEL_SEPARATORS = " ：:，,-—（(["


def validate_character_naming_design(
    value: object,
    *,
    user_texts: Sequence[str],
    canon_names: Sequence[str],
    reference_names: Sequence[str],
    occupation_context: Sequence[str] = (),
) -> CharacterNamingDesignV1:
    """Validate normalized Naming input against user, Canon, and reference ownership."""

    if not isinstance(value, Mapping):
        raise NamingDesignError(
            "character_naming must be an object",
            reason_code="naming_object_type_invalid",
            validation_rule_id="NAMING.OBJECT_TYPE",
        )
    expected = set(_VALIDATED_NAMING_INPUT_FIELDS)
    missing = expected - set(value)
    extra = set(value) - expected
    if missing or extra:
        raise NamingDesignError(
            "character_naming has missing or unsupported fields",
            reason_code="naming_object_fields_invalid",
            validation_rule_id="NAMING.OBJECT_FIELDS",
            missing_fields=sorted(missing),
            extra_fields=sorted(extra),
        )
    value = {field: value[field] for field in expected}
    raw_candidates = _mapping_sequence(value["candidates"], "candidates")
    if not 3 <= len(raw_candidates) <= 5:
        raise NamingDesignError(
            "Planner must propose three to five naming candidates",
            reason_code="naming_candidate_count_invalid",
            field_path="character_naming.candidates",
            validation_rule_id="NAMING.CANDIDATE_COUNT",
        )
    raw_rejected = _mapping_sequence(value["rejected_candidates"], "rejected_candidates")
    if len(raw_rejected) > 5:
        raise NamingDesignError(
            "Planner rejected-candidate list exceeds its bound",
            reason_code="naming_rejection_limit_exceeded",
            field_path="character_naming.rejected_candidates",
            validation_rule_id="NAMING.REJECTION_LIMIT",
        )
    reasons = _clean_strings(value["selection_reasons"])
    if len(reasons) > 4:
        raise NamingDesignError(
            "selection_reasons exceeds its bound",
            reason_code="naming_reason_limit_exceeded",
            field_path="character_naming.selection_reasons",
            validation_rule_id="NAMING.REASON_LIMIT",
        )

    candidate_values = tuple(
        _candidate_from_mapping(candidate, index)
        for index, candidate in enumerate(raw_candidates)
    )
    rejected_values = tuple(
        _rejection_from_mapping(item, index) for index, item in enumerate(raw_rejected)
    )
    ids = [item.candidate_id for item in candidate_values]
    if len(ids) != len(set(ids)):
        index = next(index for index, item in enumerate(ids) if item in ids[:index])
        raise NamingDesignError(
            "candidate IDs must be unique",
            reason_code="naming_candidate_id_duplicate",
            field_path=f"character_naming.candidates[{index}].candidate_id",
            validation_rule_id="NAMING.CANDIDATE_ID_UNIQUE",
        )
    selected_id = _required_text(value["selected_candidate_id"], "selected_candidate_id")
    no_valid_candidate_selected = selected_id == "NO_VALID_CANDIDATE"
    if not no_valid_candidate_selected and selected_id not in ids:
        raise NamingDesignError(
            "selected_candidate_id must identify one proposed candidate",
            reason_code="naming_selected_candidate_missing",
            field_path="character_naming.selected_candidate_id",
            validation_rule_id="NAMING.SELECTED_CANDIDATE",
        )

    protected = {_name_key(name) for name in canon_names if isinstance(name, str) and name.strip()}
    references = {
        _name_key(name) for name in reference_names if isinstance(name, str) and name.strip()
    }
    occupation_text = " ".join(
        item for item in (*user_texts, *occupation_context) if isinstance(item, str)
    )
    explicit_names = extract_explicit_character_names(user_texts)
    if len({_name_key(name) for name in explicit_names}) > 1:
        raise NamingDesignError(
            "user request contains conflicting explicit character names",
            reason_code="naming_user_name_conflict",
            field_path="character_naming.selected_name",
            validation_rule_id="NAMING.USER_NAME_CONFLICT",
        )
    explicit_name = explicit_names[0] if explicit_names else None
    if explicit_name is not None:
        user_error = _hard_name_error(
            explicit_name,
            identity_kind=None,
            occupation_text=occupation_text,
            canon_keys=protected,
            reference_keys=references,
            field_path="character_naming.selected_name",
        )
        if user_error:
            raise user_error
    valid: list[NamingCandidateV1] = []
    rejected = list(rejected_values)
    selected_error: NamingDesignError | None = None
    for index, candidate in enumerate(candidate_values):
        violation = _hard_name_error(
            candidate.name,
            identity_kind=candidate.identity_kind,
            occupation_text=occupation_text,
            canon_keys=protected,
            reference_keys=references,
            field_path=f"character_naming.candidates[{index}].name",
        )
        if violation:
            rejected.append(
                NamingCandidateRejectionV1(candidate.candidate_id, candidate.name, str(violation))
            )
            if candidate.candidate_id == selected_id:
                selected_error = violation
        else:
            valid.append(candidate)
    if explicit_name is None and selected_error is not None:
        raise selected_error
    if len(valid) < 3:
        raise NamingDesignError(
            "fewer than three valid and distinct naming candidates remain",
            reason_code="naming_valid_candidate_count_invalid",
            field_path="character_naming.candidates",
            validation_rule_id="NAMING.VALID_CANDIDATE_COUNT",
        )
    _validate_meaningful_diversity(valid)

    if no_valid_candidate_selected:
        raise NamingDesignError(
            "Planner reported no valid name although three candidates passed hard validation",
            reason_code="naming_no_valid_selection",
            field_path="character_naming.selected_candidate_id",
            validation_rule_id="NAMING.NO_VALID_SELECTION",
        )

    if explicit_name is not None:
        selected_name = explicit_name
        owner = CharacterNamingOwner.USER_SPECIFIED
        selected_id = "USER_SPECIFIED"
        reasons = ("保留用户明确指定的名字。",)
        rejected.append(
            NamingCandidateRejectionV1(
                candidate_id=value["selected_candidate_id"],
                name=next(
                    item.name
                    for item in candidate_values
                    if item.candidate_id == value["selected_candidate_id"]
                ),
                reason="用户已明确指定角色名，Planner 候选不拥有最终命名权。",
            )
        )
    else:
        selected_candidate = next(
            item for item in candidate_values if item.candidate_id == selected_id
        )
        selected_name = selected_candidate.name
        owner = CharacterNamingOwner.PLANNER

    selected_valid_candidate = next((item for item in valid if item.name == selected_name), None)
    if owner is CharacterNamingOwner.PLANNER and selected_valid_candidate is None:
        raise NamingDesignError(
            "selected name is absent from the valid candidate set",
            reason_code="naming_selected_name_mismatch",
            field_path="character_naming.selected_name",
            validation_rule_id="NAMING.SELECTED_NAME_MATCH",
        )
    observations = (
        *_quality_observations(valid, selected_valid_candidate, occupation_text=occupation_text),
        *_explanation_warnings(valid, reasons, rejected),
    )
    return CharacterNamingDesignV1(
        candidates=tuple(valid),
        selected_name=selected_name,
        selected_candidate_id=selected_id,
        owner=owner,
        selection_reasons=reasons,
        rejected_candidates=tuple(rejected),
        hard_validation="PASS",
        quality_observations=observations,
    )


def is_occupation_as_name(name: str, occupation: str) -> bool:
    """Detect when a candidate repeats or embeds the current role's job label.

    Matching is scoped to occupation terms present in the supplied role context;
    it is a low-cost role-description check, not a general name-quality test.
    """

    name_key = _name_key(name)
    occupation_key = _name_key(occupation)
    if not name_key or not occupation_key:
        return False
    if name_key == occupation_key:
        return True
    for match in _OCCUPATION_RE.finditer(occupation):
        role_term = match.group(0)
        role_key = _name_key(role_term)
        if not role_key:
            continue
        if role_term.isascii() and role_term.isalpha():
            pattern = rf"(?<![a-z0-9]){re.escape(role_term.casefold())}$"
            if re.search(pattern, name.casefold()):
                return True
        elif name_key.endswith(role_key):
            return True
    return False


def _hard_name_error(
    name: str,
    *,
    identity_kind: CharacterNameKind | None,
    occupation_text: str,
    canon_keys: set[str],
    reference_keys: set[str],
    field_path: str,
) -> NamingDesignError | None:
    key = _name_key(name)
    if not key or not name.strip():
        return NamingDesignError(
            "名字为空。",
            reason_code="naming_name_empty",
            field_path=field_path,
            validation_rule_id="NAMING.NAME_EMPTY",
        )
    if (
        identity_kind is CharacterNameKind.PLACEHOLDER
        or key in _PLACEHOLDERS
        or re.fullmatch(r"(?:npc|character|角色)[-_# ]*\w+", key)
    ):
        return NamingDesignError(
            "占位符不能作为正式角色名。",
            reason_code="naming_placeholder",
            field_path=field_path,
            validation_rule_id="NAMING.PLACEHOLDER",
        )
    if identity_kind is CharacterNameKind.OCCUPATION_DESCRIPTION:
        return NamingDesignError(
            "候选被归类为职业或岗位描述，不能作为独立人物名。",
            reason_code="naming_occupation_description",
            field_path=field_path,
            validation_rule_id="NAMING.OCCUPATION_KIND",
        )
    if is_occupation_as_name(name, occupation_text):
        return NamingDesignError(
            "名字仍包含当前职业或岗位称谓；地点、等级、期限或事件修饰不会把岗位描述变成人名。",
            reason_code="naming_occupation_collision",
            field_path=field_path,
            validation_rule_id="NAMING.OCCUPATION_COLLISION",
        )
    if key in canon_keys:
        return NamingDesignError(
            "名字与受保护的现有 Canon 角色标识冲突。",
            reason_code="naming_canon_collision",
            field_path=field_path,
            validation_rule_id="NAMING.CANON_COLLISION",
        )
    if key in reference_keys:
        return NamingDesignError(
            "名字与 Reference Corpus 角色重名，不能直接复制。",
            reason_code="naming_reference_collision",
            field_path=field_path,
            validation_rule_id="NAMING.REFERENCE_COLLISION",
        )
    return None


def _validate_meaningful_diversity(candidates: Sequence[NamingCandidateV1]) -> None:
    """Reject duplicate identities; similar creative forms remain review warnings."""
    for left_index, left in enumerate(candidates):
        for right in candidates[left_index + 1 :]:
            left_key = _name_key(left.name)
            right_key = _name_key(right.name)
            if left_key == right_key:
                raise NamingDesignError(
                    "候选名字重复。",
                    reason_code="naming_name_duplicate",
                    field_path="character_naming.candidates",
                    validation_rule_id="NAMING.NAME_UNIQUE",
                )


def _repeated_candidate_form(
    candidates: Sequence[NamingCandidateV1], *, declared_family_count: int
) -> str | None:
    """Report a strong repeated name shape for human review, never hard-reject it."""

    visible_forms: Counter[tuple[str, int]] = Counter()
    for candidate in candidates:
        form = _visible_name_form(candidate.name)
        if form is not None:
            visible_forms[form] += 1
    if visible_forms:
        form, count = visible_forms.most_common(1)[0]
        # This pool is bounded to three through five entries: require a uniform
        # pattern in small pools or all-but-one repetition in larger pools.
        required_count = len(candidates) if len(candidates) <= 3 else len(candidates) - 1
        if count >= required_count:
            script, letter_count = form
            return (
                f"{count}/{len(candidates)} 个名字都采用{script}书写、"
                f"{letter_count} 个字母/文字的形式"
            )

    if declared_family_count > 1:
        form_descriptions: Counter[str] = Counter()
        for candidate in candidates:
            description = _naming_style_form_description(candidate.naming_style)
            if description is not None:
                form_descriptions[description] += 1
        if form_descriptions:
            description, count = form_descriptions.most_common(1)[0]
            if count == len(candidates):
                return f"不同家族标签重复使用同一形式说明“{description}”"
    return None


def _visible_name_form(name: str) -> tuple[str, int] | None:
    """Describe the written script and length without inferring language or origin."""

    letters = tuple(character for character in name if character.isalpha())
    if not letters:
        return None
    unicode_names = tuple(unicodedata.name(character, "") for character in letters)
    if all(
        "CJK UNIFIED IDEOGRAPH" in unicode_name
        or "CJK COMPATIBILITY IDEOGRAPH" in unicode_name
        for unicode_name in unicode_names
    ):
        script = "汉字"
    elif all("LATIN" in unicode_name for unicode_name in unicode_names):
        script = "拉丁字母"
    else:
        script = "混合或其他文字"
    return script, len(letters)


def _naming_style_form_description(style: str) -> str | None:
    """Return only the text after a recognized family label and separator."""

    value = style.strip()
    folded_value = value.casefold()
    for _, aliases in _NAMING_STYLE_FAMILY_ALIASES:
        for alias in aliases:
            folded_alias = alias.casefold()
            if (
                folded_value.startswith(folded_alias)
                and len(value) > len(alias)
                and value[len(alias)] in _STYLE_LABEL_SEPARATORS
            ):
                description = value[len(alias) + 1 :].strip()
                normalized = _name_key(description)
                return normalized or None
    return None


def _one_character_or_affix_variant(left: str, right: str) -> bool:
    if left == right:
        return True
    shorter, longer = sorted((left, right), key=len)
    if len(shorter) >= 2 and len(longer) == len(shorter) + 1:
        if longer.endswith(shorter) and all("\u4e00" <= ch <= "\u9fff" for ch in longer):
            return True
    if len(left) == len(right) and len(left) >= 2:
        if left[:-1] == right[:-1] or left[1:] == right[1:]:
            return True
    if min(len(left), len(right)) >= 3 and SequenceMatcher(None, left, right).ratio() >= 0.82:
        return _levenshtein_at_most_one(left, right)
    return False


def _levenshtein_at_most_one(left: str, right: str) -> bool:
    if abs(len(left) - len(right)) > 1:
        return False
    if len(left) > len(right):
        left, right = right, left
    left_index = right_index = differences = 0
    while left_index < len(left) and right_index < len(right):
        if left[left_index] == right[right_index]:
            left_index += 1
            right_index += 1
            continue
        differences += 1
        if differences > 1:
            return False
        if len(left) == len(right):
            left_index += 1
        right_index += 1
    return True


def _quality_observations(
    candidates: Sequence[NamingCandidateV1],
    selected: NamingCandidateV1 | None,
    *,
    occupation_text: str = "",
) -> tuple[NamingQualityObservationV1, ...]:
    near_pairs = [
        f"{left.name} / {right.name}"
        for index, left in enumerate(candidates)
        for right in candidates[index + 1 :]
        if _one_character_or_affix_variant(_name_key(left.name), _name_key(right.name))
        or SequenceMatcher(None, _name_key(left.name), _name_key(right.name)).ratio() >= 0.65
    ]
    distinctiveness = (
        NamingQualityObservationV1(
            "distinctiveness",
            "DESIGN_WARNING",
            "拼写相近的候选需要人工比较：" + "；".join(near_pairs),
        )
        if near_pairs
        else NamingQualityObservationV1(
            "distinctiveness", "CLEAR", "未发现只替换单个字符、前缀或尾音的候选组合。"
        )
    )
    family_labels = tuple(_naming_style_family(item.naming_style) for item in candidates)
    declared_families = tuple(dict.fromkeys(label for label in family_labels if label is not None))
    unclassified_count = sum(label is None for label in family_labels)
    repeated_form = _repeated_candidate_form(
        candidates, declared_family_count=len(declared_families)
    )
    if unclassified_count:
        family_status = "REVIEW_REQUIRED"
        family_summary = (
            f"有 {unclassified_count} 个候选未使用可识别的风格家族标签；"
            "请人工比较名称形式和文化依据。"
        )
        if repeated_form is not None:
            family_summary += " 另有明显重复形式：" + repeated_form + "。"
    elif repeated_form is not None:
        family_status = "REVIEW_REQUIRED"
        family_summary = (
            "候选呈现明显重复形式："
            + repeated_form
            + "。风格标签或灵感理由本身不能证明候选真正多样，需人工判断是否值得保留。"
        )
    elif len(declared_families) == 1:
        family_status = "SINGLE_FAMILY_DECLARED"
        family_summary = (
            f"候选均声明为“{declared_families[0]}”；如范围受设定限制，应核对其具体依据。"
        )
    else:
        family_status = "MULTIPLE_FAMILIES_DECLARED"
        family_summary = "候选声明了不同风格家族：“" + "、".join(declared_families) + "”。"
    family_observation = NamingQualityObservationV1(
        "style_family_diversity",
        family_status,
        "Planner 的 naming_style 家族声明："
        + family_summary
        + "家族标签不能证明名称形式确有差异，也不替代文化适配审阅。",
    )
    taste_hits = [
        f"{candidate.name}（{finding.rule_id}：{finding.message}）"
        for candidate in candidates
        for finding in evaluate_character_name_taste(
            candidate.name,
            context_text=f"{occupation_text} {candidate.identity_rationale} {candidate.naming_style}",
            field_path=f"character_naming.{candidate.candidate_id}",
        )
    ]
    base_observations: tuple[NamingQualityObservationV1, ...] = (
        NamingQualityObservationV1(
            "character_alignment",
            "RATIONALE_PROVIDED"
            if selected is not None and selected.character_alignment
            else "NOT_ASSESSED",
            "选定候选提供了与角色设定的关联理由；这是可审阅理由，不是客观评分。"
            if selected is not None and selected.character_alignment
            else "尚无可审阅的选定候选关联理由，或最终名字由用户指定；需人工审阅。",
        ),
        NamingQualityObservationV1(
            "person_identity",
            "REVIEW_REQUIRED",
            "候选类别与人物身份依据来自 Planner 的结构化说明；确定性规则不独立判定称号或代号是否真正属于该人物，需结合角色设定审阅。",
        ),
        distinctiveness,
        family_observation,
        NamingQualityObservationV1(
            "phonetic_quality",
            "REVIEW_REQUIRED",
            "Planner 提供的音韵理由不是质量证明；实际口语自然度、角色辨识度和明显真人谐音仍需人工朗读与审阅，系统也不做穷尽式撞名验证。",
        ),
        NamingQualityObservationV1(
            "worldbuilding_fit",
            "RATIONALE_PROVIDED"
            if all(item.cultural_inspiration for item in candidates)
            else "NOT_ASSESSED",
            "文化灵感以 Planner 的简短说明呈现，系统不验证或补造姓名出处。",
        ),
    )
    if taste_hits:
        return (
            *base_observations,
            NamingQualityObservationV1(
                "urban_taste_naming",
                "DESIGN_WARNING",
                "反土味命名探针发现需人工复核的串台或词根拼字风险：" + "；".join(taste_hits),
            ),
        )
    return base_observations


def _explanation_warnings(
    candidates: Sequence[NamingCandidateV1],
    reasons: Sequence[str],
    rejected: Sequence[NamingCandidateRejectionV1],
) -> tuple[NamingQualityObservationV1, ...]:
    """Keep absent prose visible without inventing rationale or approving quality."""

    warnings = []
    for index, candidate in enumerate(candidates):
        for field_name in sorted(_RATIONALE_FIELDS):
            if not getattr(candidate, field_name):
                warnings.append(
                    NamingQualityObservationV1(
                        f"character_naming.candidates[{index}].{field_name}",
                        "DESIGN_WARNING",
                        "命名说明为空，需人工补充和审阅；系统没有补造依据。",
                    )
                )
    if not reasons or any(not reason for reason in reasons):
        warnings.append(
            NamingQualityObservationV1(
                "character_naming.selection_reasons",
                "DESIGN_WARNING",
                "命名选择理由不足，尚未完成质量审查。",
            )
        )
    for index, item in enumerate(rejected):
        if not item.reason:
            warnings.append(
                NamingQualityObservationV1(
                    f"character_naming.rejected_candidates[{index}].reason",
                    "DESIGN_WARNING",
                    "未提供该候选的排除理由，需人工审阅。",
                )
            )
    return tuple(warnings)


def extract_explicit_character_names(texts: Sequence[str]) -> tuple[str, ...]:
    """Extract only names tied to an explicit naming act and a bounded value.

    Plain naming requirements do not create USER_SPECIFIED ownership. A quoted
    alias or codename is used only when no explicit personal name is present,
    so a supplied name and an honorific can coexist without becoming a conflict.
    """

    personal_names = _extract_names_after_markers(texts, _EXPLICIT_PERSON_NAME_MARKERS)
    if personal_names:
        return personal_names
    return _extract_names_after_markers(texts, _EXPLICIT_ALIAS_MARKERS)


def _extract_names_after_markers(
    texts: Sequence[str], markers: Sequence[re.Pattern[str]]
) -> tuple[str, ...]:
    found: list[str] = []
    for source in texts:
        if not isinstance(source, str):
            continue
        for marker in markers:
            for match in marker.finditer(source):
                if _name_marker_is_negated_or_hypothetical(source, match.start()):
                    continue
                value = _read_bounded_name_value(source, match.end())
                if value and value not in found:
                    found.append(value)
    return tuple(found)


def _name_marker_is_negated_or_hypothetical(source: str, marker_start: int) -> bool:
    """Do not promote a quoted example or a prohibited name into user ownership."""

    separators = ",，。；;!?！？\n"
    clause_start = max(source.rfind(separator, 0, marker_start) for separator in separators)
    preceding_text = source[clause_start + 1 : marker_start]
    # Limit cues to a nearby portion of this clause so an earlier unrelated
    # prohibition or example cannot suppress a later positive name assignment.
    return re.search(
        r"(?:不要|别|禁止|避免|不应|不能|不得|不许|勿|切勿|例如|比如|"
        r"do\s+not|don't|never|avoid|for\s+example|e\.g\.)"
        r"[^，。；;!?！？\n]{0,24}$",
        preceding_text,
        re.IGNORECASE,
    ) is not None


def _read_bounded_name_value(source: str, offset: int) -> str | None:
    """Read one quoted value or an unquoted token ending at a trusted boundary."""

    start = offset
    while start < len(source) and source[start] in " \t\r\n:：":
        start += 1
    if start == len(source):
        return None
    opening = source[start]
    closing = _NAME_QUOTE_PAIRS.get(opening)
    if closing is not None:
        end = source.find(closing, start + 1)
        if end < 0:
            return None
        value = source[start + 1 : end].strip()
        return value or None

    rest = source[start:]
    boundary = _NAME_TERMINATORS.search(rest)
    value = rest[: boundary.start()] if boundary else rest
    value = value.strip(" \t\r\n:：,，。；;.!?！？、()（）")
    return value or None


def _naming_style_family(style: str) -> str | None:
    """Map Planner's broad style label, not its free-form explanation, to a family."""

    value = style.strip().casefold()
    for family, aliases in _NAMING_STYLE_FAMILY_ALIASES:
        for alias in aliases:
            normalized_alias = alias.casefold()
            if value == normalized_alias or (
                value.startswith(normalized_alias)
                and len(value) > len(normalized_alias)
                and value[len(normalized_alias)] in _STYLE_LABEL_SEPARATORS
            ):
                return family
    custom_prefixes = ("其他：", "其他:", "other:")
    for prefix in custom_prefixes:
        if value.startswith(prefix):
            custom_family = re.split(r"[：:—–|｜（(]", value[len(prefix) :], maxsplit=1)[0]
            if custom_family.strip():
                return "其他:" + custom_family.strip()
    return None


def _name_key(value: str) -> str:
    return "".join(character for character in value.casefold() if character.isalnum())


def _required_text(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise NamingDesignError(
            f"{field_name} must be a non-empty string",
            reason_code="naming_required_text_invalid",
            field_path=_field_path(field_name),
            validation_rule_id="NAMING.REQUIRED_TEXT",
        )
    return value.strip()


def _explanation_text(value: object, field_name: str) -> str:
    if not isinstance(value, str):
        raise NamingDesignError(
            "naming explanations must be strings",
            reason_code="naming_text_type_invalid",
            field_path=_field_path(field_name),
            validation_rule_id="NAMING.TEXT_TYPE",
        )
    return value.strip()


def _field_path(field_name: str) -> str:
    return (
        field_name
        if field_name.startswith("character_naming")
        else f"character_naming.{field_name}"
    )


def _clean_strings(value: object) -> tuple[str, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise NamingDesignError(
            "expected an array of strings",
            reason_code="naming_array_type_invalid",
            field_path="character_naming.selection_reasons",
            validation_rule_id="NAMING.ARRAY_TYPE",
        )
    result: list[str] = []
    for index, item in enumerate(value):
        cleaned = _explanation_text(item, f"character_naming.selection_reasons[{index}]")
        if cleaned not in result:
            result.append(cleaned)
    return tuple(result)


def _mapping_sequence(value: object, field_name: str) -> tuple[Mapping[str, Any], ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise NamingDesignError(
            f"{field_name} must be an array",
            reason_code="naming_array_type_invalid",
            field_path=_field_path(field_name),
            validation_rule_id="NAMING.ARRAY_TYPE",
        )
    result = tuple(value)
    if not all(isinstance(item, Mapping) for item in result):
        index = next(index for index, item in enumerate(result) if not isinstance(item, Mapping))
        raise NamingDesignError(
            f"{field_name} entries must be objects",
            reason_code="naming_array_item_type_invalid",
            field_path=f"{_field_path(field_name)}[{index}]",
            validation_rule_id="NAMING.ARRAY_ITEM_TYPE",
        )
    return result


def _exact_mapping(
    value: Mapping[str, Any],
    fields: Mapping[str, object],
    *,
    field_path: str = "character_naming.quality_observations",
) -> dict[str, Any]:
    expected = set(fields)
    if set(value) != expected:
        missing = sorted(expected - set(value))
        extra = sorted(set(value) - expected)
        raise NamingDesignError(
            "candidate fields do not match the Naming Design contract",
            reason_code="naming_fields_invalid",
            field_path=f"{field_path}.{missing[0]}" if missing else field_path,
            validation_rule_id="NAMING.OBJECT_FIELDS",
            missing_fields=missing,
            extra_fields=extra,
        )
    return dict(value)


def _candidate_from_mapping(value: Mapping[str, Any], index: int) -> NamingCandidateV1:
    path = f"character_naming.candidates[{index}]"
    try:
        return NamingCandidateV1(
            **_exact_mapping(value, NamingCandidateV1.__dataclass_fields__, field_path=path)
        )
    except NamingDesignError as error:
        error.field_path = error.field_path.replace("character_naming.candidates[*]", path)
        raise


def _rejection_from_mapping(value: Mapping[str, Any], index: int) -> NamingCandidateRejectionV1:
    path = f"character_naming.rejected_candidates[{index}]"
    try:
        return NamingCandidateRejectionV1(
            **_exact_mapping(
                value, NamingCandidateRejectionV1.__dataclass_fields__, field_path=path
            )
        )
    except NamingDesignError as error:
        error.field_path = error.field_path.replace("character_naming.rejected_candidates[*]", path)
        raise


__all__ = [
    "CharacterNameKind",
    "CharacterNamingDesignV1",
    "CharacterNamingOwner",
    "NamingCandidateRejectionV1",
    "NamingCandidateV1",
    "NamingDesignError",
    "NamingQualityObservationV1",
    "NamingIntent",
    "naming_candidate_diagnostics",
    "naming_generation_guidance",
    "extract_explicit_character_names",
    "is_occupation_as_name",
    "validate_character_naming_design",
]

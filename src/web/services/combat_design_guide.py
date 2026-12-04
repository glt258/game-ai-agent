"""Read-only projection of the combat-design catalog for the Studio guide."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from combat_semantics.design_catalog import load_combat_design_catalog


def read_combat_design_guide() -> dict[str, Any]:
    """Return confirmed taxonomy and unapproved reaction/role design evidence."""

    catalog = _load_public_catalog()
    if getattr(catalog, "source_kind", None) == "SYNTHETIC_PUBLIC":
        proposal_metadata, common_trigger, proposals = _synthetic_public_metadata()
    else:
        proposal_document = _read_reaction_proposal_document()
        proposal_metadata, common_trigger, proposals = _parse_reaction_proposals(
            proposal_document
        )

    attributes = [
        {
            "id": record["id"],
            "name": record["name"],
            "design_status": record["design_status"],
            "confirmed_scope": record.get("confirmed_scope"),
            "mechanic_status": record.get("mechanic_status"),
            "mechanic_scope": record.get("mechanic_scope"),
        }
        for record in catalog.list_records(category="attribute", limit=20)
    ]

    professions = [
        _profession_projection(record)
        for record in catalog.list_records(category="archetype", limit=20)
    ]

    reactions = [
        {
            "id": record["id"],
            "name": record["name"],
            "elements": record["elements"],
            "design_status": record["design_status"],
            "concept_status": record.get("concept_status"),
            "prototype_summary": record.get("prototype_summary"),
            "experiment_summary": _experiment_summary(record),
            "proposal": proposals.get(record["id"]),
        }
        for record in catalog.list_records(category="reaction_experiment", limit=20)
    ]
    experiment_ids = {record["id"] for record in reactions}
    unknown_proposals = set(proposals) - experiment_ids
    if unknown_proposals:
        raise RuntimeError(
            "The V1.1 proposal table references reaction IDs absent from the catalog."
        )

    return {
        "schema_version": "web-combat-design-guide/0.1",
        "catalog_schema_version": catalog.schema_version,
        "reaction_summary": {
            "confirmed_rule_count": len(
                catalog.list_records(category="reaction", limit=20)
            ),
            "experiment_record_count": len(reactions),
            "proposal_status": proposal_metadata["design_status"],
            "experiment_status": proposal_metadata["experiment_status"],
            "approval_status": proposal_metadata["approval_status"],
            "common_trigger_condition": common_trigger,
            "formal_numeric_status": "待定",
        },
        "attributes": attributes,
        "professions": professions,
        "reactions": reactions,
    }


def _experiment_summary(record: dict[str, Any]) -> str:
    concept_status = record.get("concept_status")
    if concept_status == "SYNTHETIC_PUBLIC_DEMO":
        return "合成公共 Registry 示例；不引用历史实验、角色 Canon 或 Runtime 规则。"
    if concept_status == "SHARED_GENERIC_EXPERIMENTAL_ASSIGNMENT":
        return "历史实验只覆盖共用通用配置；未发现独立机制或正式批准。"
    if concept_status == "USER_PROVIDED_EXPERIMENT_CONCEPT":
        return "历史实验曾验证原型与可达性；机制和参数仍未获正式批准。"
    return "该记录属于历史实验，正式规则与审批状态待核对。"


def _profession_projection(record: dict[str, Any]) -> dict[str, Any]:
    proposal = record.get("core_mechanics_proposal_v1", {})
    proposal_v1_1 = record.get("core_mechanics_proposal_v1_1", {})
    basic_mechanic = proposal.get("basic_mechanic", {})
    return {
        "id": record["id"],
        "name": record["name"],
        "design_status": record["design_status"],
        "confirmed_scope": record.get("confirmed_scope"),
        "proposal_status": proposal.get("status"),
        "proposal_review_status": proposal.get("review_status"),
        "proposal_v1_1_status": proposal_v1_1.get("status"),
        "proposal_v1_1_review_status": proposal_v1_1.get("review_status"),
        "core_action_verbs": proposal.get("core_action_verbs", []),
        "player_pursuit": proposal.get("player_pursuit"),
        "basic_mechanic_name": basic_mechanic.get("name"),
        "basic_mechanic_definition": basic_mechanic.get("definition"),
        "complete_loop": proposal.get("complete_loop"),
        "design_limits": proposal.get("design_limits", []),
    }


def _read_reaction_proposal_document() -> str:
    project_root = Path(__file__).resolve().parents[3]
    document_path = (
        project_root / "docs" / "along_street_elemental_reaction_design_v1_1.md"
    )
    try:
        return document_path.read_text(encoding="utf-8")
    except OSError as error:
        raise RuntimeError(
            "The V1.1 reaction proposal document could not be read."
        ) from error


def _synthetic_public_metadata() -> tuple[dict[str, str], str, dict[str, dict[str, str]]]:
    """Describe the public demo without reading project-specific design documents."""

    return (
        {
            "design_status": "SYNTHETIC_PUBLIC_DEMO",
            "experiment_status": "SYNTHETIC_PUBLIC_DEMO",
            "approval_status": "NOT_APPLICABLE_SYNTHETIC_DEMO",
        },
        "合成公共 Registry 不定义游戏内触发条件。",
        {},
    )


def _load_public_catalog() -> Any:
    """Use the explicit private override or packaged synthetic public default."""

    return load_combat_design_catalog()


def _parse_reaction_proposals(
    document: str,
) -> tuple[dict[str, str], str, dict[str, dict[str, str]]]:
    """Project the Markdown table without creating a second reaction registry."""

    metadata = {
        "design_status": _blockquote_value(document, "设计状态"),
        "experiment_status": _blockquote_value(document, "实验状态"),
        "approval_status": _blockquote_value(document, "审批状态"),
    }
    if any(value is None for value in metadata.values()):
        raise RuntimeError("The V1.1 reaction proposal status header is incomplete.")

    section_heading = "## 4. 六种候选反应规则"
    lines = document.splitlines()
    try:
        section_start = lines.index(section_heading) + 1
    except ValueError as error:
        raise RuntimeError(
            "The V1.1 reaction proposal table heading was not found."
        ) from error

    section_lines: list[str] = []
    for line in lines[section_start:]:
        if line.startswith("## "):
            break
        section_lines.append(line)

    trigger_condition = next(
        (
            line.strip()
            for line in section_lines
            if line.strip().startswith("只有以下六种")
        ),
        None,
    )
    if trigger_condition is None:
        raise RuntimeError("The V1.1 reaction proposal trigger condition was not found.")

    proposals: dict[str, dict[str, str]] = {}
    for line in section_lines:
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if cells and cells[0].startswith("ID / 名称"):
            continue
        if cells and all(set(cell) <= {"-", ":", " "} for cell in cells):
            continue
        if len(cells) != 5:
            raise RuntimeError("The V1.1 reaction proposal table has an invalid row.")
        identity = cells[0].replace(chr(96), "").strip().split(maxsplit=1)
        if len(identity) != 2:
            raise RuntimeError("The V1.1 reaction proposal row has no stable ID and name.")
        reaction_id, reaction_name = identity
        if reaction_id in proposals:
            raise RuntimeError("The V1.1 reaction proposal table has duplicate IDs.")
        proposals[reaction_id] = {
            "name": reaction_name,
            "design_direction": cells[1],
            "consumption": cells[2],
            "candidate_effect": cells[3],
            "boundaries": cells[4],
        }

    if not proposals:
        raise RuntimeError("The V1.1 reaction proposal table contains no reaction rows.")
    return metadata, trigger_condition, proposals


def _blockquote_value(document: str, label: str) -> str | None:
    prefix = "> " + label + "："
    line = next(
        (line for line in document.splitlines() if line.startswith(prefix)),
        None,
    )
    if line is None:
        return None
    value = line[len(prefix):].strip().strip(chr(96))
    return value or None


__all__ = ["read_combat_design_guide"]

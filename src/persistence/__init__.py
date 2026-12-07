"""Storage adapters for durable, domain-owned records."""

from .character_draft_proposals import (
    CharacterDraftProposalRecord,
    CharacterDraftProposalRepository,
    CharacterDraftProposalSummary,
)
from .character_persistence import CharacterPersistenceService
from .character_skill_persistence import (
    BINDING_CONTRACT_VERSION,
    AssociationRevisionSummary,
    CharacterSkillPersistenceService,
    CharacterSkillRepository,
    CharacterSkillState,
    PersistedAssociation,
    PersistedBinding,
)
from .characters import (
    CHARACTER_REVISION_CONTRACT_VERSION,
    CharacterRepository,
    CharacterRevision,
    CharacterRevisionSummary,
    PersistedCharacter,
    SavedCharacterSummary,
)
from .combat_skillkit_drafts import CombatSkillKitDraftRecord, CombatSkillKitDraftRepository
from .combat_skillkit_generation_runs import (
    CombatSkillKitGenerationRun,
    CombatSkillKitGenerationRunRepository,
)
from .errors import (
    CharacterDraftProposalNotFoundError,
    CharacterDraftProposalRevisionConflictError,
    CharacterNotFoundError,
    CharacterRevisionConflictError,
    CharacterRevisionNotFoundError,
    CharacterSkillPersistenceConflictError,
    PersistenceCommitAppliedError,
    PersistenceConfigurationError,
    PersistenceContractUnsupportedError,
    PersistenceError,
    PersistenceIntegrityError,
    PersistenceRecordNotFoundError,
    PersistenceSchemaUnsupportedError,
    PersistenceWriteConflictError,
)
from .historical_reports import (
    HistoricalReportPersistenceService,
    HistoricalReportRepository,
    StoredCharacterKitRoleCoverageReport,
    StoredCharacterSkillAlignmentReport,
    StoredSkillEvaluationReport,
)
from .live_acceptance import LiveAcceptanceRepository
from .skill_artifacts import (
    SkillArtifactRepository,
    StoredSkillArtifact,
    StoredSkillArtifactContent,
)
from .sqlite_store import CURRENT_SCHEMA_VERSION, PersistenceUnitOfWork
from .workspace import CharacterWorkspaceContext, CharacterWorkspaceRepository

__all__ = [
    "CURRENT_SCHEMA_VERSION",
    "CHARACTER_REVISION_CONTRACT_VERSION",
    "CharacterNotFoundError",
    "CharacterDraftProposalNotFoundError",
    "CharacterDraftProposalRecord",
    "CharacterDraftProposalRepository",
    "CharacterDraftProposalRevisionConflictError",
    "CharacterDraftProposalSummary",
    "CombatSkillKitDraftRecord",
    "CombatSkillKitDraftRepository",
    "CombatSkillKitGenerationRun",
    "CombatSkillKitGenerationRunRepository",
    "CharacterPersistenceService",
    "CharacterRepository",
    "CharacterRevision",
    "CharacterRevisionConflictError",
    "CharacterRevisionNotFoundError",
    "CharacterSkillPersistenceConflictError",
    "CharacterSkillPersistenceService",
    "CharacterSkillRepository",
    "CharacterSkillState",
    "CharacterRevisionSummary",
    "PersistenceContractUnsupportedError",
    "PersistenceConfigurationError",
    "PersistenceCommitAppliedError",
    "PersistenceError",
    "PersistenceIntegrityError",
    "PersistenceRecordNotFoundError",
    "PersistenceSchemaUnsupportedError",
    "PersistenceUnitOfWork",
    "PersistenceWriteConflictError",
    "HistoricalReportPersistenceService",
    "LiveAcceptanceRepository",
    "HistoricalReportRepository",
    "StoredCharacterKitRoleCoverageReport",
    "StoredCharacterSkillAlignmentReport",
    "StoredSkillEvaluationReport",
    "PersistedCharacter",
    "SavedCharacterSummary",
    "PersistedAssociation",
    "PersistedBinding",
    "AssociationRevisionSummary",
    "BINDING_CONTRACT_VERSION",
    "SkillArtifactRepository",
    "StoredSkillArtifact",
    "StoredSkillArtifactContent",
    "CharacterWorkspaceContext",
    "CharacterWorkspaceRepository",
]

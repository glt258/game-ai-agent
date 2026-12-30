"""Isolated D2 input and result contracts. The test rule is explicitly opt-in."""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from decimal import Context, Decimal, localcontext
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .damage_intent import DamageIntentV1
from .mechanic_ir import MechanicSkillSlot, MechanicSpendReceiptV1

if TYPE_CHECKING:
    from character_intelligence.combat_skillkit_v2 import CombatSkillKitV2


TEST_RULE_VERSION = "d2-test-atk-percent/1.0"
TEST_RULE_APPROVAL = "PROPOSED_TEST_ONLY"
MAX_SQLITE_INT = 2**63 - 1
HP_UNITS_PER_POINT = 1000
MULTIPLIER_DECIMAL_PLACES = 6
EVIDENCE_DECIMAL_PRECISION = 64
_DIRECT_SLOTS = frozenset({"basic_attack", "e", "q", "r"})
_GROUP_TARGETS = frozenset({"team", "all_enemies"})
_SINGLE_TARGETS = frozenset({"target", "event_target", "enemy", "single_enemy"})
_DELIVERY_FIELDS = {"source_event_id", "at_ms", "sequence"}

Id = Annotated[str, Field(min_length=1, max_length=512, strict=True)]
Count = Annotated[int, Field(ge=0, le=MAX_SQLITE_INT, strict=True)]
Sequence = Annotated[int, Field(ge=1, lt=MAX_SQLITE_INT, strict=True)]


class SettlementError(ValueError):
    """A domain refusal or a retryable failure that made no confirmed progress."""

    def __init__(self, code: str, *, retryable: bool = False) -> None:
        super().__init__(code)
        self.code = code
        self.retryable = retryable


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class BattleEntity(_Record):
    """Battle-owned identity, resolved ATK and authoritative current HP."""

    entity_id: Id
    runtime_id: Id
    side: Literal["player", "enemy"]
    atk_milli: Count
    hp_milli: Count
    max_hp_milli: Annotated[int, Field(gt=0, le=MAX_SQLITE_INT, strict=True)]
    attack_revision: Count = 0
    hp_revision: Count = 0
    present: bool = True
    targetable: bool = True

    @model_validator(mode="after")
    def check_hp(self) -> BattleEntity:
        if self.hp_milli > self.max_hp_milli:
            raise ValueError("HP exceeds maximum")
        return self


class HitEvidence(_Record):
    """An explicit verdict from the isolated executor, with no hit algorithm."""

    battle_id: Id
    intent_id: Id
    hit_id: Id
    attacker_id: Id
    target_id: Id
    settlement_seq: Sequence
    attack_revision: Count
    outcome: Literal["HIT", "MISS"]
    skill_slot: MechanicSkillSlot
    skill_mode_id: Id | None = None
    skill_execution_id: Id
    source_action_id: Id
    damage_action_id: Id
    application_id: Id

    @property
    def application_key(self) -> str:
        # The isolated direct attacker is also the skill owner. The D1 action ID
        # is deliberately absent so that two actions cannot claim one occurrence.
        return _canonical_json((
            self.attacker_id, self.skill_slot, self.skill_mode_id, self.skill_execution_id,
            self.application_id, self.target_id,
        ))


class AttackSnapshot(_Record):
    """Resolved ATK pinned to one accepted hit and authoritative attribute revision."""

    snapshot_id: Id
    attacker_id: Id
    attribute_revision: Count
    atk_milli: Count


class AuthorizedApplication(_Record):
    """The evidence a trusted isolated executor issued for one D1 application."""

    source: Literal["ISOLATED_TEST_EXECUTOR"] = "ISOLATED_TEST_EXECUTOR"
    kit_digest: Id
    intent: DamageIntentV1
    hit: HitEvidence
    spend: MechanicSpendReceiptV1 | None = None

    @property
    def fingerprint(self) -> str:
        identity = self.model_dump(exclude={"intent": _DELIVERY_FIELDS})
        return hashlib.sha256(_canonical_json(identity).encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class SignedHit:
    """Authenticated transfer of D1 and hit evidence to the isolated store."""

    payload: str
    signature: str


class HitAuthority:
    """Seal trusted test-executor evidence with an injected, process-shared test key."""

    def __init__(self, key: bytes) -> None:
        if not isinstance(key, bytes) or len(key) < 32:
            raise ValueError("isolated hit key must contain at least 32 bytes")
        self._key = key

    @property
    def authority_id(self) -> str:
        """Identify the configured issuer without persisting its signing key."""
        return hmac.digest(self._key, b"isolated-d2-authority/1", "sha256").hex()

    def issue(self, kit: CombatSkillKitV2, runtime_trace: dict, hit: HitEvidence) -> SignedHit:
        """Bind a genuine D1 trace and a supplied hit verdict in the trusted caller."""
        _check_compiled_scope(kit, hit)
        payloads = [
            item for item in runtime_trace.get("damage_intents", ())
            if item["intent_id"] == hit.intent_id
        ]
        if len(payloads) != 1:
            raise SettlementError("D1_INTENT_UNAVAILABLE")
        try:
            with localcontext(Context(prec=EVIDENCE_DECIMAL_PRECISION)):
                intent = DamageIntentV1.model_validate(payloads[0])
        except ValidationError as error:
            raise SettlementError("INVALID_D1_INTENT") from error
        if intent.target_id in _GROUP_TARGETS:
            raise SettlementError("GAP_UNSUPPORTED_TARGET_SCOPE")
        if (
            intent.actor_id != kit.character_id or intent.owner_actor_id != intent.actor_id
            or intent.source_event_type != "direct_hit"
        ):
            raise SettlementError("GAP_UNSUPPORTED_ACTION")
        for field in (
            "skill_slot", "skill_mode_id", "skill_execution_id", "source_action_id",
            "damage_action_id", "application_id",
        ):
            if getattr(intent, field) != getattr(hit, field):
                raise SettlementError("HIT_BINDING_MISMATCH")

        evidence = AuthorizedApplication(
            kit_digest=skillkit_digest(kit), intent=intent, hit=hit,
            spend=_spend_evidence(intent, runtime_trace),
        )
        payload = _canonical_json(evidence.model_dump())
        return SignedHit(payload, self._sign(payload))

    def verify(self, signed: SignedHit) -> AuthorizedApplication:
        """Verify the original issuer before accepting the intent or verdict."""
        if (
            not isinstance(signed, SignedHit) or not isinstance(signed.payload, str)
            or not isinstance(signed.signature, str) or not signed.signature.isascii()
            or not hmac.compare_digest(self._sign(signed.payload), signed.signature)
        ):
            raise SettlementError("UNTRUSTED_HIT_EVIDENCE")
        try:
            with localcontext(Context(prec=EVIDENCE_DECIMAL_PRECISION)):
                return AuthorizedApplication.model_validate_json(signed.payload)
        except ValidationError as error:
            raise SettlementError("UNTRUSTED_HIT_EVIDENCE") from error

    def _sign(self, payload: str) -> str:
        return self._mac(b"isolated-d2-hit/1", payload)

    def _attack_attributes_mac(self, battle_id: str, entity: BattleEntity) -> str:
        """Authenticate the attributes written by trusted setup and revision updates."""
        payload = _canonical_json((
            battle_id, entity.entity_id, entity.runtime_id, entity.side,
            entity.attack_revision, entity.atk_milli,
        ))
        return self._mac(b"isolated-d2-entity-attack/1", payload)

    def _admission_snapshot_mac(
        self, evidence: AuthorizedApplication, attack: AttackSnapshot, rule_version: str,
    ) -> str:
        """Bind authenticated battle attributes to the specific admitted hit."""
        # The verified D1 fingerprint includes the entire Hit identity and spend
        # evidence. The source and rule are part of the snapshot authorization.
        payload = _canonical_json((
            evidence.fingerprint, rule_version, "BATTLE_ENTITY_ATTACK", attack.model_dump(),
        ))
        return self._mac(b"isolated-d2-admission-attack/1", payload)

    def _mac(self, domain: bytes, payload: str) -> str:
        return hmac.digest(self._key, domain + b"\0" + payload.encode("utf-8"), "sha256").hex()


def _check_compiled_scope(kit: CombatSkillKitV2, hit: HitEvidence) -> None:
    # Inspect the actual selector. A concrete alias on a group intent is not a
    # valid single-target binding. D1 owns all runtime condition evaluation.
    skill = kit.skills[hit.skill_slot]
    if hit.skill_slot not in _DIRECT_SLOTS or skill.status != "DEFINED":
        raise SettlementError("GAP_UNSUPPORTED_ACTION")
    selectors = []
    if kit.mechanic_program is not None:
        for rule in kit.mechanic_program.rules:
            if rule.event_type != "direct_hit":
                continue
            for operation in rule.operations:
                damage = operation.dynamic_damage
                effect = operation.effect
                if damage and damage.damage_action_id == hit.damage_action_id:
                    if (damage.skill_slot, damage.skill_mode_id) != (hit.skill_slot, hit.skill_mode_id):
                        raise SettlementError("HIT_BINDING_MISMATCH")
                    selectors.append(damage.target)
                if effect and effect.effect_id == hit.damage_action_id and effect.effect_type == "damage":
                    selectors.append(effect.target)
    elif kit.execution_backend == "legacy":
        direct = [
            effect for effect in skill.effects
            if effect.event == "direct_hit" and effect.operation == "deal_damage"
        ]
        selectors = [effect.target for effect in direct if effect.effect_id == hit.damage_action_id]
        if not direct and hit.damage_action_id == f"{hit.skill_slot}-direct":
            # Older slots can bind one explicit multiplier; multi-hit sums
            # cannot enter because D1 never emits a bound intent for them.
            if isinstance(skill.source_details.get("multiplier_key"), str):
                selectors.append("event_target")
    if not selectors:
        raise SettlementError("D1_ACTION_UNAVAILABLE")
    if len(selectors) != 1 or selectors[0] not in _SINGLE_TARGETS:
        raise SettlementError("GAP_UNSUPPORTED_TARGET_SCOPE")


def _spend_evidence(intent: DamageIntentV1, trace: dict) -> MechanicSpendReceiptV1 | None:
    scaling = intent.scaling
    if scaling is None:
        return None
    matches = [
        item for item in trace.get("spend_receipts", ()) if item["receipt_id"] == scaling.receipt_id
    ]
    if len(matches) != 1:
        raise SettlementError("UNVERIFIED_SPEND_RECEIPT")
    try:
        with localcontext(Context(prec=EVIDENCE_DECIMAL_PRECISION)):
            receipt = MechanicSpendReceiptV1.model_validate(matches[0])
    except ValidationError as error:
        raise SettlementError("UNVERIFIED_SPEND_RECEIPT") from error
    if (
        receipt.actor_id != intent.actor_id or receipt.skill_slot != intent.skill_slot
        or receipt.skill_mode_id != intent.skill_mode_id
        or receipt.skill_execution_id != intent.skill_execution_id
        or receipt.source_action_id != intent.source_action_id
        or receipt.resource_id != scaling.resource_id or receipt.actual_spent != scaling.actual_spent
        or receipt.event_id != scaling.spend_event_id or receipt.committed_at_ms > intent.at_ms
    ):
        raise SettlementError("UNVERIFIED_SPEND_RECEIPT")
    return receipt


def _canonical_json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=_decimal_json, allow_nan=False)


def _decimal_parts(value: Decimal) -> tuple[list[int], int]:
    if not value.is_finite() or value < 0:
        raise SettlementError("INVALID_NUMERIC_VALUE")
    if value.is_zero():
        return [0], 0
    _, digits, exponent = value.as_tuple()
    significant = list(digits)
    # Removing zeroes exactly avoids ambient Decimal context rounding in
    # signatures and treats, for example, 650.0 and 650 as the same value.
    while significant[-1] == 0:
        significant.pop()
        exponent += 1
    return significant, exponent


def _decimal_json(value: Decimal) -> str:
    if not isinstance(value, Decimal):
        raise TypeError(f"Cannot encode {type(value).__name__}")
    digits, exponent = _decimal_parts(value)
    return "".join(map(str, digits)) + (f"e{exponent}" if exponent else "")


def skillkit_digest(kit: CombatSkillKitV2) -> str:
    """Pin the exact compiled or historical SkillKit used by D1."""
    return hashlib.sha256(_canonical_json(kit.model_dump(mode="json")).encode("utf-8")).hexdigest()


def settlement_identity(kind: str, *identity: str | int) -> str:
    return f"{kind}:" + hashlib.sha256(_canonical_json(identity).encode("utf-8")).hexdigest()


def require_test_rule(rule_version: str) -> None:
    if rule_version != TEST_RULE_VERSION:
        raise SettlementError("GAP_UNSUPPORTED_RULESET")


def multiplier_micropct(intent: DamageIntentV1) -> int:
    if intent.unit != "percent_atk":
        raise SettlementError("GAP_UNSUPPORTED_UNIT")
    digits, exponent = _decimal_parts(intent.multiplier)
    exponent += MULTIPLIER_DECIMAL_PLACES
    if exponent < 0:
        raise SettlementError("UNSUPPORTED_NUMERIC_PRECISION")
    if len(digits) + exponent > 19:
        raise SettlementError("NUMERIC_OUT_OF_RANGE")
    result = int("".join(map(str, digits))) * 10**exponent
    if result > MAX_SQLITE_INT:
        raise SettlementError("NUMERIC_OUT_OF_RANGE")
    return result


def calculate_raw_damage(atk_milli: int, micropct: int, *, rule_version: str) -> int:
    """Test ATK × percentage, using one half-up rounding to a milli-HP."""
    require_test_rule(rule_version)
    if type(atk_milli) is not int or type(micropct) is not int:
        raise SettlementError("INVALID_NUMERIC_VALUE")
    if not 0 <= atk_milli <= MAX_SQLITE_INT or not 0 <= micropct <= MAX_SQLITE_INT:
        raise SettlementError("NUMERIC_OUT_OF_RANGE")
    denominator = 100 * 10**MULTIPLIER_DECIMAL_PLACES
    raw = (atk_milli * micropct + denominator // 2) // denominator
    if raw > MAX_SQLITE_INT:
        raise SettlementError("NUMERIC_OUT_OF_RANGE")
    return raw


class SettlementReceipt(_Record):
    """One committed D2 application, including zero-HP-mutation outcomes."""

    schema_version: Literal["isolated-d2-receipt/1.0"] = "isolated-d2-receipt/1.0"
    rule_version: Literal["d2-test-atk-percent/1.0"] = TEST_RULE_VERSION
    rule_approval: Literal["PROPOSED_TEST_ONLY"] = TEST_RULE_APPROVAL
    hp_units_per_point: Literal[1000] = HP_UNITS_PER_POINT
    multiplier_decimal_places: Literal[6] = MULTIPLIER_DECIMAL_PLACES
    rounding: Literal["ROUND_HALF_UP"] = "ROUND_HALF_UP"
    receipt_id: Id
    evidence_digest: Id
    kit_digest: Id
    hit: HitEvidence
    attack: AttackSnapshot
    spend_receipt_id: Id | None = None
    multiplier_micropct: Count
    status: Literal[
        "APPLIED", "MISS", "NO_DAMAGE", "SKIPPED_SOURCE_INACTIVE", "SKIPPED_TARGET_INACTIVE",
        "SKIPPED_TARGET_INELIGIBLE", "SKIPPED_TARGET_HP_ZERO",
    ]
    raw_milli: Count | None
    applied_milli: Count
    overkill_milli: Count | None
    hp_before_milli: Count
    hp_after_milli: Count
    max_hp_milli: Count
    hp_revision_before: Count
    hp_revision_after: Count
    event_id: Id | None

    @model_validator(mode="after")
    def check_ledger_values(self) -> SettlementReceipt:
        identity = (self.hit.battle_id, self.hit.intent_id)
        emitted = self.status == "APPLIED"
        has_calculation = self.status in {"APPLIED", "NO_DAMAGE"}
        if (
            (self.hit.outcome == "MISS") != (self.status == "MISS")
            or self.max_hp_milli == 0 or self.hp_before_milli > self.max_hp_milli
            or self.hp_after_milli != self.hp_before_milli - self.applied_milli
            or self.hp_revision_after != self.hp_revision_before + int(emitted)
            or emitted != (self.applied_milli > 0)
            or has_calculation != (self.raw_milli is not None)
            or has_calculation != (self.overkill_milli is not None)
            or self.receipt_id != settlement_identity("d2-receipt-v1", *identity)
            or self.event_id != (settlement_identity("d2-damage-v1", *identity) if emitted else None)
        ):
            raise ValueError("D2 receipt has inconsistent HP mutation or event identity")
        if self.raw_milli is not None and (
            self.raw_milli != calculate_raw_damage(
                self.attack.atk_milli, self.multiplier_micropct, rule_version=self.rule_version,
            )
            or self.applied_milli != min(self.raw_milli, self.hp_before_milli)
            or self.overkill_milli != self.raw_milli - self.applied_milli
        ):
            raise ValueError("D2 receipt differs from the test formula or HP clamp")
        return self

    def damage_event(self) -> dict | None:
        """Project proof of HP mutation only from a committed APPLIED receipt."""
        if self.status != "APPLIED":
            return None
        return {
            "event_type": "damage_settled",
            "event_id": self.event_id,
            "receipt_id": self.receipt_id,
            "battle_id": self.hit.battle_id,
            "settlement_seq": self.hit.settlement_seq,
            "intent_id": self.hit.intent_id,
            "hit_id": self.hit.hit_id,
            "attacker_id": self.hit.attacker_id,
            "target_id": self.hit.target_id,
            "damage_action_id": self.hit.damage_action_id,
            "applied_milli": self.applied_milli,
            "hp_before_milli": self.hp_before_milli,
            "hp_after_milli": self.hp_after_milli,
            "rule_version": self.rule_version,
            "rule_approval": self.rule_approval,
        }


def resolve_damage(
    evidence: AuthorizedApplication,
    attack: AttackSnapshot,
    source: BattleEntity,
    target: BattleEntity,
    *,
    rule_version: str,
) -> SettlementReceipt:
    """Calculate the result against current HP. Persistence owns the commit."""
    require_test_rule(rule_version)
    hit = evidence.hit
    micropct = multiplier_micropct(evidence.intent)
    raw = None
    applied = 0
    if hit.outcome == "MISS":
        status = "MISS"
    elif not source.present or source.hp_milli == 0:
        status = "SKIPPED_SOURCE_INACTIVE"
    elif not target.present:
        status = "SKIPPED_TARGET_INACTIVE"
    elif not target.targetable:
        status = "SKIPPED_TARGET_INELIGIBLE"
    elif target.hp_milli == 0:
        status = "SKIPPED_TARGET_HP_ZERO"
    else:
        raw = calculate_raw_damage(attack.atk_milli, micropct, rule_version=rule_version)
        applied = min(raw, target.hp_milli)
        status = "APPLIED" if applied else "NO_DAMAGE"

    revision_after = target.hp_revision + int(applied > 0)
    if revision_after > MAX_SQLITE_INT:
        raise SettlementError("NUMERIC_OUT_OF_RANGE")
    identity = (hit.battle_id, hit.intent_id)
    return SettlementReceipt(
        receipt_id=settlement_identity("d2-receipt-v1", *identity),
        evidence_digest=evidence.fingerprint,
        kit_digest=evidence.kit_digest,
        hit=hit,
        attack=attack,
        spend_receipt_id=evidence.spend.receipt_id if evidence.spend else None,
        multiplier_micropct=micropct,
        status=status,
        raw_milli=raw,
        applied_milli=applied,
        overkill_milli=raw - applied if raw is not None else None,
        hp_before_milli=target.hp_milli,
        hp_after_milli=target.hp_milli - applied,
        max_hp_milli=target.max_hp_milli,
        hp_revision_before=target.hp_revision,
        hp_revision_after=revision_after,
        event_id=settlement_identity("d2-damage-v1", *identity) if applied else None,
    )

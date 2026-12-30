"""Validate isolated D2 against real D1 traces and durable battle state."""

import json
import multiprocessing
import os
import sqlite3
from contextlib import closing, contextmanager
from copy import deepcopy
from dataclasses import dataclass, replace
from decimal import Context, localcontext
from pathlib import Path
from secrets import token_bytes

import pytest
from pydantic import ValidationError

from character_intelligence.combat_skillkit_v2 import CombatSkillKitV2
from combat_semantics.damage_intent import DamageIntentV1
from combat_semantics.damage_settlement import (
    MAX_SQLITE_INT,
    TEST_RULE_VERSION,
    BattleEntity,
    HitAuthority,
    HitEvidence,
    SettlementError,
    SettlementReceipt,
    calculate_raw_damage,
    settlement_identity,
)
from persistence.battle_settlement_store import BattleSettlementStore


def _fixed_trace(*ratios, slot="e", target_scope="event_target", unit="ATK_PERCENT", order=None):
    """Use the real legacy adapter to bind fixed damage to its explicit D1 actions."""
    # Spawned settlement workers do not import the Studio authoring services.
    from test_combat_mechanism_integrity import kit as legacy_kit
    from web.services.combat_designer import simulate_combat_skillkits

    payload = legacy_kit().model_dump(mode="json")
    payload["skills"][slot].update({
        "status": "DEFINED",
        "name": "Isolated direct action",
        "cooldown_seconds": None,
        "effects": [
            {
                "effect_id": f"fixed_{index}", "event": "direct_hit", "operation": "deal_damage",
                "target": target_scope, "amount": ratio, "unit": unit,
                "source": {"source_skill_id": f"historical_{slot}"},
            }
            for index, ratio in enumerate(ratios, 1)
        ],
    })
    kit = CombatSkillKitV2.model_validate(payload)
    events = []
    for index, action in enumerate(order or range(1, len(ratios) + 1), 1):
        cast = f"cast-{index}"
        events.extend([
            {"kind": "use_skill", "at_ms": 2 * index, "actor_id": kit.character_id,
             "skill_id": slot, "source_action_id": cast},
            {"kind": "direct_hit", "at_ms": 2 * index + 1, "source_action_id": cast,
             "target_id": "enemy", "legal": True,
             "damage_application": {"damage_action_id": f"fixed_{action}", "application_id": f"part-{index}"}},
        ])
    trace = simulate_combat_skillkits(
        [kit], events, team_rules={}, initial_active_actor_id=kit.character_id,
        initial_support_meter=0, constellations={},
    )
    return kit, trace


@dataclass
class IsolatedBattle:
    store: BattleSettlementStore
    authority: HitAuthority
    kit: CombatSkillKitV2
    trace: dict
    battle_id: str = "test-battle"

    def hit(self, index=0, *, outcome="HIT", **changes):
        intent = self.trace["damage_intents"][index]
        values = dict(
            battle_id=self.battle_id, intent_id=intent["intent_id"],
            hit_id=f"hit-{index + 1}", attacker_id="player-1", target_id="enemy-1",
            settlement_seq=index + 1, attack_revision=0, outcome=outcome,
            skill_execution_id=intent["skill_execution_id"], source_action_id=intent["source_action_id"],
            damage_action_id=intent["damage_action_id"], application_id=intent["application_id"],
            skill_slot=intent["skill_slot"], skill_mode_id=intent["skill_mode_id"],
        )
        values.update(changes)
        return HitEvidence(**values)

    def admit(self, index=0, *, outcome="HIT", **changes):
        hit = self.hit(index, outcome=outcome, **changes)
        evidence = self.authority.issue(self.kit, self.trace, hit)
        return evidence, self.store.admit(evidence)


def _create_battle(
    store, kit, battle_id, *, atk=100_000, hp=800_000, rule_version=TEST_RULE_VERSION, target_id="enemy-1",
):
    store.create_battle(
        battle_id, kit, rule_version=rule_version, entities=[
            BattleEntity(entity_id="player-1", runtime_id=kit.character_id, side="player",
                         atk_milli=atk, hp_milli=100_000, max_hp_milli=100_000),
            BattleEntity(entity_id=target_id, runtime_id="enemy", side="enemy",
                         atk_milli=0, hp_milli=hp, max_hp_milli=hp),
        ],
    )


def _battle(tmp_path: Path, kit, trace, *, atk=100_000, hp=800_000, key=None):
    authority = HitAuthority(key or token_bytes(32))
    store = BattleSettlementStore.initialize(tmp_path / "battle.sqlite3", authority=authority)
    result = IsolatedBattle(store, authority, kit, trace)
    _create_battle(store, kit, result.battle_id, atk=atk, hp=hp)
    return result


def test_one_verified_hit_commits_hp_and_one_receipt(tmp_path):
    """Contract case 1, including both the pre-hit HP and persisted result."""
    battle = _battle(tmp_path, *_fixed_trace(150))
    hit = battle.hit()
    assert battle.store.entity(battle.battle_id, "enemy-1").hp_milli == 800_000
    _, attack = battle.admit()
    receipt = battle.store.settle(battle.battle_id, hit.intent_id)

    assert receipt.status == "APPLIED"
    assert receipt.attack == attack
    assert receipt.raw_milli == receipt.applied_milli == 150_000
    assert (receipt.hp_before_milli, receipt.hp_after_milli) == (800_000, 650_000)
    assert battle.store.entity(battle.battle_id, "enemy-1").hp_revision == 1
    assert battle.store.receipt(battle.battle_id, hit.intent_id) == receipt
    event, = battle.store.events(battle.battle_id)
    assert (event["intent_id"], event["hit_id"]) == (hit.intent_id, hit.hit_id)


def test_equivalent_redelivery_returns_original_state_and_receipt(tmp_path):
    battle = _battle(tmp_path, *_fixed_trace(150))
    _, attack = battle.admit()
    hit = battle.hit()
    first = battle.store.settle(battle.battle_id, hit.intent_id)
    # The adapter can redeliver a D1 event under a different envelope.
    redelivery = deepcopy(battle.trace)
    redelivery["damage_intents"][0].update(source_event_id="retry", at_ms=99, sequence=15, multiplier="150.000")
    assert battle.store.admit(battle.authority.issue(battle.kit, redelivery, hit)) == attack
    assert battle.store.settle(battle.battle_id, hit.intent_id) == first
    assert battle.store.entity(battle.battle_id, "enemy-1").hp_revision == 1
    assert len(battle.store.events(battle.battle_id)) == 1


def _process_settlement(path, key, battle_id, intent_id, start, results):
    """Pickled Windows spawn entry point. All state is read from the battle file."""
    start.wait(timeout=20)
    store = BattleSettlementStore(path, authority=HitAuthority(key))
    try:
        output = store.settle(battle_id, intent_id).model_dump_json()
    except SettlementError as error:
        results.put((os.getpid(), intent_id, error.code, None))
    else:
        results.put((os.getpid(), intent_id, "OK", output))


@contextmanager
def _workers(*processes):
    try:
        for process in processes:
            process.start()
        yield
    finally:
        for process in processes:
            if process.pid is not None:
                if process.is_alive():
                    process.terminate()
                process.join(5)
                process.close()


def _race(battle, key, *intents):
    context = multiprocessing.get_context("spawn")
    start = context.Barrier(len(intents) + 1)
    with closing(context.Queue()) as results:
        workers = [
            context.Process(
                target=_process_settlement,
                args=(battle.store.path, key, battle.battle_id, intent, start, results),
            )
            for intent in intents
        ]
        with _workers(*workers):
            start.wait(timeout=20)
            replies = [results.get(timeout=20) for _ in workers]
            for worker in workers:
                worker.join(10)
                assert worker.exitcode == 0
    assert len({reply[0] for reply in replies}) == len(workers)
    return replies


def test_independent_processes_commit_same_intent_once(tmp_path):
    key = token_bytes(32)
    battle = _battle(tmp_path, *_fixed_trace(150), key=key)
    battle.admit()
    hit = battle.hit()
    replies = _race(battle, key, hit.intent_id, hit.intent_id)
    assert [reply[2] for reply in replies] == ["OK", "OK"]
    assert replies[0][3] == replies[1][3]
    assert battle.store.receipt(battle.battle_id, hit.intent_id) == SettlementReceipt.model_validate_json(replies[0][3])
    target = battle.store.entity(battle.battle_id, "enemy-1")
    assert (target.hp_milli, target.hp_revision) == (650_000, 1)
    assert len(battle.store.events(battle.battle_id)) == 1


def test_distinct_concurrent_hits_follow_battle_order_without_losing_hp(tmp_path):
    key = token_bytes(32)
    battle = _battle(tmp_path, *_fixed_trace(150, 200), hp=600_000, key=key)
    battle.admit(0)
    battle.admit(1)
    first, second = battle.hit(0), battle.hit(1)
    # Prove an early call cannot advance; then race both in two other processes.
    with pytest.raises(SettlementError, match="WAIT_PREDECESSOR") as pending:
        battle.store.settle(battle.battle_id, second.intent_id)
    assert pending.value.retryable
    assert battle.store.entity(battle.battle_id, "enemy-1").hp_milli == 600_000
    replies = _race(battle, key, second.intent_id, first.intent_id)
    returned = {intent: status for _, intent, status, _ in replies}
    assert returned[first.intent_id] == "OK"
    assert returned[second.intent_id] in {"OK", "WAIT_PREDECESSOR"}
    one = battle.store.settle(battle.battle_id, first.intent_id)
    two = battle.store.settle(battle.battle_id, second.intent_id)
    assert (one.hp_before_milli, one.hp_after_milli, two.hp_before_milli, two.hp_after_milli) == (
        600_000, 450_000, 450_000, 250_000,
    )
    assert (one.hp_revision_after, two.hp_revision_after) == (1, 2)
    assert [event["event_id"] for event in battle.store.events(battle.battle_id)] == [one.event_id, two.event_id]

    independent = replace(battle, battle_id="second-battle")
    _create_battle(battle.store, battle.kit, independent.battle_id)
    independent.admit()
    other = battle.store.settle(independent.battle_id, first.intent_id)
    assert first.intent_id == other.hit.intent_id and other.receipt_id != one.receipt_id


@pytest.mark.parametrize(("changes", "reason"), [
    ({"battle_id": "unknown-battle"}, "BATTLE_UNKNOWN"),
    ({"attacker_id": "unregistered"}, "ATTACKER_UNKNOWN"),
    ({"target_id": "different-battle-entity"}, "TARGET_UNKNOWN"),
    ({"target_id": "player-1"}, "ENTITY_BINDING_MISMATCH"),
])
def test_invalid_entity_binding_never_reserves_a_settlement_position(tmp_path, changes, reason):
    battle = _battle(tmp_path, *_fixed_trace(150))
    _create_battle(battle.store, battle.kit, "different-battle", target_id="different-battle-entity")
    with pytest.raises(SettlementError, match=reason):
        battle.admit(**changes)
    assert battle.store.receipt(battle.battle_id, battle.hit().intent_id) is None
    assert battle.store.events(battle.battle_id) == []
    assert battle.store.entity(battle.battle_id, "enemy-1").hp_milli == 800_000
    battle.admit()
    assert battle.store.settle(battle.battle_id, battle.hit().intent_id).applied_milli == 150_000


@pytest.mark.parametrize(("entity", "leave", "status"), [
    ("enemy-1", True, "SKIPPED_TARGET_INACTIVE"),
    ("enemy-1", False, "SKIPPED_TARGET_INELIGIBLE"),
    ("player-1", True, "SKIPPED_SOURCE_INACTIVE"),
])
def test_valid_hit_admitted_before_entity_invalidation_keeps_terminal_receipt(tmp_path, entity, leave, status):
    battle = _battle(tmp_path, *_fixed_trace(150))
    battle.admit()
    battle.store.invalidate_entity(battle.battle_id, entity, leave_battle=leave)
    hit = battle.hit()
    receipt = battle.store.settle(battle.battle_id, hit.intent_id)
    assert (receipt.status, receipt.applied_milli, receipt.hp_revision_after) == (status, 0, 0)
    assert receipt.hp_before_milli == receipt.hp_after_milli == 800_000
    assert battle.store.events(battle.battle_id) == []
    assert battle.store.settle(battle.battle_id, hit.intent_id) == receipt


def test_later_hit_reads_defeat_caused_by_previous_commit(tmp_path):
    battle = _battle(tmp_path, *_fixed_trace(650, 200), hp=50_000)
    for index in range(2):
        battle.admit(index)
    first, second = (battle.store.settle(battle.battle_id, battle.hit(i).intent_id) for i in range(2))
    assert first.hp_after_milli == 0 and first.overkill_milli == 600_000
    assert (second.status, second.applied_milli, second.hp_revision_after) == ("SKIPPED_TARGET_HP_ZERO", 0, 1)
    assert len(battle.store.events(battle.battle_id)) == 1


def test_tampered_d1_payload_and_hit_verdict_are_rejected_before_admission(tmp_path):
    battle = _battle(tmp_path, *_fixed_trace(150))
    hit = battle.hit()
    signed = battle.authority.issue(battle.kit, battle.trace, hit)
    modified_intent = json.loads(signed.payload)
    modified_intent["intent"]["base"]["effective_value"] = "700"
    modified_intent["intent"]["multiplier"] = "700"
    # A self-consistent forgery can pass D1 shape validation with the same ID.
    assert DamageIntentV1.model_validate(modified_intent["intent"]).intent_id == hit.intent_id
    modified_hit = json.loads(signed.payload)
    modified_hit["hit"]["outcome"] = "MISS"
    for payload in (modified_intent, modified_hit):
        with pytest.raises(SettlementError, match="UNTRUSTED_HIT_EVIDENCE"):
            battle.store.admit(replace(signed, payload=json.dumps(payload)))
    with pytest.raises(SettlementError, match="HIT_BINDING_MISMATCH"):
        battle.authority.issue(battle.kit, battle.trace, battle.hit(skill_execution_id="another-execution"))
    other_authority = HitAuthority(token_bytes(32))
    forged = other_authority.issue(battle.kit, battle.trace, battle.hit(outcome="MISS"))
    wrong_issuer = BattleSettlementStore(battle.store.path, authority=other_authority)
    with pytest.raises(SettlementError, match="UNTRUSTED_HIT_AUTHORITY"):
        wrong_issuer.admit(forged)
    with pytest.raises(SettlementError, match="UNADMITTED_INTENT"):
        battle.store.settle(battle.battle_id, hit.intent_id)
    assert battle.store.entity(battle.battle_id, "enemy-1").hp_revision == 0
    battle.store.admit(signed)
    conflict = battle.authority.issue(battle.kit, battle.trace, battle.hit(outcome="MISS"))
    with pytest.raises(SettlementError, match="INTENT_CONFLICT"):
        battle.store.admit(conflict)
    assert battle.store.settle(battle.battle_id, hit.intent_id).status == "APPLIED"


def _assert_no_settlement(battle, intent_id):
    target = battle.store.entity(battle.battle_id, "enemy-1")
    assert (target.hp_milli, target.hp_revision) == (800_000, 0)
    assert battle.store.receipt(battle.battle_id, intent_id) is None
    assert battle.store.events(battle.battle_id) == []


def test_review_snapshot_with_altered_atk_is_refused(tmp_path):
    """Use the review's stored invalid specimen, including its matching legacy ID."""
    battle = _battle(tmp_path, *_fixed_trace(150))
    _, original = battle.admit()
    hit = battle.hit()
    assert original.atk_milli == 100_000
    assert hit.intent_id == "damage_intent_v1:d83dd897928691e92b1993a3292c714b196fe7813cdbf1a0417cc57f6eb62bd9"
    review_snapshot = {
        # Recompute the ordinary deterministic snapshot ID for the forged data.
        "snapshot_id": settlement_identity("d2-atk-v1", hit.battle_id, hit.intent_id, 200_000, 0),
        "attacker_id": "player-1",
        "attribute_revision": 0,
        "atk_milli": 200_000,
    }
    assert review_snapshot["snapshot_id"] == (
        "d2-atk-v1:faa70487d74824cce32e083c1bb15e002a0b324f9a487c3d971fcaf9fdd67c6b"
    )
    with closing(sqlite3.connect(battle.store.path, isolation_level=None)) as db:
        db.execute(
            "UPDATE d2_applications SET attack_json = ? WHERE battle_id = ? AND intent_id = ?",
            (json.dumps(review_snapshot), battle.battle_id, hit.intent_id),
        )
    reopened = BattleSettlementStore(battle.store.path, authority=battle.authority)
    with pytest.raises(SettlementError, match="SETTLEMENT_STORE_INTEGRITY"):
        reopened.settle(battle.battle_id, hit.intent_id)
    _assert_no_settlement(battle, hit.intent_id)


def test_malformed_attack_snapshot_is_a_store_integrity_error(tmp_path):
    battle = _battle(tmp_path, *_fixed_trace(150))
    hit = battle.hit()
    battle.admit()
    with closing(sqlite3.connect(battle.store.path, isolation_level=None)) as db:
        db.execute(
            "UPDATE d2_applications SET attack_json = ? WHERE battle_id = ? AND intent_id = ?",
            ('{"atk_milli":"not-a-number"}', battle.battle_id, hit.intent_id),
        )
    with pytest.raises(SettlementError, match="SETTLEMENT_STORE_INTEGRITY"):
        battle.store.settle(battle.battle_id, hit.intent_id)
    _assert_no_settlement(battle, hit.intent_id)


@pytest.mark.parametrize(("field", "value"), [
    ("attribute_revision", 1),
    ("hit_id", "another-hit"),
    ("intent_id", "another-intent"),
    ("application_id", "another-application"),
    ("attacker_id", "another-attacker"),
    ("target_id", "another-target"),
    ("battle_id", "another-battle"),
])
def test_persisted_admission_binding_fields_cannot_change(tmp_path, field, value):
    battle = _battle(tmp_path, *_fixed_trace(150))
    signed, original = battle.admit()
    hit = battle.hit()
    if field == "attribute_revision":
        column = "attack_json"
        changed = {**original.model_dump(), field: value}
        reason = "SETTLEMENT_STORE_INTEGRITY"
    else:
        column = "evidence_json"
        changed = json.loads(signed.payload)
        changed["hit"][field] = value
        reason = "UNTRUSTED_HIT_EVIDENCE"
    with closing(sqlite3.connect(battle.store.path, isolation_level=None)) as db:
        db.execute(
            f"UPDATE d2_applications SET {column} = ? WHERE battle_id = ? AND intent_id = ?",
            (json.dumps(changed), battle.battle_id, hit.intent_id),
        )
    with pytest.raises(SettlementError, match=reason):
        battle.store.settle(battle.battle_id, hit.intent_id)
    _assert_no_settlement(battle, hit.intent_id)


def test_authenticated_snapshot_cannot_be_reused_for_another_application(tmp_path):
    battle = _battle(tmp_path, *_fixed_trace(150, 150))
    battle.admit(0)
    battle.admit(1)
    first = battle.hit(0).intent_id
    second = battle.hit(1).intent_id
    with closing(sqlite3.connect(battle.store.path, isolation_level=None)) as db:
        db.execute(
            """UPDATE d2_applications SET admission_snapshot_mac = (
                       SELECT admission_snapshot_mac FROM d2_applications WHERE battle_id = ? AND intent_id = ?
                   ) WHERE battle_id = ? AND intent_id = ?""",
            (battle.battle_id, first, battle.battle_id, second),
        )
    assert battle.store.settle(battle.battle_id, first).applied_milli == 150_000
    with pytest.raises(SettlementError, match="SETTLEMENT_STORE_INTEGRITY"):
        battle.store.settle(battle.battle_id, second)
    assert battle.store.receipt(battle.battle_id, second) is None
    target = battle.store.entity(battle.battle_id, "enemy-1")
    assert (target.hp_milli, target.hp_revision) == (650_000, 1)
    assert len(battle.store.events(battle.battle_id)) == 1


def test_admission_cannot_authorize_unverified_entity_attack_attributes(tmp_path):
    battle = _battle(tmp_path, *_fixed_trace(150))
    hit = battle.hit()
    signed = battle.authority.issue(battle.kit, battle.trace, hit)
    with closing(sqlite3.connect(battle.store.path, isolation_level=None)) as db:
        db.execute(
            "UPDATE d2_entities SET atk_milli = 200000 WHERE battle_id = ? AND entity_id = ?",
            (battle.battle_id, hit.attacker_id),
        )
    with pytest.raises(SettlementError, match="SETTLEMENT_STORE_INTEGRITY"):
        battle.store.admit(signed)
    with pytest.raises(SettlementError, match="UNADMITTED_INTENT"):
        battle.store.settle(battle.battle_id, hit.intent_id)
    _assert_no_settlement(battle, hit.intent_id)


def test_distinct_hits_keep_their_authenticated_attack_revisions(tmp_path):
    battle = _battle(tmp_path, *_fixed_trace(150, 150))
    _, first = battle.admit(0)
    battle.store.update_attack(battle.battle_id, "player-1", atk_milli=200_000, expected_revision=0)
    _, second = battle.admit(1, attack_revision=1)
    reopened = BattleSettlementStore(battle.store.path, authority=battle.authority)
    original, updated = (
        reopened.settle(battle.battle_id, battle.hit(index).intent_id) for index in range(2)
    )
    assert (original.attack, updated.attack) == (first, second)
    assert (first.attribute_revision, second.attribute_revision) == (0, 1)
    assert (first.atk_milli, second.atk_milli) == (100_000, 200_000)
    assert (original.applied_milli, updated.applied_milli) == (150_000, 300_000)
    assert (original.hp_after_milli, updated.hp_after_milli) == (650_000, 350_000)


def test_unsigned_v1_snapshot_store_is_preserved_and_refused(tmp_path):
    path = tmp_path / "unsigned-d2-v1.sqlite3"
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.execute("PRAGMA application_id = 0x44325331")
        db.execute("PRAGMA user_version = 1")
        db.execute("CREATE TABLE d2_applications (attack_json TEXT NOT NULL)")
        db.execute("INSERT INTO d2_applications VALUES (?)", ('{"atk_milli":100000}',))
    original = path.read_bytes()
    store = BattleSettlementStore(path, authority=HitAuthority(token_bytes(32)))
    with pytest.raises(SettlementError, match="UNSIGNED_D2_STORE_V1"):
        store.settle("test-battle", "old-intent")
    with pytest.raises(SettlementError, match="UNSIGNED_D2_STORE_V1"):
        store.events("test-battle")
    assert path.read_bytes() == original


def test_different_action_cannot_claim_the_same_application_even_with_another_intent_id(tmp_path):
    battle = _battle(tmp_path, *_fixed_trace(150, 200, order=(1,)))
    _kit, replacement = _fixed_trace(150, 200, order=(2,))
    conflict = replace(battle, trace=replacement)
    battle.admit()
    assert conflict.hit().intent_id != battle.hit().intent_id
    with pytest.raises(SettlementError, match="INTENT_CONFLICT"):
        conflict.admit(hit_id="another-hit", settlement_seq=2)
    assert battle.store.settle(battle.battle_id, battle.hit().intent_id).applied_milli == 150_000
    _, both = _fixed_trace(150, 200)
    second = replace(battle, trace=both)
    with pytest.raises(SettlementError, match="INTENT_CONFLICT"):
        second.admit(1, hit_id=battle.hit().hit_id)
    second.admit(1)
    assert battle.store.settle(battle.battle_id, second.hit(1).intent_id).hp_after_milli == 450_000


def test_distinct_d1_damage_segments_reuse_one_committed_spend_receipt(tmp_path):
    from combat_semantics.mechanic_interpreter import interpret_mechanic_program
    from test_combat_dynamic_resource_scaling_v1 import _compiled_program, _dynamic_damage_action_ids, _event

    kit, _, _ = _compiled_program(multiple_damage_actions=True)
    events = [_event("activation", "skill_used", 0)]
    for index, action in enumerate(_dynamic_damage_action_ids(kit.mechanic_program), 1):
        events.append(_event(
            f"hit-{index}", "direct_hit", index, target="enemy",
            damage_application={"damage_action_id": action, "application_id": f"part-{index}"},
        ))
    trace = interpret_mechanic_program(kit.mechanic_program, events, initial_resources={"frost_momentum": 3})
    committed_spend, = trace["spend_receipts"]
    battle = _battle(tmp_path, kit, trace, hp=1_000_000)
    battle.admit(0)
    battle.admit(1)
    first, second = (battle.store.settle(battle.battle_id, battle.hit(i).intent_id) for i in range(2))
    assert first.spend_receipt_id == second.spend_receipt_id == committed_spend["receipt_id"]
    assert (first.hp_after_milli, second.hp_after_milli) == (715_000, 430_000)
    assert first.event_id != second.event_id
    assert battle.store.settle(battle.battle_id, battle.hit().intent_id) == first
    assert trace["resources"]["frost_momentum"] == 0 and committed_spend["actual_spent"] == "3"
    assert len(trace["spend_receipts"]) == 1


def test_legacy_fixed_multiplier_settles_without_a_resource_receipt(tmp_path):
    battle = _battle(tmp_path, *_fixed_trace(100), atk=120_000, hp=1_000_000)
    assert battle.trace["damage_intents"][0]["scaling"] is None
    battle.admit()
    result = battle.store.settle(battle.battle_id, battle.hit().intent_id)
    assert (result.hp_before_milli, result.hp_after_milli, result.spend_receipt_id) == (1_000_000, 880_000, None)


def _commit_without_response(path, key, battle_id, intent_id):
    BattleSettlementStore(path, authority=HitAuthority(key)).settle(battle_id, intent_id)
    os._exit(17)


def test_process_exit_after_commit_recovers_original_receipt(tmp_path):
    key = token_bytes(32)
    battle = _battle(tmp_path, *_fixed_trace(150), key=key)
    battle.admit()
    hit = battle.hit()
    worker = multiprocessing.get_context("spawn").Process(
        target=_commit_without_response, args=(battle.store.path, key, battle.battle_id, hit.intent_id),
    )
    with _workers(worker):
        worker.join(20)
        assert worker.exitcode == 17
    reopened = BattleSettlementStore(battle.store.path, authority=HitAuthority(key))
    original = reopened.receipt(battle.battle_id, hit.intent_id)
    assert original is not None and original.hp_after_milli == 650_000
    assert reopened.settle(battle.battle_id, hit.intent_id) == original
    assert reopened.entity(battle.battle_id, "enemy-1").hp_revision == 1
    assert len(reopened.events(battle.battle_id)) == 1


@pytest.mark.parametrize("scope", ["team", "all_enemies"])
def test_group_selector_is_rejected_even_with_a_registered_target_alias(tmp_path, scope):
    _, concrete_trace = _fixed_trace(150)
    group_kit, group_trace = _fixed_trace(150, target_scope=scope)
    battle = _battle(tmp_path, group_kit, concrete_trace)
    assert group_trace["damage_intents"] == []
    for trace in (concrete_trace, group_trace):
        with pytest.raises(SettlementError, match="GAP_UNSUPPORTED_TARGET_SCOPE"):
            battle.authority.issue(group_kit, trace, battle.hit())
    assert battle.store.entity(battle.battle_id, "enemy-1").hp_revision == 0
    assert battle.store.events(battle.battle_id) == []


def test_explicit_miss_has_receipt_without_damage_and_unsigned_trace_cannot_settle(tmp_path):
    battle = _battle(tmp_path, *_fixed_trace(150))
    hit = battle.hit()
    with pytest.raises(SettlementError, match="UNADMITTED_INTENT"):
        battle.store.settle(battle.battle_id, hit.intent_id)
    with pytest.raises(ValidationError):
        battle.hit(outcome="PENDING")
    battle.admit(outcome="MISS")
    miss = battle.store.settle(battle.battle_id, hit.intent_id)
    assert (miss.status, miss.hp_after_milli, miss.hp_revision_after, miss.raw_milli) == ("MISS", 800_000, 0, None)
    assert battle.store.events(battle.battle_id) == []


def test_accepted_attack_snapshot_survives_changes_and_uses_fresh_target_hp(tmp_path):
    battle = _battle(tmp_path, *_fixed_trace(83.333333, 650), atk=120_000, hp=1_000_000)
    battle.admit(0)
    signed_second, pinned = battle.admit(1)
    battle.store.update_attack(battle.battle_id, "player-1", atk_milli=240_000, expected_revision=0)
    reopened = BattleSettlementStore(battle.store.path, authority=battle.authority)
    assert reopened.admit(signed_second) == pinned
    assert reopened.entity(battle.battle_id, "player-1").atk_milli == 240_000
    earlier = reopened.settle(battle.battle_id, battle.hit(0).intent_id)
    later = reopened.settle(battle.battle_id, battle.hit(1).intent_id)
    assert earlier.hp_after_milli == 900_000
    assert (later.attack.atk_milli, later.attack.attribute_revision) == (120_000, 0)
    assert (later.raw_milli, later.hp_before_milli, later.hp_after_milli) == (780_000, 900_000, 120_000)


def test_stale_hit_attribute_revision_does_not_take_a_newer_snapshot(tmp_path):
    battle = _battle(tmp_path, *_fixed_trace(150))
    signed = battle.authority.issue(battle.kit, battle.trace, battle.hit())
    battle.store.update_attack(battle.battle_id, "player-1", atk_milli=200_000, expected_revision=0)
    with pytest.raises(SettlementError, match="STALE_ATTACK_REVISION"):
        battle.store.admit(signed)
    _, current = battle.admit(attack_revision=1)
    assert (current.atk_milli, current.attribute_revision) == (200_000, 1)


@pytest.mark.parametrize(("atk", "ratio", "hp", "expected"), [
    (100_000, 650, 50_000, (650_000, 50_000, 600_000, 0)),
    (10_005, 50, 5_001, (5_003, 5_001, 2, 0)),
    (100_000, 0, 800_000, (0, 0, 0, 800_000)),
])
def test_integer_hp_rounding_and_clamping(tmp_path, atk, ratio, hp, expected):
    battle = _battle(tmp_path, *_fixed_trace(ratio), atk=atk, hp=hp)
    with localcontext(Context(prec=3)):
        battle.admit()
        result = battle.store.settle(battle.battle_id, battle.hit().intent_id)
    assert (result.raw_milli, result.applied_milli, result.overkill_milli, result.hp_after_milli) == expected
    assert result.hp_revision_after == (1 if expected[1] else 0)
    assert len(battle.store.events(battle.battle_id)) == (1 if expected[1] else 0)


def _crash_after_hp_update(path, key, battle_id, intent_id):
    class CrashableStore(BattleSettlementStore):
        def _open(self, mode):
            connection = super()._open(mode)
            if mode == "rw":
                connection.create_function("test_exit_before_receipt", 0, lambda: os._exit(29))
                connection.execute("""
                    CREATE TEMP TRIGGER exit_during_settlement BEFORE UPDATE OF receipt_json ON d2_applications
                    WHEN (
                        SELECT hp_milli FROM d2_entities
                        WHERE battle_id = NEW.battle_id AND entity_id = NEW.target_id
                    ) = 650000
                    BEGIN SELECT test_exit_before_receipt(); END
                """)
            return connection

    CrashableStore(path, authority=HitAuthority(key)).settle(battle_id, intent_id)


def test_process_crash_between_hp_update_and_receipt_rolls_back_both(tmp_path):
    key = token_bytes(32)
    battle = _battle(tmp_path, *_fixed_trace(150), key=key)
    battle.admit()
    intent = battle.hit().intent_id
    worker = multiprocessing.get_context("spawn").Process(
        target=_crash_after_hp_update, args=(battle.store.path, key, battle.battle_id, intent),
    )
    with _workers(worker):
        worker.join(20)
        # The SQLite trigger can reach this exit code only after seeing the new
        # HP inside the same transaction as the yet-to-be-written receipt.
        assert worker.exitcode == 29
    reopened = BattleSettlementStore(battle.store.path, authority=HitAuthority(key))
    target = reopened.entity(battle.battle_id, "enemy-1")
    assert (target.hp_milli, target.hp_revision) == (800_000, 0)
    assert reopened.receipt(battle.battle_id, intent) is None
    assert reopened.events(battle.battle_id) == []
    assert reopened.settle(battle.battle_id, intent).hp_after_milli == 650_000


def test_sqlite_receipt_failure_and_cas_conflict_leave_no_partial_update(tmp_path):
    battle = _battle(tmp_path, *_fixed_trace(150))
    battle.admit()
    intent = battle.hit().intent_id
    faults = (
        ("receipt_fault", "BEFORE UPDATE OF receipt_json ON d2_applications", "ABORT, 'test receipt write failure'",
         "SETTLEMENT_STORE_WRITE_FAILED"),
        ("hp_cas_fault", "BEFORE UPDATE OF hp_milli ON d2_entities", "IGNORE", "SETTLEMENT_WRITE_CONFLICT"),
    )
    with closing(sqlite3.connect(battle.store.path, isolation_level=None)) as db:
        for name, when, fault, reason in faults:
            db.execute(f"CREATE TRIGGER {name} {when} BEGIN SELECT RAISE({fault}); END")
            with pytest.raises(SettlementError, match=reason):
                battle.store.settle(battle.battle_id, intent)
            assert battle.store.entity(battle.battle_id, "enemy-1").hp_milli == 800_000
            assert battle.store.entity(battle.battle_id, "enemy-1").hp_revision == 0
            assert battle.store.receipt(battle.battle_id, intent) is None
            db.execute(f"DROP TRIGGER {name}")
        db.execute("BEGIN IMMEDIATE")
        with pytest.raises(SettlementError, match="SETTLEMENT_STORE_BUSY") as locked:
            battle.store.settle(battle.battle_id, intent)
        assert locked.value.retryable
        db.rollback()
    assert battle.store.settle(battle.battle_id, intent).hp_after_milli == 650_000


@pytest.mark.parametrize(("ratio", "unit", "atk", "reason"), [
    (150, "flat", 100_000, "GAP_UNSUPPORTED_UNIT"),
    (0.0000001, "ATK_PERCENT", 100_000, "UNSUPPORTED_NUMERIC_PRECISION"),
    (650, "ATK_PERCENT", MAX_SQLITE_INT, "NUMERIC_OUT_OF_RANGE"),
])
def test_unsupported_unit_precision_and_overflow_cannot_consume_position(tmp_path, ratio, unit, atk, reason):
    battle = _battle(tmp_path, *_fixed_trace(ratio, unit=unit), atk=atk)
    with pytest.raises(SettlementError, match=reason):
        battle.admit()
    assert battle.store.receipt(battle.battle_id, battle.hit().intent_id) is None
    assert battle.store.entity(battle.battle_id, "enemy-1").hp_revision == 0
    assert battle.store.events(battle.battle_id) == []


def test_rule_version_is_required_and_foreign_database_is_not_initialized(tmp_path):
    kit, trace = _fixed_trace(150)
    battle = _battle(tmp_path, kit, trace)
    for rule in (None, "", "formal", "test-with-shield"):
        with pytest.raises(SettlementError, match="GAP_UNSUPPORTED_RULESET"):
            calculate_raw_damage(100_000, 150_000_000, rule_version=rule)
        with pytest.raises(SettlementError, match="GAP_UNSUPPORTED_RULESET"):
            _create_battle(battle.store, kit, "other", rule_version=rule)
    with pytest.raises(SettlementError, match="NUMERIC_OUT_OF_RANGE"):
        calculate_raw_damage(-1, 150_000_000, rule_version=TEST_RULE_VERSION)
    registered_target = battle.store.entity(battle.battle_id, "enemy-1")
    with pytest.raises(ValidationError, match="shield_milli"):
        BattleEntity.model_validate({**registered_target.model_dump(), "shield_milli": 100_000})
    other_file = tmp_path / "authoring-fixture.sqlite3"
    with closing(sqlite3.connect(other_file)) as db:
        db.execute("CREATE TABLE protected (value INTEGER)")
    original = other_file.read_bytes()
    with pytest.raises(FileExistsError):
        BattleSettlementStore.initialize(other_file, authority=battle.authority)
    with pytest.raises(SettlementError, match="NOT_AN_ISOLATED_SETTLEMENT_STORE"):
        BattleSettlementStore(other_file, authority=battle.authority).settle(battle.battle_id, battle.hit().intent_id)
    assert other_file.read_bytes() == original


def test_switch_and_support_are_not_direct_d2_hits_and_r_requires_an_explicit_action(tmp_path):
    from web.services.combat_designer import simulate_combat_skillkits

    kit, trace = _fixed_trace(150)
    battle = _battle(tmp_path, kit, trace)
    switch = simulate_combat_skillkits(
        [kit], [{"kind": "switch", "at_ms": 0, "actor_id": kit.character_id}],
        team_rules={}, initial_active_actor_id=kit.character_id, initial_support_meter=0, constellations={},
    )
    assert switch["damage_intents"] == []
    with pytest.raises(SettlementError, match="D1_INTENT_UNAVAILABLE"):
        battle.authority.issue(kit, switch, battle.hit())
    for slot in ("support", "r"):
        with pytest.raises(SettlementError, match="GAP_UNSUPPORTED_ACTION"):
            battle.authority.issue(kit, trace, battle.hit(skill_slot=slot))

    r_kit, r_trace = _fixed_trace(100, slot="r")
    r_battle = replace(battle, kit=r_kit, trace=r_trace, battle_id="r-test-battle")
    _create_battle(battle.store, r_kit, r_battle.battle_id)
    r_battle.admit()
    assert battle.store.settle(r_battle.battle_id, r_battle.hit().intent_id).hp_after_milli == 700_000

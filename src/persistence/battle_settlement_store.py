"""SQLite storage for opt-in D2 battles, separate from the Studio authoring database."""

from __future__ import annotations

import hmac
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from pathlib import Path
from time import sleep
from typing import TYPE_CHECKING, Literal

from pydantic import ValidationError

from combat_semantics.damage_settlement import (
    MAX_SQLITE_INT,
    AttackSnapshot,
    AuthorizedApplication,
    BattleEntity,
    HitAuthority,
    SettlementError,
    SettlementReceipt,
    SignedHit,
    calculate_raw_damage,
    multiplier_micropct,
    require_test_rule,
    resolve_damage,
    settlement_identity,
    skillkit_digest,
)

if TYPE_CHECKING:
    from character_intelligence.combat_skillkit_v2 import CombatSkillKitV2


_APPLICATION_ID = 0x44325331  # D2S1
_SCHEMA_VERSION = 2
_BUSY_TIMEOUT_SECONDS = 0.15
_WRITE_ATTEMPTS = 3
_SCHEMA = """
CREATE TABLE d2_battles (
    battle_id TEXT PRIMARY KEY NOT NULL,
    kit_digest TEXT NOT NULL,
    rule_version TEXT NOT NULL,
    authority_id TEXT NOT NULL,
    next_admission INTEGER NOT NULL DEFAULT 1 CHECK (next_admission >= 1),
    next_settlement INTEGER NOT NULL DEFAULT 1 CHECK (next_settlement BETWEEN 1 AND next_admission)
) STRICT;
CREATE TABLE d2_entities (
    battle_id TEXT NOT NULL REFERENCES d2_battles(battle_id),
    entity_id TEXT NOT NULL,
    runtime_id TEXT NOT NULL,
    side TEXT NOT NULL CHECK (side IN ('player','enemy')),
    atk_milli INTEGER NOT NULL CHECK (atk_milli >= 0),
    hp_milli INTEGER NOT NULL CHECK (hp_milli BETWEEN 0 AND max_hp_milli),
    max_hp_milli INTEGER NOT NULL CHECK (max_hp_milli > 0),
    attack_revision INTEGER NOT NULL DEFAULT 0 CHECK (attack_revision >= 0),
    attack_attributes_mac TEXT NOT NULL,
    hp_revision INTEGER NOT NULL DEFAULT 0 CHECK (hp_revision >= 0),
    present INTEGER NOT NULL DEFAULT 1 CHECK (present IN (0, 1)),
    targetable INTEGER NOT NULL DEFAULT 1 CHECK (targetable IN (0, 1)),
    PRIMARY KEY (battle_id, entity_id),
    UNIQUE (battle_id, runtime_id)
) STRICT;
CREATE TABLE d2_applications (
    battle_id TEXT NOT NULL REFERENCES d2_battles(battle_id),
    intent_id TEXT NOT NULL,
    application_key TEXT NOT NULL,
    hit_id TEXT NOT NULL,
    settlement_seq INTEGER NOT NULL CHECK (settlement_seq > 0),
    attacker_id TEXT NOT NULL,
    target_id TEXT NOT NULL,
    evidence_digest TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    signature TEXT NOT NULL,
    attack_json TEXT NOT NULL,
    admission_snapshot_mac TEXT NOT NULL,
    receipt_json TEXT,
    PRIMARY KEY (battle_id, intent_id),
    UNIQUE (battle_id, application_key),
    UNIQUE (battle_id, hit_id),
    UNIQUE (battle_id, settlement_seq),
    FOREIGN KEY (battle_id, attacker_id) REFERENCES d2_entities(battle_id, entity_id),
    FOREIGN KEY (battle_id, target_id) REFERENCES d2_entities(battle_id, entity_id)
) STRICT;
"""


class BattleSettlementStore:
    """Admit verified hits and settle them using one dedicated SQLite file."""

    def __init__(self, path: Path, *, authority: HitAuthority) -> None:
        self.path = Path(path).resolve()
        self._authority = authority

    @classmethod
    def initialize(cls, path: Path, *, authority: HitAuthority) -> BattleSettlementStore:
        """Create a new isolated file. Existing paths cannot be initialized or migrated."""
        store = cls(path, authority=authority)
        with store.path.open("xb"):
            pass
        with closing(sqlite3.connect(store.path, isolation_level=None)) as db:
            db.execute("PRAGMA foreign_keys = ON")
            if db.execute("PRAGMA journal_mode = WAL").fetchone()[0] != "wal":
                raise SettlementError("SETTLEMENT_STORE_DURABILITY_UNAVAILABLE")
            db.execute("PRAGMA synchronous = FULL")
            db.executescript(
                f"BEGIN IMMEDIATE;\n{_SCHEMA}\nPRAGMA application_id = {_APPLICATION_ID};\n"
                f"PRAGMA user_version = {_SCHEMA_VERSION};\nCOMMIT;"
            )
        return store

    def create_battle(
        self, battle_id: str, kit: CombatSkillKitV2, *,
        rule_version: str, entities: Sequence[BattleEntity],
    ) -> None:
        """Pin an explicit test rule and the SkillKit for a new battle namespace."""
        require_test_rule(rule_version)
        players = [entity.runtime_id for entity in entities if entity.side == "player"]
        if (
            not isinstance(battle_id, str) or not 0 < len(battle_id) <= 512
            or players != [kit.character_id] or len(entities) < 2
            or len({entity.entity_id for entity in entities}) != len(entities)
            or len({entity.runtime_id for entity in entities}) != len(entities)
            or any(entity.runtime_id in {"team", "all_enemies"} for entity in entities)
            or any(entity.attack_revision or entity.hp_revision for entity in entities)
        ):
            raise SettlementError("INVALID_BATTLE_BINDING")
        with self._write() as db:
            if db.execute("SELECT 1 FROM d2_battles WHERE battle_id = ?", (battle_id,)).fetchone():
                raise SettlementError("BATTLE_ALREADY_EXISTS")
            db.execute(
                "INSERT INTO d2_battles (battle_id, kit_digest, rule_version, authority_id) VALUES (?, ?, ?, ?)",
                (battle_id, skillkit_digest(kit), rule_version, self._authority.authority_id),
            )
            db.executemany(
                """INSERT INTO d2_entities (
                    battle_id, entity_id, runtime_id, side, atk_milli, hp_milli,
                    max_hp_milli, present, targetable, attack_attributes_mac
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    (battle_id, entity.entity_id, entity.runtime_id, entity.side, entity.atk_milli,
                     entity.hp_milli, entity.max_hp_milli, entity.present, entity.targetable,
                     self._authority._attack_attributes_mac(battle_id, entity))
                    for entity in entities
                ],
            )

    def entity(self, battle_id: str, entity_id: str) -> BattleEntity:
        with closing(self._open("ro")) as db:
            self._battle(db, battle_id)
            return self._entity(db, battle_id, entity_id)

    def invalidate_entity(self, battle_id: str, entity_id: str, *, leave_battle: bool) -> None:
        """Remove target eligibility while retaining the identity for existing evidence."""
        with self._write() as db:
            self._battle(db, battle_id)
            row = db.execute(
                """UPDATE d2_entities SET targetable = 0, present = present AND ?
                   WHERE battle_id = ? AND entity_id = ?""",
                (not leave_battle, battle_id, entity_id),
            )
            if row.rowcount != 1:
                raise SettlementError("ENTITY_UNKNOWN")

    def update_attack(
        self, battle_id: str, entity_id: str, *, atk_milli: int, expected_revision: int,
    ) -> None:
        """Change attributes for future admissions with an explicit revision check."""
        if type(atk_milli) is not int or not 0 <= atk_milli <= MAX_SQLITE_INT:
            raise SettlementError("NUMERIC_OUT_OF_RANGE")
        with self._write() as db:
            self._battle(db, battle_id)
            original = self._entity(db, battle_id, entity_id)
            if original.attack_revision != expected_revision:
                raise SettlementError("STALE_ATTACK_REVISION")
            if original.attack_revision == MAX_SQLITE_INT:
                raise SettlementError("NUMERIC_OUT_OF_RANGE")
            updated = original.model_copy(update={
                "atk_milli": atk_milli, "attack_revision": original.attack_revision + 1,
            })
            changed = db.execute(
                """UPDATE d2_entities SET atk_milli = ?, attack_revision = ?, attack_attributes_mac = ?
                   WHERE battle_id = ? AND entity_id = ? AND attack_revision = ?""",
                (atk_milli, updated.attack_revision, self._authority._attack_attributes_mac(battle_id, updated),
                 battle_id, entity_id, expected_revision),
            )
            self._require_update(changed)

    def admit(self, signed: SignedHit) -> AttackSnapshot:
        """Record the verified hit and pin ATK in the same short transaction."""
        evidence = self._authority.verify(signed)
        hit = evidence.hit
        fingerprint = evidence.fingerprint
        with self._write() as db:
            battle = self._battle(db, hit.battle_id)
            if evidence.kit_digest != battle["kit_digest"]:
                raise SettlementError("SKILLKIT_BINDING_MISMATCH")
            prior = self._application(db, hit.battle_id, hit.intent_id)
            if prior is not None:
                previous, snapshot = self._admission(prior, battle["rule_version"])
                if previous.fingerprint != fingerprint:
                    raise SettlementError("INTENT_CONFLICT")
                return snapshot
            if db.execute(
                """SELECT 1 FROM d2_applications
                   WHERE battle_id = ? AND (application_key = ? OR hit_id = ?)""",
                (hit.battle_id, hit.application_key, hit.hit_id),
            ).fetchone():
                raise SettlementError("INTENT_CONFLICT")
            if hit.settlement_seq != battle["next_admission"]:
                raise SettlementError("HIT_ORDER_MISMATCH")

            attacker = self._entity(db, hit.battle_id, hit.attacker_id, "ATTACKER_UNKNOWN")
            target = self._entity(db, hit.battle_id, hit.target_id, "TARGET_UNKNOWN")
            if (
                attacker.side != "player" or target.side != "enemy"
                or attacker.runtime_id != evidence.intent.actor_id
                or target.runtime_id != evidence.intent.target_id
            ):
                raise SettlementError("ENTITY_BINDING_MISMATCH")
            if not attacker.present or attacker.hp_milli == 0:
                raise SettlementError("ATTACKER_UNAVAILABLE")
            if not target.present or not target.targetable or target.hp_milli == 0:
                raise SettlementError("TARGET_UNAVAILABLE")
            if attacker.attack_revision != hit.attack_revision:
                raise SettlementError("STALE_ATTACK_REVISION")

            # Reject unsupported test numbers before consuming an ordered position.
            micropct = multiplier_micropct(evidence.intent)
            if hit.outcome == "HIT":
                calculate_raw_damage(attacker.atk_milli, micropct, rule_version=battle["rule_version"])
            # _entity already verified the authority tag on the attribute row.
            # Only that state can be sealed into the admitted snapshot.
            attack = AttackSnapshot(
                snapshot_id=self._snapshot_id(hit.battle_id, hit.intent_id, attacker.atk_milli, hit.attack_revision),
                attacker_id=attacker.entity_id,
                attribute_revision=attacker.attack_revision,
                atk_milli=attacker.atk_milli,
            )
            db.execute(
                """INSERT INTO d2_applications (
                       battle_id, intent_id, application_key, hit_id, settlement_seq, attacker_id,
                       target_id, evidence_digest, evidence_json, signature, attack_json, admission_snapshot_mac
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (hit.battle_id, hit.intent_id, hit.application_key, hit.hit_id, hit.settlement_seq,
                 hit.attacker_id, hit.target_id, fingerprint, signed.payload, signed.signature,
                 attack.model_dump_json(), self._authority._admission_snapshot_mac(evidence, attack, battle["rule_version"])),
            )
            self._require_update(db.execute(
                "UPDATE d2_battles SET next_admission = next_admission + 1 WHERE battle_id = ? AND next_admission = ?",
                (hit.battle_id, hit.settlement_seq),
            ))
            return attack

    def settle(self, battle_id: str, intent_id: str) -> SettlementReceipt:
        """Commit HP and the original receipt in one transaction, or replay it."""
        try:
            with self._write() as db:
                return self._settle(db, battle_id, intent_id)
        except SettlementError as error:
            if error.code == "COMMIT_OUTCOME_UNKNOWN":
                try:
                    prior = self.receipt(battle_id, intent_id)
                except sqlite3.Error:
                    raise error from None
                if prior is not None:
                    return prior
            raise

    def _settle(self, db: sqlite3.Connection, battle_id: str, intent_id: str) -> SettlementReceipt:
        battle = self._battle(db, battle_id)
        row = self._application(db, battle_id, intent_id)
        if row is None:
            raise SettlementError("UNADMITTED_INTENT")
        evidence, attack = self._admission(row, battle["rule_version"])
        if evidence.kit_digest != battle["kit_digest"]:
            raise SettlementError("SETTLEMENT_STORE_INTEGRITY")
        if row["receipt_json"] is not None:
            return self._existing_receipt(row, evidence, attack)
        hit = evidence.hit
        if hit.settlement_seq > battle["next_settlement"]:
            raise SettlementError("WAIT_PREDECESSOR", retryable=True)
        if hit.settlement_seq != battle["next_settlement"]:
            raise SettlementError("SETTLEMENT_STORE_INTEGRITY")

        source = self._entity(db, battle_id, hit.attacker_id)
        target = self._entity(db, battle_id, hit.target_id)
        if source.runtime_id != evidence.intent.actor_id or target.runtime_id != evidence.intent.target_id:
            raise SettlementError("SETTLEMENT_STORE_INTEGRITY")
        receipt = resolve_damage(evidence, attack, source, target, rule_version=battle["rule_version"])
        if receipt.applied_milli:
            self._require_update(db.execute(
                """UPDATE d2_entities SET hp_milli = ?, hp_revision = ?
                   WHERE battle_id = ? AND entity_id = ? AND hp_revision = ? AND hp_milli = ?
                     AND present = 1 AND targetable = 1""",
                (receipt.hp_after_milli, receipt.hp_revision_after, battle_id,
                 target.entity_id, target.hp_revision, target.hp_milli),
            ))
        self._require_update(db.execute(
            """UPDATE d2_applications SET receipt_json = ?
               WHERE battle_id = ? AND intent_id = ? AND receipt_json IS NULL""",
            (receipt.model_dump_json(), battle_id, intent_id),
        ))
        self._require_update(db.execute(
            "UPDATE d2_battles SET next_settlement = next_settlement + 1 WHERE battle_id = ? AND next_settlement = ?",
            (battle_id, hit.settlement_seq),
        ))
        return receipt

    def receipt(self, battle_id: str, intent_id: str) -> SettlementReceipt | None:
        """Read a committed result without performing settlement."""
        with closing(self._open("ro")) as db:
            battle = self._battle(db, battle_id)
            row = self._application(db, battle_id, intent_id)
            if row is None or row["receipt_json"] is None:
                return None
            return self._existing_receipt(row, *self._admission(row, battle["rule_version"]))

    def events(self, battle_id: str) -> list[dict]:
        """Read committed HP events in battle sequence. Replay emits no new event."""
        with closing(self._open("ro")) as db:
            battle = self._battle(db, battle_id)
            rows = db.execute(
                """SELECT * FROM d2_applications WHERE battle_id = ? AND receipt_json IS NOT NULL
                   ORDER BY settlement_seq""",
                (battle_id,),
            )
            events = []
            for row in rows:
                receipt = self._existing_receipt(row, *self._admission(row, battle["rule_version"]))
                if (event := receipt.damage_event()) is not None:
                    events.append(event)
            return events

    def _open(self, mode: Literal["ro", "rw"]) -> sqlite3.Connection:
        db = sqlite3.connect(
            f"{self.path.as_uri()}?mode={mode}", uri=True,
            isolation_level=None, timeout=_BUSY_TIMEOUT_SECONDS,
        )
        try:
            if db.execute("PRAGMA application_id").fetchone()[0] != _APPLICATION_ID:
                raise SettlementError("NOT_AN_ISOLATED_SETTLEMENT_STORE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 1:
                # An unsigned legacy snapshot cannot be authenticated retroactively.
                raise SettlementError("UNSIGNED_D2_STORE_V1")
            if version != _SCHEMA_VERSION:
                raise SettlementError("NOT_AN_ISOLATED_SETTLEMENT_STORE")
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("PRAGMA synchronous = FULL")
            if (
                db.execute("PRAGMA journal_mode").fetchone()[0] != "wal"
                or db.execute("PRAGMA foreign_keys").fetchone()[0] != 1
                or db.execute("PRAGMA synchronous").fetchone()[0] != 2
            ):
                raise SettlementError("SETTLEMENT_STORE_DURABILITY_UNAVAILABLE")
            return db
        except BaseException:
            db.close()
            raise

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        # Reserve a write lock before reading HP or progress. Reopening after a
        # busy result avoids using a stale deferred read snapshot.
        for attempt in range(_WRITE_ATTEMPTS):
            db = None
            try:
                db = self._open("rw")
                db.execute("BEGIN IMMEDIATE")
                break
            except sqlite3.Error as error:
                if db is not None:
                    db.close()
                primary = getattr(error, "sqlite_errorcode", 0) & 0xFF
                if primary not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                    raise SettlementError("SETTLEMENT_STORE_WRITE_FAILED") from error
                if attempt + 1 == _WRITE_ATTEMPTS:
                    raise SettlementError("SETTLEMENT_STORE_BUSY", retryable=True) from error
                sleep(0.01 * (attempt + 1))

        with closing(db):
            try:
                yield db
            except sqlite3.Error as error:
                db.rollback()
                raise SettlementError("SETTLEMENT_STORE_WRITE_FAILED") from error
            except BaseException:
                db.rollback()
                raise
            try:
                db.commit()
            except sqlite3.Error as error:
                raise SettlementError("COMMIT_OUTCOME_UNKNOWN", retryable=True) from error

    def _entity(
        self, db: sqlite3.Connection, battle_id: str, entity_id: str, missing: str = "ENTITY_UNKNOWN",
    ) -> BattleEntity:
        row = db.execute(
            "SELECT * FROM d2_entities WHERE battle_id = ? AND entity_id = ?",
            (battle_id, entity_id),
        ).fetchone()
        if row is None:
            raise SettlementError(missing)
        fields = dict(row)
        del fields["battle_id"]
        mac = fields.pop("attack_attributes_mac")
        fields["present"] = bool(fields["present"])
        fields["targetable"] = bool(fields["targetable"])
        try:
            entity = BattleEntity.model_validate(fields)
        except ValidationError as error:
            raise SettlementError("SETTLEMENT_STORE_INTEGRITY") from error
        self._require_authentication(mac, self._authority._attack_attributes_mac(battle_id, entity))
        return entity

    def _battle(self, db: sqlite3.Connection, battle_id: str) -> sqlite3.Row:
        battle = db.execute("SELECT * FROM d2_battles WHERE battle_id = ?", (battle_id,)).fetchone()
        if battle is None:
            raise SettlementError("BATTLE_UNKNOWN")
        if battle["authority_id"] != self._authority.authority_id:
            raise SettlementError("UNTRUSTED_HIT_AUTHORITY")
        require_test_rule(battle["rule_version"])
        return battle

    @staticmethod
    def _application(db: sqlite3.Connection, battle_id: str, intent_id: str) -> sqlite3.Row | None:
        return db.execute(
            "SELECT * FROM d2_applications WHERE battle_id = ? AND intent_id = ?",
            (battle_id, intent_id),
        ).fetchone()

    @staticmethod
    def _snapshot_id(battle_id: str, intent_id: str, atk_milli: int, revision: int) -> str:
        return settlement_identity("d2-atk-v1", battle_id, intent_id, atk_milli, revision)

    def _admission(self, row: sqlite3.Row, rule_version: str) -> tuple[AuthorizedApplication, AttackSnapshot]:
        evidence = self._authority.verify(SignedHit(row["evidence_json"], row["signature"]))
        try:
            attack = AttackSnapshot.model_validate_json(row["attack_json"])
        except ValidationError as error:
            raise SettlementError("SETTLEMENT_STORE_INTEGRITY") from error
        hit = evidence.hit
        if (
            evidence.fingerprint != row["evidence_digest"]
            or hit.battle_id != row["battle_id"] or hit.intent_id != row["intent_id"]
            or hit.settlement_seq != row["settlement_seq"] or hit.application_key != row["application_key"]
            or hit.attacker_id != row["attacker_id"] or hit.target_id != row["target_id"]
            or hit.hit_id != row["hit_id"]
            or attack.attacker_id != hit.attacker_id or attack.attribute_revision != hit.attack_revision
            or attack.snapshot_id != self._snapshot_id(hit.battle_id, hit.intent_id, attack.atk_milli, hit.attack_revision)
        ):
            raise SettlementError("SETTLEMENT_STORE_INTEGRITY")
        self._require_authentication(
            row["admission_snapshot_mac"], self._authority._admission_snapshot_mac(evidence, attack, rule_version),
        )
        return evidence, attack

    @staticmethod
    def _require_authentication(actual: str, expected: str) -> None:
        if not isinstance(actual, str) or not actual.isascii() or not hmac.compare_digest(actual, expected):
            raise SettlementError("SETTLEMENT_STORE_INTEGRITY")

    @staticmethod
    def _existing_receipt(
        row: sqlite3.Row, evidence: AuthorizedApplication, attack: AttackSnapshot,
    ) -> SettlementReceipt:
        try:
            receipt = SettlementReceipt.model_validate_json(row["receipt_json"])
        except ValidationError as error:
            raise SettlementError("SETTLEMENT_STORE_INTEGRITY") from error
        if (
            receipt.evidence_digest != row["evidence_digest"] or receipt.hit != evidence.hit
            or receipt.attack != attack or receipt.kit_digest != evidence.kit_digest
            or receipt.multiplier_micropct != multiplier_micropct(evidence.intent)
            or receipt.spend_receipt_id != (evidence.spend.receipt_id if evidence.spend else None)
        ):
            raise SettlementError("SETTLEMENT_STORE_INTEGRITY")
        return receipt

    @staticmethod
    def _require_update(result: sqlite3.Cursor) -> None:
        if result.rowcount != 1:
            raise SettlementError("SETTLEMENT_WRITE_CONFLICT", retryable=True)

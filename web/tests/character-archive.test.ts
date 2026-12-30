import assert from "node:assert/strict";
import test from "node:test";

import {
  CharacterArchiveFilters,
  UNASSIGNED_FILTER,
  characterMatchesFilters,
  combatRoleLabel,
  developmentStatusLabel,
  rarityLabel,
} from "../features/character-archive/archive-model";

const character = {
  name: "唐栖",
  aliases: ["小唐"],
  summary: "在城市街区工作的协理人。",
  factionName: "临洲协理人联合会",
  rarity: "A",
  attribute: null,
  occupation: "街区协理人",
  combatRole: "burst",
};

function filters(overrides: Partial<CharacterArchiveFilters> = {}): CharacterArchiveFilters {
  return {
    query: "",
    faction: "",
    rarity: "",
    attribute: "",
    occupation: "",
    combatRole: "",
    ...overrides,
  };
}

test("archive search matches names and aliases without requiring a portrait", () => {
  assert.equal(characterMatchesFilters(character, filters({query: "小唐"})), true);
  assert.equal(characterMatchesFilters(character, filters({query: "not-a-character"})), false);
});

test("unassigned attribute remains filterable without inventing an element", () => {
  assert.equal(
    characterMatchesFilters(character, filters({attribute: UNASSIGNED_FILTER})),
    true,
  );
  assert.equal(characterMatchesFilters(character, filters({attribute: "凝霜"})), false);
});

test("occupation and tentative combat-role filters stay separate", () => {
  assert.equal(characterMatchesFilters(character, filters({occupation: "街区协理人"})), true);
  assert.equal(characterMatchesFilters(character, filters({combatRole: "burst"})), true);
  assert.equal(combatRoleLabel("burst"), "爆发输出");
});

test("unassigned faction and rarity match only missing values", () => {
  const missing = {...character, factionName: null, rarity: null};
  for (const field of ["faction", "rarity"] as const) {
    const selected = filters({[field]: UNASSIGNED_FILTER});
    assert.equal(characterMatchesFilters(missing, selected), true);
    assert.equal(characterMatchesFilters(character, selected), false);
  }
});

test("archive labels use natural language for known Canon states", () => {
  assert.equal(rarityLabel("A"), "A 级");
  assert.equal(developmentStatusLabel("launch"), "首发名单");
  assert.equal(developmentStatusLabel(null), "状态待确认");
});

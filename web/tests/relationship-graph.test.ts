import assert from "node:assert/strict";
import test from "node:test";

import {
  buildRelationshipGraph,
  matchesRelationshipFilter,
  type RelationshipCharacterSource,
  type RelationshipOrganizationSource,
} from "../features/relationship-graph/relationship-model";
import type {CanonRelationship} from "../lib/api/types";

function character(
  id: string,
  socialConnections: RelationshipCharacterSource["socialConnections"] = [],
  canonRelationships: CanonRelationship[] = [],
): RelationshipCharacterSource {
  return {
    id,
    name: id,
    aliases: [],
    summary: "",
    occupation: null,
    socialConnections,
    canonRelationships,
    provenance: [{source_type: "character_registry", references: []}],
  };
}

function organization(
  id: string,
  canonRelationships: CanonRelationship[] = [],
): RelationshipOrganizationSource {
  return {
    id,
    name: id,
    description: "",
    status: null,
    canonRelationships,
    provenance: [{source_type: "faction_registry", references: []}],
  };
}

function relation(
  source: string,
  target: string,
  targetType: "character" | "faction",
  relationType: string,
  status: string | null = null,
): CanonRelationship {
  return {
    source_entity_id: source,
    target_entity_id: target,
    target_entity_type: targetType,
    target_name: target,
    relation_type: relationType,
    direction: "outgoing",
    status,
    description: "source-declared relationship",
    available: true,
  };
}

test("graph keeps one-way social and organization edges as recorded", () => {
  const characters = [
    character("char_a", [{type: "朋友", target_character_id: "char_b", description: "A 的记录。"}], [
      relation("char_a", "faction_a", "faction", "member_of"),
    ]),
    character("char_b"),
    character("char_isolated", [{type: "同学", target_character_id: null, description: "未绑定角色的关系。"}]),
  ];
  const organizations = [
    organization("faction_a", [relation("faction_a", "faction_b", "faction", "relationship", "cooperative")]),
    organization("faction_b"),
  ];

  const graph = buildRelationshipGraph(characters, organizations);
  const personEdges = graph.edges.filter((edge) => edge.category === "person");
  assert.equal(personEdges.length, 1);
  assert.equal(personEdges[0].sourceId, "char_a");
  assert.equal(personEdges[0].targetId, "char_b");
  assert.equal(graph.edges.some((edge) => edge.sourceId === "char_b" && edge.targetId === "char_a"), false);
  assert.equal(graph.edges.find((edge) => edge.category === "membership")?.sourceId, "char_a");
  assert.equal(graph.edges.find((edge) => edge.category === "organization")?.status, "cooperative");
  assert.equal(graph.nodes.some((node) => node.id === "char_isolated"), true);
  assert.equal(graph.unlinked.length, 1);
});

test("relationship filters distinguish person, membership, and organization edges", () => {
  const graph = buildRelationshipGraph(
    [character("char_a", [{type: "同事", target_character_id: "char_b", description: "同事。"}], [
      relation("char_a", "faction_a", "faction", "member_of"),
    ]), character("char_b")],
    [organization("faction_a", [relation("faction_a", "faction_b", "faction", "relationship", "tense")]), organization("faction_b")],
  );
  const person = graph.edges.find((edge) => edge.category === "person");
  const membership = graph.edges.find((edge) => edge.category === "membership");
  const organizationEdge = graph.edges.find((edge) => edge.category === "organization");

  assert.ok(person && membership && organizationEdge);
  assert.equal(matchesRelationshipFilter(person, "core"), true);
  assert.equal(matchesRelationshipFilter(membership, "core"), true);
  assert.equal(matchesRelationshipFilter(organizationEdge, "core"), false);
  assert.equal(matchesRelationshipFilter(organizationEdge, "organization"), true);
  assert.equal(matchesRelationshipFilter(person, "type:同事"), true);
});

import {mkdirSync, writeFileSync} from "node:fs";
import {resolve} from "node:path";
import {expect, test} from "@playwright/test";

const api = process.env.FAKE_API_BASE ?? "http://127.0.0.1:18501";
const characterId = "char_office_006";
const draftId = "combat-kit-929cd16100914a71b7e3dab266924094";
const evidenceDir = process.env.COMBAT_DESIGNER_EVIDENCE_DIR
  ?? "D:/workreport/game-ai-agent--9d9b69fa/combat-designer-actual-authoring";

test("isolated r26 groups numeric gaps and keeps empty manual fields out of the default view", async ({page, request}) => {
  test.setTimeout(90_000);

  const draftResponse = await request.get(`${api}/api/combat-designer/authoring-drafts/${draftId}`);
  expect(draftResponse.status()).toBe(200);
  const draft = await draftResponse.json();

  const runResponse = await request.get(
    `${api}/api/combat-designer/ai/generation-runs/latest?character_id=${characterId}`,
  );
  expect(runResponse.status()).toBe(200);
  const run = await runResponse.json();
  const numeric = run.authoring_numeric_proposal;

  expect(draft.draft_id).toBe(draftId);
  expect(draft.character_id).toBe(characterId);
  expect(run.run_id).toBe(draft.run_id);
  expect(run.pipeline_version).toBe(4);
  expect(run.status).toBe("FAILED");
  expect(numeric.expected_revision).toBe(20);
  expect(numeric.validation_issues).toHaveLength(
    process.env.COMBAT_E2E_EXPECT_UNRELATED_ORPHAN === "1" ? 43 : 41,
  );
  expect(numeric.validation_issues.some((item: {authoring_id?: string}) =>
    item.authoring_id === "c5_q_per_stack_extra",
  )).toBe(false);
  expect(draft.revision).toBeGreaterThan(numeric.expected_revision);
  const savedC5 = draft.draft.numeric.values.find(
    (item: {authoring_id: string}) => item.authoring_id === "c5_q_per_stack_extra",
  );
  expect(savedC5).toMatchObject({value: "12.0", unit: "%ATK/层", target_id: "constellation_c5_layer"});
  expect(JSON.stringify(draft.numeric_target_catalog)).toContain("constellation_c5_layer");
  expect(draft.validation.issues.some((item: {authoring_id?: string}) =>
    item.authoring_id === "c5_q_per_stack_extra",
  )).toBe(false);
  const resolvedC5 = await (await request.get(`${api}/__test__/combat-review/numeric-resolve`, {
    params: {draft_id: draftId},
  })).json();
  expect(resolvedC5.c5_target_present).toBe(true);
  expect(resolvedC5.c5_saved_value.value).toBe("12.0");
  expect(resolvedC5.c5_errors).toEqual([]);

  mkdirSync(evidenceDir, {recursive: true});
  await page.setViewportSize({width: 1280, height: 900});
  await page.goto(`/skills?character_id=${characterId}&draft_id=${draftId}&view=review&from=studio`);
  await expect(page.getByTestId("combat-character-context")).toContainText(`revision ${draft.revision}`);
  await page.screenshot({path: resolve(evidenceDir, "after-current-mahiru-review-1280.png"), fullPage: true});

  const numericStep = page.locator('[data-product-step="numbers"]');
  await expect(numericStep).toHaveAttribute("data-step-status", "FILLED_WITH_ISSUES");
  await expect(numericStep).not.toContainText("AI 已生成 · 待审核");
  const gapPanel = page.getByTestId("diagnostic-group-numeric-targets");
  const existingNumericBindings = new Set((draft.draft.numeric?.values ?? []).flatMap((item: {
    authoring_id?: string;
    target_id?: string | null;
  }) => [item.authoring_id, item.target_id].filter((value): value is string => typeof value === "string")));
  const requiredDraftTargetIds = draft.numeric_target_catalog.targets
    .filter((target: {key: string; required?: boolean; eligible?: boolean; fixed_value?: string | number | null}) =>
      target.required !== false && target.eligible !== false && target.fixed_value == null,
    )
    .map((target: {key: string}) => target.key)
    .filter((targetId: string) => !existingNumericBindings.has(targetId));
  expect(requiredDraftTargetIds).toHaveLength(12);
  const renderedTargetIds = await gapPanel.locator('[data-testid^="numeric-target-"]').evaluateAll((elements) =>
    elements.map((element) => element.getAttribute("data-testid")?.slice("numeric-target-".length)),
  );
  expect(renderedTargetIds).toEqual(expect.arrayContaining(requiredDraftTargetIds));
  expect(renderedTargetIds).toHaveLength(requiredDraftTargetIds.length);
  await expect(gapPanel).toContainText("12 个缺失目标");
  await expect(gapPanel.getByTestId("numeric-target-state_recovered_state_2_duration_seconds")).toContainText("凝霜采样光环");
  await expect(gapPanel.getByTestId("design-missing-numeric-values")).toBeVisible();
  await expect(gapPanel.locator('input[type="number"]:visible')).toHaveCount(0);
  const visibleGapText = await gapPanel.evaluate((element) => element instanceof HTMLElement ? element.innerText : element.textContent ?? "");
  expect(visibleGapText).not.toContain("resource_sample_stack_cap");
  await expect(gapPanel).not.toContainText("AI 建议 · 未确认");
  await expect(gapPanel.locator('[data-testid^="numeric-gap-group-"]')).toHaveCount(9);
  await expect(gapPanel).toContainText("凝霜采样光环");
  await gapPanel.screenshot({
    path: resolve(evidenceDir, "after-numeric-gap-panel-1280.png"),
  });
  await page.setViewportSize({width: 1440, height: 1000});
  await page.screenshot({path: resolve(evidenceDir, "after-current-mahiru-review-1440.png"), fullPage: true});
  await gapPanel.screenshot({path: resolve(evidenceDir, "after-numeric-gap-panel-1440.png")});

  const pageText = await page.locator("body").innerText();
  writeFileSync(
    resolve(evidenceDir, "after-current-mahiru-review.txt"),
    pageText,
    "utf8",
  );
  writeFileSync(
    resolve(evidenceDir, "after-current-mahiru-snapshot.json"),
    JSON.stringify({
      character_id: characterId,
      draft_id: draftId,
      draft_revision: draft.revision,
      generation_run_id: run.run_id,
      generation_pipeline_version: run.pipeline_version,
      generation_status: run.status,
      generation_contract: run.generation_contract ?? null,
      numeric_proposal_expected_revision: numeric.expected_revision,
      numeric_proposal_issue_count: numeric.validation_issues.length,
      numeric_proposal_target_ids: numeric.numeric.values.map((item: {target_id: string}) => item.target_id),
      page_has_raw_runtime_validator_message: pageText.includes(
        "unmapped skill action requires an explicit Runtime gap",
      ),
    }, null, 2),
    "utf8",
  );
});

test("V6 bridge on the cloned Draft exposes Stage B mechanisms and initial numbers together", async ({page, request}) => {
  test.setTimeout(150_000);
  await page.setViewportSize({width: 1280, height: 900});
  await page.route("**/api/settings/llm", (route) => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify({
      schema_version: "web-llm-provider-settings/0.1",
      configuration_source: "user_settings",
      configuration_status: "ready",
      provider: "deepseek",
      model: "deepseek-flash",
      base_url: "https://api.deepseek.com",
      api_key_configured: true,
      api_key_masked: "••••••••",
      credential_source: "user_settings",
      error_code: null,
      providers: [],
    }),
  }));

  const draftUrl = `${api}/api/combat-designer/authoring-drafts/${draftId}`;
  let before = await (await request.get(draftUrl)).json();
  if (process.env.COMBAT_E2E_EXPECT_C5_MISMATCH !== "1") expect(before.revision).toBe(26);
  const originalC5Effect = before.draft.numeric.constellations[4].effect;
  const expectsC5Mismatch = process.env.COMBAT_E2E_EXPECT_C5_MISMATCH === "1";
  const expectsUnrelatedOrphan = process.env.COMBAT_E2E_EXPECT_UNRELATED_ORPHAN === "1";
  if (expectsC5Mismatch) {
    const changedDraft = structuredClone(before.draft);
    changedDraft.numeric.constellations[4].effect += " 隔离反例：C5 来源文字已改变。";
    const changed = await request.put(draftUrl, {
      data: {expected_revision: before.revision, draft: changedDraft},
    });
    expect(changed.status()).toBe(200);
    before = await changed.json();
    expect(before.revision).toBe(27);
    const changedC5 = await (await request.get(`${api}/__test__/combat-review/numeric-resolve`, {
      params: {draft_id: draftId},
    })).json();
    expect(changedC5.c5_target_present).toBe(false);
    expect(changedC5.c5_errors).toHaveLength(1);
  }
  const providerCallsBefore = (await (await request.get(`${api}/__test__/mechanic-recovery/provider-calls`)).json()).calls;

  await page.goto(`/skills?character_id=${characterId}&draft_id=${draftId}&view=generation&from=studio`);
  const scopePicker = page.getByTestId("v6-authoring-bridge-scope-picker");
  await expect(scopePicker).toBeVisible({timeout: 30_000});
  const slotIdByLabel: Record<string, string> = {
    "普通攻击": "basic_attack", "被动": "passive", "E": "e", "Q": "q", "Support": "support", "R": "r",
  };
  const recommendedSlotIds = await scopePicker.locator('input[type="checkbox"]:checked').evaluateAll((inputs) =>
    inputs.map((input) => {
      const label = input.getAttribute("aria-label") ?? "";
      return label.replace("允许 AI 补全 ", "");
    }),
  ).then((labels) => labels.map((label) => slotIdByLabel[label]));
  expect(recommendedSlotIds.length).toBeGreaterThan(0);
  await expect(page.getByTestId("v6-authoring-bridge-plan")).toContainText("共享资源");
  await expect(page.getByTestId("v6-authoring-bridge-plan")).toContainText("完整技能组 Schema");
  const firstRecommendedLabel = Object.entries(slotIdByLabel)
    .find(([, id]) => id === recommendedSlotIds[0])?.[0];
  if (!firstRecommendedLabel) throw new Error("Auto-recommended V6 bridge slot has no display label.");
  const firstRecommendedCheckbox = scopePicker.getByLabel(`允许 AI 补全 ${firstRecommendedLabel}`, {exact: true});
  await firstRecommendedCheckbox.uncheck();
  await expect(firstRecommendedCheckbox).not.toBeChecked();
  await firstRecommendedCheckbox.check();
  await expect(firstRecommendedCheckbox).toBeChecked();
  const start = page.getByRole("button", {name: "让 AI 补全缺失的机制和数值", exact: true});
  await expect(start).toBeEnabled();

  const runRequestPromise = page.waitForRequest((browserRequest) =>
    browserRequest.method() === "POST"
    && browserRequest.url().endsWith("/api/combat-designer/ai/generation-runs"),
  );
  page.once("dialog", async (dialog) => {
    expect(dialog.message()).toContain("最多调用模型 6 次");
    await dialog.accept();
  });
  await start.click();
  const runRequest = await runRequestPromise;
  const runRequestBody = runRequest.postDataJSON();
  expect(runRequestBody).toMatchObject({
    authoring_draft_id: draftId,
    authoring_draft_revision: before.revision,
    generation_contract: "combat_designer_v6_unified",
  });
  expect([...runRequestBody.authoring_bridge.allowed_skill_slots].sort()).toEqual([...recommendedSlotIds].sort());
  const runResponse = await runRequest.response();
  if (!runResponse) throw new Error("V6 bridge request received no response.");
  expect(runResponse.status()).toBe(202);
  const {run_id: runId} = await runResponse.json();
  const runUrl = `${api}/api/combat-designer/ai/generation-runs/${runId}`;
  await expect.poll(async () => {
    const status = (await (await request.get(runUrl)).json()).status;
    return ["SUCCEEDED", "FAILED", "CANCELLED"].includes(status) ? status : "PENDING";
  }, {timeout: 90_000}).not.toBe("PENDING");

  const run = await (await request.get(runUrl)).json();
  expect(run.status, JSON.stringify({
    current_stage: run.current_stage,
    stage_status: run.stage_status,
    error: run.error,
  })).toBe("SUCCEEDED");
  expect(run.pipeline_version).toBe(6);
  expect(run.generation_contract).toBe("combat_designer_v6_unified");
  expect(run.stage_status.skill_mechanics).toBe("SUCCEEDED");
  expect(run.stage_status.initial_numeric_design).toBe("SUCCEEDED");
  expect(run.integrated_numeric_design.initial.source_stage).toBe("stage_b");
  expect(run.skill_proposal.skills.e.actions.length).toBeGreaterThan(0);
  expect(run.skill_proposal.skills.q.actions.length).toBeGreaterThan(0);
  const initialValues = run.integrated_numeric_design.initial.proposal.values as Array<{
    authoring_id: string;
    target_id?: string;
    value: string;
    unit: string;
  }>;
  expect(initialValues.length).toBeGreaterThan(0);
  expect(initialValues.some((item) => item.target_id === "resource_sample_stack_cap")).toBeTruthy();
  expect(initialValues.every((item) => typeof item.value === "string" && item.value.length > 0)).toBeTruthy();
  const currentNumericEntries = before.draft.numeric?.values ?? [];
  const alreadyBoundTargetIds = new Set(currentNumericEntries.flatMap((item: {
    authoring_id?: string;
    target_id?: string | null;
  }) => [item.authoring_id, item.target_id].filter((value): value is string => typeof value === "string")));
  const catalogRequiredTargetIds = before.numeric_target_catalog.targets
    .filter((target: {key: string; required?: boolean; eligible?: boolean; fixed_value?: string | number | null}) =>
      target.required !== false && target.eligible !== false && target.fixed_value == null,
    )
    .map((target: {key: string}) => target.key);
  const boundDraftTargetIds = catalogRequiredTargetIds.filter((targetId: string) => alreadyBoundTargetIds.has(targetId));
  const requiredDraftTargetIds = catalogRequiredTargetIds.filter((targetId: string) => !alreadyBoundTargetIds.has(targetId));
  expect(requiredDraftTargetIds).toHaveLength(12);
  const initialTargetIds = new Set(initialValues.map((item) => item.target_id));
  expect(
    requiredDraftTargetIds.filter((targetId: string) => !initialTargetIds.has(targetId)),
    "Stage B must produce values for the current Draft's distinct actions, state duration, and C2/C6 targets",
  ).toEqual([]);
  const initialById = new Map(initialValues.map((item) => [item.target_id, item]));
  const calibratedValues = run.integrated_numeric_design.calibrated.proposal.values as Array<{
    authoring_id: string;
    target_id?: string;
    target_fingerprint?: string | null;
    value: string;
    unit: string;
  }>;
  const calibratedById = new Map(calibratedValues.map((item) => [item.target_id, item]));
  type NumericCatalogTarget = {
    key: string;
    unit: string;
    source_fingerprint?: string;
    field_path?: string;
    purpose?: string;
    kind?: string;
    skill_slot?: string;
    state_id?: string;
    constellation_id?: string;
    saved_authoring_id?: string;
  };
  const currentTargetsById = new Map<string, NumericCatalogTarget>(
    before.numeric_target_catalog.targets.map((target: NumericCatalogTarget) => [target.key, target]),
  );
  for (const targetId of requiredDraftTargetIds) {
    const target = currentTargetsById.get(targetId);
    const initial = initialById.get(targetId);
    const calibrated = calibratedById.get(targetId);
    expect(target, `r26 target catalog omitted ${targetId}`).toBeTruthy();
    expect(initial, `Stage B omitted ${targetId}`).toMatchObject({
      authoring_id: targetId,
      target_id: targetId,
      unit: target!.unit,
      target_fingerprint: target!.source_fingerprint,
    });
    expect(calibrated, `Stage C omitted ${targetId}`).toMatchObject({
      authoring_id: targetId,
      target_id: targetId,
      unit: target!.unit,
      target_fingerprint: target!.source_fingerprint,
    });
  }
  expect(run.integrated_numeric_design.draft_target_coverage).toMatchObject({
    status: "INITIAL_COMPLETE",
    required_target_count: catalogRequiredTargetIds.length,
    already_bound_count: boundDraftTargetIds.length,
    missing_target_count: requiredDraftTargetIds.length,
    stage_b_covered_count: 12,
    stage_c_covered_count: 12,
    uncovered_targets: [],
  });
  const coverageRows = requiredDraftTargetIds.map((targetId: string) => {
    const target = currentTargetsById.get(targetId);
    const initial = initialById.get(targetId);
    const calibrated = calibratedById.get(targetId);
    if (!target || !initial || !calibrated) {
      throw new Error(`Coverage evidence is incomplete for ${targetId}.`);
    }
    const draftValue = (before.draft.numeric?.values ?? []).find((item: {
      authoring_id?: string;
      target_id?: string | null;
    }) => item.target_id === targetId || item.authoring_id === targetId || item.authoring_id === target.saved_authoring_id);
    return {
      target_id: targetId,
      owner: target.constellation_id ?? target.skill_slot ?? target.state_id ?? "shared resource",
      mechanism_kind: target.kind ?? null,
      mechanism_source: target.field_path ?? null,
      purpose: target.purpose ?? null,
      unit: target.unit,
      draft_original: draftValue ? {value: draftValue.value, unit: draftValue.unit} : null,
      stage_b: {target_id: initial.target_id, authoring_id: initial.authoring_id, value: initial.value, unit: initial.unit},
      stage_c: {target_id: calibrated.target_id, authoring_id: calibrated.authoring_id, value: calibrated.value, unit: calibrated.unit},
      source_fingerprint: target.source_fingerprint ?? null,
      coverage: {stage_b: "COVERED", stage_c: "COVERED"},
    };
  });
  writeFileSync(resolve(evidenceDir, "numeric-coverage-stage-results.json"), JSON.stringify({
    character_id: characterId,
    draft_id: draftId,
    source_revision: before.revision,
    generation_run_id: runId,
    required_target_count: requiredDraftTargetIds.length,
    rows: coverageRows,
  }, null, 2), "utf8");
  expect(run.authoring_bridge.allowed_numeric_target_ids).toEqual(
    expect.arrayContaining(requiredDraftTargetIds),
  );
  const outOfScopeCapacity = run.authoring_bridge.out_of_scope_numeric_targets.find(
    (item: {target_id: string}) => item.target_id === "resource_sample_stack_cap",
  );
  if (outOfScopeCapacity) {
    expect(outOfScopeCapacity.reason_code).toBe("SKILL_DEPENDENCY_OUTSIDE_SCOPE");
    expect(outOfScopeCapacity.missing_skill_slots.length).toBeGreaterThan(0);
  }
  for (const binding of before.mechanic_contract.resource_bindings) {
    const owners = [...new Set([...binding.gained_by_slots, ...binding.spent_by_slots])];
    if (owners.some((slot: string) => recommendedSlotIds.includes(slot))) {
      expect(recommendedSlotIds).toEqual(expect.arrayContaining(owners));
    }
  }

  const afterGeneration = await (await request.get(draftUrl)).json();
  expect(afterGeneration.revision).toBe(before.revision);
  expect(afterGeneration.draft).toEqual(before.draft);
  expect((await (await request.get(`${api}/__test__/mechanic-recovery/provider-calls`)).json()).calls)
    .toBeGreaterThan(providerCallsBefore);

  await page.goto(`/skills?character_id=${characterId}&draft_id=${draftId}&view=review&from=studio`);
  const review = page.getByTestId("v6-candidate-acceptance");
  await expect(review).toBeVisible({timeout: 30_000});
  const numericCoverage = review.getByTestId("v6-numeric-coverage");
  await expect(numericCoverage).toContainText("Stage B 已提出 12 个");
  await expect(numericCoverage.getByTestId("v6-coverage-row-state_recovered_state_2_duration_seconds")).toContainText("凝霜采样光环");
  await expect(numericCoverage.getByTestId("v6-coverage-row-constellation_c2_hit")).toContainText("C2 命座");
  await expect(numericCoverage.getByTestId("v6-coverage-row-constellation_c6_end")).toContainText("C6 命座");
  await expect(review.getByTestId("v6-bridge-mechanic-review")).toContainText("V6 建议");
  const readableECard = review.getByTestId("v6-skill-review-e");
  await expect(readableECard).toContainText("AI 建议 · 未确认");
  await expect(readableECard).toContainText("Runtime 未验证");
  const readableECardText = await readableECard.evaluate((element) => element instanceof HTMLElement ? element.innerText : element.textContent ?? "");
  expect(readableECardText).not.toContain("resource_sample_stack_cap");
  expect(readableECardText).not.toContain("basic_attack");
  const technicalDetails = readableECard.locator("details.combat-v6-skill-technical-details");
  await expect(technicalDetails).not.toHaveAttribute("open", "");
  await technicalDetails.locator("summary").click();
  await expect(technicalDetails).toContainText("Target ID");
  await page.screenshot({path: resolve(evidenceDir, "after-v6-professional-details-expanded.png"), fullPage: true});
  await technicalDetails.locator("summary").click();
  const capacityRow = review.getByTestId("v6-numeric-row-resource_sample_stack_cap");
  await expect(capacityRow).toContainText("AI 建议 · Stage B · 未确认");
  await expect(capacityRow.getByRole("cell").nth(2)).toContainText(/\d/);
  expect(await capacityRow.evaluate((row) => row instanceof HTMLElement ? row.innerText : row.textContent ?? "")).not.toContain("resource_sample_stack_cap");
  const readableReviewText = await review.evaluate((element) => element instanceof HTMLElement ? element.innerText : element.textContent ?? "");
  expect(readableReviewText).not.toContain("basic_attack");
  expect(readableReviewText).not.toContain("basic attack main resource");
  await review.screenshot({path: resolve(evidenceDir, "after-v6-candidate-review-panel.png")});
  await page.screenshot({path: resolve(evidenceDir, "after-v6-candidate-review.png"), fullPage: true});
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(1280);
  await page.setViewportSize({width: 1440, height: 1000});
  await page.screenshot({path: resolve(evidenceDir, "after-v6-candidate-review-1440.png"), fullPage: true});
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(1440);

  const passiveTargetId = run.authoring_bridge.allowed_numeric_target_ids.find(
    (targetId: string) => targetId.startsWith("damage_passive_"),
  );
  if (!passiveTargetId) throw new Error("V6 bridge candidate did not expose the selected Passive damage target.");
  const passiveTarget = initialValues.find((item) => item.target_id === passiveTargetId);
  if (!passiveTarget) throw new Error(`V6 bridge initial values omitted ${passiveTargetId}.`);
  const passiveNumericRow = review.getByTestId(`v6-numeric-row-${passiveTargetId}`);
  const c2NumericRow = review.getByTestId("v6-numeric-row-constellation_c2_hit");
  await review.getByLabel("采纳技能 被动").check();
  await passiveNumericRow.getByRole("checkbox").check();
  await c2NumericRow.getByRole("checkbox").check();
  await c2NumericRow.getByRole("spinbutton").fill("145.5");
  const impactResponsePromise = page.waitForResponse((response) =>
    response.request().method() === "POST"
    && response.url().endsWith(`/api/combat-designer/ai/generation-runs/${runId}/authoring-draft/candidate-impact`),
  );
  await review.getByRole("button", {name: "检查所选内容影响"}).click();
  const impactResponse = await impactResponsePromise;
  const impactPayload = await impactResponse.json();
  writeFileSync(resolve(evidenceDir, expectsC5Mismatch ? "candidate-impact-c5-source-mismatch.json" : "candidate-impact.json"), JSON.stringify(impactPayload, null, 2), "utf8");
  const impact = review.getByTestId("v6-candidate-impact");
  await impact.locator("details").first().locator(":scope > summary").click();
  const readableImpactText = await impact.evaluate((element) => element instanceof HTMLElement ? element.innerText : element.textContent ?? "");
  expect(readableImpactText).not.toContain("basic_attack");
  expect(readableImpactText).not.toContain("resource_basic_attack_main_a_");
  expect(readableImpactText).toContain("未选的普通攻击技能");
  const saveSelection = review.getByRole("button", {name: "确认并保存到 Draft"});
  expect(impactPayload.draft_state).toBe("CURRENT");
  expect(impactPayload.blockers.some((item: {code: string}) =>
    item.code === "V6_EXISTING_MECHANIC_DECISIONS_REQUIRE_REVIEW",
  )).toBe(false);
  if (expectsC5Mismatch) {
    expect(impactPayload.blockers).toContainEqual(expect.objectContaining({
      code: "NUMERIC_TARGET_UNKNOWN",
      target_id: "constellation_c5_layer",
      authoring_id: "c5_q_per_stack_extra",
      message: expect.stringContaining("来源指纹与当前机制文本不一致"),
    }));
    expect(await saveSelection.isEnabled()).toBe(false);
    await expect(impact.getByRole("alert")).toContainText("来源指纹与当前机制文本不一致");
    // A source-mismatched target is deliberately absent from the candidate
    // catalog, so verify the no-write path and use the current-Draft diagnostic
    // entry below instead of expecting a candidate-row action for that target.
    await review.screenshot({path: resolve(evidenceDir, "after-v6-candidate-c5-source-mismatch-panel.png")});
    const afterBlocked = await (await request.get(draftUrl)).json();
    expect(afterBlocked.revision).toBe(before.revision);
    expect(afterBlocked.draft).toEqual(before.draft);
    const sqlite = await (await request.get(`${api}/__test__/combat-review/sqlite-evidence`, {
      params: {character_id: characterId, run_id: runId},
    })).json();
    expect(sqlite.integrity_check).toBe("ok");
    const unchangedRow = sqlite.drafts.find((item: {draft_id: string}) => item.draft_id === draftId);
    expect(unchangedRow.revision).toBe(before.revision);
    expect(unchangedRow.payload).toEqual(before.draft);
    await page.goto(`/skills?character_id=${characterId}&draft_id=${draftId}&view=repair&from=studio`);
    const c5Problem = page.getByTestId("combat-current-draft-problem-group").filter({hasText: "五命 Q 每层采样额外提升"});
    await expect(c5Problem).toHaveCount(1);
    await expect(c5Problem).toContainText("来源指纹与当前机制文本不一致");
    await expect(c5Problem.getByRole("button", {name: "查看 C5 命座机制与历史决定"})).toBeVisible();
    await page.screenshot({path: resolve(evidenceDir, "c5-source-mismatch-problem.png"), fullPage: true});
    await c5Problem.getByRole("button", {name: "查看 C5 命座机制与历史决定"}).click();
    await expect(page).toHaveURL(/view=review/);
    await expect(page).toHaveURL(/focus=numeric/);
    await page.screenshot({path: resolve(evidenceDir, "after-problem-c5-review-link.png"), fullPage: true});
    return;
  }

  expect(impactPayload.blockers).toEqual([]);
  if (expectsUnrelatedOrphan) {
    expect(impactPayload.known_issues).toContainEqual(expect.objectContaining({
      authoring_id: "legacy_orphan",
      target_id: "ghost_historical_target",
    }));
    await expect(impact.getByTestId("v6-known-issues")).toContainText("既有问题（不阻断本次保存，阻断定稿）");
    await expect(impact.getByTestId("v6-known-issues")).toContainText("既有历史孤儿目标");
    await impact.screenshot({path: resolve(evidenceDir, "after-known-issue-isolated-panel.png")});
  } else {
    expect(impactPayload.known_issues).toEqual([]);
  }
  expect(await saveSelection.isEnabled()).toBe(true);
  const acceptResponsePromise = page.waitForResponse((response) =>
    response.request().method() === "POST"
    && response.url().endsWith(`/api/combat-designer/ai/generation-runs/${runId}/authoring-draft/apply-candidate`),
  );
  await saveSelection.click();
  const acceptResponse = await acceptResponsePromise;
  expect(acceptResponse.status()).toBe(200);
  await expect(review.getByTestId("v6-candidate-saved")).toContainText("revision 27");

  const after = await (await request.get(draftUrl)).json();
  expect(after.revision).toBe(27);
  expect(after.draft.numeric.constellations[4].effect).toBe(originalC5Effect);
  expect(after.draft.numeric.values.find(
    (item: {authoring_id: string}) => item.authoring_id === "c5_q_per_stack_extra",
  )).toMatchObject({value: "12.0", target_id: "constellation_c5_layer"});
  for (const originalValue of before.draft.numeric.values) {
    const savedValue = after.draft.numeric.values.find((item: {authoring_id: string; target_id?: string | null}) =>
      item.authoring_id === originalValue.authoring_id
      || (originalValue.target_id && item.target_id === originalValue.target_id),
    );
    expect(savedValue, `Existing numeric value ${originalValue.authoring_id} must remain present`).toMatchObject({
      value: originalValue.value,
      unit: originalValue.unit,
    });
  }
  const savedC2Target = currentTargetsById.get("constellation_c2_hit");
  expect(after.draft.numeric.values.find(
    (item: {target_id?: string}) => item.target_id === "constellation_c2_hit",
  )).toMatchObject({
    authoring_id: "constellation_c2_hit",
    target_id: "constellation_c2_hit",
    target_fingerprint: savedC2Target?.source_fingerprint,
    value: "145.5",
    unit: savedC2Target?.unit,
  });
  for (const slot of ["basic_attack", "e", "q", "support", "r"]) {
    expect(after.draft.skills[slot]).toEqual(before.draft.skills[slot]);
  }
  expect(after.draft.skills.passive).not.toEqual(before.draft.skills.passive);
  expect(after.validation.issues.some((item: {authoring_id?: string}) =>
    item.authoring_id === "c5_q_per_stack_extra",
  )).toBe(false);
  if (expectsUnrelatedOrphan) {
    expect(after.draft.numeric.values.find(
      (item: {authoring_id: string}) => item.authoring_id === "legacy_orphan",
    )).toMatchObject({
      authoring_id: "legacy_orphan",
      target_id: "ghost_historical_target",
      value: "7.0",
    });
    expect(after.validation.issues.some((item: {authoring_id?: string}) =>
      item.authoring_id === "legacy_orphan",
    )).toBe(true);
  }

  const afterCatalog = await (await request.get(`${api}/__test__/combat-review/numeric-resolve`, {
    params: {draft_id: draftId},
  })).json();
  expect(afterCatalog.revision).toBe(27);
  expect(afterCatalog.c5_target_present).toBe(true);
  expect(afterCatalog.c5_saved_value.value).toBe("12.0");
  expect(afterCatalog.c5_errors).toEqual([]);

  const sqlite = await (await request.get(`${api}/__test__/combat-review/sqlite-evidence`, {
    params: {character_id: characterId, run_id: runId},
  })).json();
  expect(sqlite.integrity_check).toBe("ok");
  const savedRow = sqlite.drafts.find((item: {draft_id: string}) => item.draft_id === draftId);
  expect(savedRow.revision).toBe(27);
  expect(savedRow.payload.numeric.constellations[4].effect).toBe(originalC5Effect);
  expect(savedRow.payload.numeric.values.find(
    (item: {authoring_id: string}) => item.authoring_id === "c5_q_per_stack_extra",
  ).value).toBe("12.0");
  expect(savedRow.payload.numeric.values.find(
    (item: {target_id?: string}) => item.target_id === "constellation_c2_hit",
  )).toMatchObject({
    authoring_id: "constellation_c2_hit",
    target_id: "constellation_c2_hit",
    value: "145.5",
    unit: savedC2Target?.unit,
    target_fingerprint: savedC2Target?.source_fingerprint,
  });
  for (const originalValue of before.draft.numeric.values) {
    const persistedValue = savedRow.payload.numeric.values.find((item: {authoring_id: string; target_id?: string | null}) =>
      item.authoring_id === originalValue.authoring_id
      || (originalValue.target_id && item.target_id === originalValue.target_id),
    );
    expect(persistedValue, `SQLite must retain ${originalValue.authoring_id}`).toMatchObject({
      value: originalValue.value,
      unit: originalValue.unit,
    });
  }
  writeFileSync(resolve(evidenceDir, "numeric-coverage-after-accept.json"), JSON.stringify({
    character_id: characterId,
    draft_id: draftId,
    revision: savedRow.revision,
    accepted_numeric_value: savedRow.payload.numeric.values.find(
      (item: {target_id?: string}) => item.target_id === "constellation_c2_hit",
    ),
    preserved_existing_values: before.draft.numeric.values.map((originalValue: {
      authoring_id: string;
      target_id?: string | null;
      value: string;
      unit: string;
    }) => ({
      authoring_id: originalValue.authoring_id,
      target_id: originalValue.target_id ?? null,
      value: originalValue.value,
      unit: originalValue.unit,
    })),
  }, null, 2), "utf8");
  expect(sqlite.run.audits.some((item: {stage: string; outcome: string}) =>
    item.stage === "v6_candidate_acceptance" && item.outcome === "SUCCEEDED",
  )).toBe(true);
  await review.screenshot({path: resolve(evidenceDir, "after-v6-candidate-saved-panel.png")});
  await page.screenshot({path: resolve(evidenceDir, "after-v6-candidate-saved.png"), fullPage: true});

  const finalize = await request.post(`${api}/api/combat-designer/authoring-drafts/${draftId}/finalize`, {
    data: {expected_revision: 27},
  });
  const finalizeText = await finalize.text();
  writeFileSync(resolve(evidenceDir, "finalize-rejection.json"), finalizeText, "utf8");
  expect(finalize.status(), finalizeText).toBe(409);
  const finalizeBody = JSON.parse(finalizeText);
  expect(finalizeBody.error.message).toContain("正式角色资料已变化");
  const finalization = await (await request.get(`${api}/__test__/combat-review/finalization-issues`, {
    params: {draft_id: draftId},
  })).json();
  expect(finalization.revision).toBe(27);
  expect(finalization.issues.length).toBeGreaterThan(0);
  expect(finalization.issues.some((item: {message: string}) =>
    item.message.includes("c5_q_per_stack_extra"),
  )).toBe(false);
  if (expectsUnrelatedOrphan) {
    expect(finalization.issues.some((item: {message: string}) =>
      item.message.includes("legacy_orphan"),
    )).toBe(true);
  }
  expect((await (await request.get(draftUrl)).json()).revision).toBe(27);

  await page.reload();
  await expect(page.getByTestId("combat-character-context")).toContainText("revision 27");
  await expect(page.getByTestId("v6-candidate-acceptance")).toBeVisible();
});

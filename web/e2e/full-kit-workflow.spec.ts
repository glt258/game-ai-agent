import {expect, test, type APIRequestContext, type Page} from "@playwright/test";

const fakeApi = process.env.FAKE_API_BASE ?? "http://127.0.0.1:18501";
const generationPath = "/api/combat-designer/ai/generation-runs";
const draftsPath = "/api/combat-designer/authoring-drafts";
const skillSlots = ["basic_attack", "passive", "e", "q", "support", "r"];
const constellationIds = ["C1", "C2", "C3", "C4", "C5", "C6"];

test.beforeEach(async ({page}) => {
  // The test API injects a FakeAuthoringProvider. Do not depend on a developer's
  // saved credentials for the editor's separate readiness check.
  await page.route("**/api/settings/llm", (route) => route.fulfill({json: {
    schema_version: "web-llm-provider-settings/0.1", configuration_source: "user_settings",
    configuration_status: "ready", provider: "deepseek", model: "deepseek-flash",
    base_url: "http://127.0.0.1:18501", api_key_configured: true, api_key_masked: "••••••••",
    credential_source: "user_settings", error_code: null, providers: [],
  }}));
});

type NumericEntry = {
  target_id?: string;
  authoring_id: string;
  value: string;
  level_values: string[];
};

async function readEvidence(request: APIRequestContext, characterId: string, runId?: string) {
  const response = await request.get(`${fakeApi}/__test__/combat-review/sqlite-evidence`, {
    params: {character_id: characterId, ...(runId ? {run_id: runId} : {})},
  });
  expect(response.ok()).toBeTruthy();
  const evidence = await response.json();
  expect(evidence.integrity_check).toBe("ok");
  return evidence;
}

test("a saved skill failure refreshes once and offline repair pauses before paid numeric design", async ({page, request}) => {
  await checkOfflineRecovery(page, request, "duplicate");
});

test("initial and repaired issues stay separate through offline repair and stop appearing as active errors", async ({page, request}) => {
  await checkOfflineRecovery(page, request, "linked");
});

async function checkOfflineRecovery(page: Page, request: APIRequestContext, example: "duplicate" | "linked") {
  test.setTimeout(100_000);
  const characterId = "char_combat_full_review_e2e";
  const created = await request.post(`${fakeApi}${draftsPath}`, {data: {character_id: characterId, creative_brief: "离线校验"}});
  expect(created.ok()).toBeTruthy();
  const draft = await created.json();
  const draftUrl = `${fakeApi}${draftsPath}/${draft.draft_id}`;
  try {
    // Use a real isolated Run for the draft binding and substitute only the saved failure and replay result.
    const arm = await request.post(`${fakeApi}/__test__/mechanic-recovery/fail-next-provider-call`);
    expect(arm.ok()).toBeTruthy();
    const start = await request.post(`${fakeApi}${generationPath}`, {data: {
      character_id: characterId, brief: "离线修复任务", scope: ["all"], authoring_draft_id: draft.draft_id,
      authoring_draft_revision: draft.revision, workflow_mode: "product_workbench_vnext", generation_contract: "combat_designer_v6_unified",
    }});
    expect(start.status()).toBe(202);
    const runId = (await start.json()).run_id;
    const path = `${generationPath}/${runId}`;
    const readRun = async () => (await request.get(`${fakeApi}${path}`)).json();
    await expect.poll(async () => (await readRun()).status).toBe("FAILED");
    const run = await readRun();
    run.current_stage = "skill_mechanics";
    run.stage_status.core_concept = "SUCCEEDED";
    run.stage_status.skill_mechanics = "FAILED";
    run.error = {code: "COMBAT_SKILLKIT_SKILL_IR_INVALID", reason_code: "JSON_DUPLICATE_KEY",
      stage: "skill_mechanics", message: "未完成", details: {diagnostic_artifact_status: "AVAILABLE", diagnostic_artifact_id: "fixture"}};
    const reason = example === "duplicate" ? "重复字段的值一致，保存的技能机制已通过离线校验。" : "两份技能响应已通过离线校验。";
    Object.assign(run.failure_summary, {
      category: "MECHANISM_CONTRACT_INVALID", stage: "skill_mechanics", stage_label: "技能机制展开", reason,
      next_action: {kind: "OFFLINE_REPLAY", text: "可使用已保存的响应离线修复。", provider_call_may_occur: false},
    });
    if (example === "linked") {
      const original = {
        source: "INITIAL_RESPONSE", field_path: "skills.passive", label: "被动技能", rule_code: "SKILL_ACTION_REQUIRED",
        reason: "被动没有结构化动作。", error_type: "value_error", expected_type: null, actual_type: null,
      };
      const correction = {
        ...original, source: "AUTO_REPAIR", field_path: "$", label: "动态资源结算",
        rule_code: "SCALING_VERSION_MISMATCH", reason: "纠错稿缺少资源结算参数。",
      };
      const state = {
        ...correction, field_path: "states", label: "关联状态", rule_code: "VALID_CONTENT_CHANGED",
        reason: "新增的状态需要核对。",
      };
      run.error.reason_code = "STAGE_RESPONSE_SCHEMA_INVALID";
      run.error.details.response_contract = "combat_skillkit_mechanic_intent_ir_v1";
      run.error.details.field_errors = [{...original, field_path: "skills.q.actions[0].state", message: "旧状态误报"}];
      run.failure_summary.affected_fields = [original];
      run.failure_summary.repair = {remaining_issues: [correction, state], text: "离线校验已通过。", status: "FAILED", attempts: 1};
      Object.assign(run.failure_summary.diagnostics, {field_errors: [original], repair_field_errors: [correction, state]});
    }
    const posts: string[] = [];
    let reads = 0;
    page.on("request", (call) => {
      const url = new URL(call.url());
      if (call.method() === "POST" && url.pathname.startsWith(generationPath)) posts.push(url.pathname);
      if (call.method() === "GET" && url.pathname === path) reads++;
    });
    await page.route(`**${path}`, (route) => route.fulfill({json: run}));
    await page.route(`**${path}/replay-stage`, (route) => {
      expect(route.request().postDataJSON()).toEqual({stage: "skill_mechanics"});
      run.stage_status.skill_mechanics = "SUCCEEDED";
      run.current_stage = "initial_numeric_design";
      run.error = {code: "COMBAT_SKILLKIT_OFFLINE_REPLAY_SUCCEEDED", stage: run.current_stage,
        reason_code: "OFFLINE_REPLAY_STAGE_ACCEPTED", message: "技能机制已修复。", details: {offline_replay_status: "SUCCEEDED"}};
      Object.assign(run.failure_summary, {
        title: "离线修复已通过", stage: run.current_stage, stage_label: "数值设计", reason: "技能机制已离线修复，未调用模型。",
        next_action: {kind: "EXPLICIT_RESUME", text: "确认后继续数值设计，会使用当前任务的剩余额度。", provider_call_may_occur: true},
      });
      return route.fulfill({json: run});
    });
    await page.goto("/saved-characters");
    await expect(page.getByTestId("my-works-page")).toBeVisible({timeout: 20_000});
    await page.evaluate(({runId, characterId, draftId, example}) => {
      localStorage.setItem("game-ai-agent:generation-tasks:v1", JSON.stringify({schema_version: 1, tasks: [{
        taskId: `skill:${runId}`, kind: "skill_generation", status: "FAILED", currentStage: "skill_mechanics",
        runId, characterId, draftId, canRegenerateSkill: true, generationContract: "combat_designer_v6_unified",
        generationMode: "runtime", errorMessage: example === "linked"
          ? "旧状态误报；另有 7 项字段问题列在下方；自动修复后仍有未解决问题"
          : "生成未完成，当前保存的诊断无法进一步确认具体原因。",
        notified: false, createdAt: Date.now() - 2000, updatedAt: Date.now(),
      }]}));
    }, {runId, characterId, draftId: draft.draft_id, example});
    for (let visit = 0; visit < 2; visit++) {
      await page.reload();
      await page.getByRole("button", {name: "生成任务", exact: true}).click();
      await expect(page.getByTestId("generation-task-item")).toContainText(reason);
      if (example === "linked") await expect(page.getByTestId("generation-task-item")).toContainText("初稿 1 项，自动纠错稿 2 项");
      await expect(page.getByTestId("generation-task-toast")).toHaveCount(0);
      expect(reads).toBe(1);
    }
    await page.setViewportSize({width: 390, height: 844});
    await page.getByRole("link", {name: "离线修复 · 不耗额度"}).click();
    const actions = page.getByTestId("full-kit-recovery");
    const repair = actions.getByRole("button", {name: "离线修复 · 不耗额度"});
    await expect(repair).toBeEnabled({timeout: 25_000});
    const summary = page.getByTestId("generation-failure-summary");
    await expect(summary).toContainText(reason);
    const initial = summary.getByRole("region", {name: "初稿校验记录"});
    const revised = summary.getByRole("region", {name: "自动纠错稿校验记录"});
    if (example === "linked") {
      await expect(initial.getByRole("listitem")).toHaveCount(1);
      await expect(initial).toContainText("被动没有结构化动作");
      await expect(initial).not.toContainText("资源结算");
      await expect(revised.getByRole("listitem")).toHaveCount(2);
      await expect(revised).toContainText("纠错稿缺少资源结算参数");
      await expect(revised).toContainText("新增的状态需要核对");
      await expect(revised).not.toContainText("被动没有结构化动作");
      await expect(page.getByTestId("combat-generation-run")).not.toContainText("旧状态误报");
      await summary.getByText("查看技术详情", {exact: true}).click();
      await expect(summary.getByRole("region", {name: "自动纠错稿字段诊断详情"})).toContainText("$ · SCALING_VERSION_MISMATCH");
      expect(await summary.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
    }
    await expect(actions.getByRole("button").first()).toHaveAccessibleName("离线修复 · 不耗额度");
    await expect(actions.getByRole("button", {name: "重新生成"})).toContainText("新任务 · 6 次");
    await expect(actions.getByRole("button", {name: "从中断处继续"})).toContainText("原任务 · 剩 5 次");
    expect(posts).toEqual([]);
    await repair.click();
    const next = actions.getByRole("button", {name: "继续数值设计"});
    await expect(next).toBeEnabled();
    await expect(next).toContainText("原任务 · 剩 5 次");
    await expect(page.getByTestId("generation-failure-summary")).toContainText("离线修复已通过");
    if (example === "linked") {
      await expect(summary).toContainText("修复前的历史记录");
      await expect(initial).toBeVisible();
      await expect(revised).toBeVisible();
      await expect(summary).not.toContainText("纠错稿未通过校验");
    }
    await expect(repair).toHaveCount(0);
    const center = page.getByRole("button", {name: "生成任务", exact: true});
    await center.click();
    const item = page.getByTestId("generation-task-item").filter({hasText: "已离线修复"});
    await expect(item).toContainText("前往数值设计");
    await expect(item).not.toContainText("失败");
    await page.keyboard.press("Escape");
    let confirmedBudget = "";
    page.once("dialog", async (dialog) => {
      confirmedBudget = dialog.message();
      await dialog.dismiss();
    });
    await next.click();
    expect(confirmedBudget).toContain("最多再调用模型 5 次");
    expect(posts).toEqual([`${path}/replay-stage`]);
    const saved = await (await request.get(draftUrl)).json();
    expect(saved.draft).toEqual(draft.draft);
  } finally {
    const cleanup = await request.delete(draftUrl, {data: {expected_revision: draft.revision}});
    expect(cleanup.ok()).toBeTruthy();
  }
}

for (const action of ["regenerate", "resume"] as const) {
  test(`failed full kit can ${action} with the correct request budget`, async ({page, request}) => {
    test.setTimeout(100_000);
    const characterId = "char_combat_full_review_e2e";
    const brief = "沿用已上传的文稿设计全套技能，保留原有机制并校准初始数值。";
    const created = await request.post(`${fakeApi}${draftsPath}`, {
      data: {character_id: characterId, creative_brief: "保存的简述不应替换原始请求。"},
    });
    expect(created.ok()).toBeTruthy();
    const draft = await created.json();
    const draftUrl = `${fakeApi}${draftsPath}/${draft.draft_id}`;
    try {
      // The isolated provider fails the first call. Both choices must use
      // the same original draft, even when its saved brief is different.
      const arm = await request.post(`${fakeApi}/__test__/mechanic-recovery/fail-next-provider-call`);
      expect(arm.ok()).toBeTruthy();
      const initial = await request.post(`${fakeApi}${generationPath}`, {data: {
        character_id: characterId, brief, scope: ["all"], authoring_draft_id: draft.draft_id,
        authoring_draft_revision: draft.revision, workflow_mode: "product_workbench_vnext",
        generation_contract: "combat_designer_v6_unified",
      }});
      expect(initial.status()).toBe(202);
      const failedId = (await initial.json()).run_id;
      const readRun = async (id: string) => (await request.get(`${fakeApi}${generationPath}/${id}`)).json();
      await expect.poll(async () => (await readRun(failedId)).status).toBe("FAILED");
      const failed = await readRun(failedId);
      expect(failed.provider_transport_budget).toMatchObject({limit: 6, used: 1, remaining: 5});
      const view = action === "regenerate" ? "repair" : "generation";
      const query = new URLSearchParams({character_id: characterId, run_id: failedId, draft_id: draft.draft_id, view});
      const sends: string[] = [];
      page.on("request", (call) => {
        const path = new URL(call.url()).pathname;
        if (call.method() === "POST" && (path === generationPath || path.endsWith("/resume"))) sends.push(path);
      });
      if (action === "regenerate") await page.setViewportSize({width: 390, height: 844});
      await page.goto(`/skills?${query}`);
      const actions = page.getByTestId("full-kit-recovery");
      const restart = actions.getByRole("button", {name: "重新生成", exact: true});
      const resume = actions.getByRole("button", {name: "从中断处继续", exact: true});
      await expect(restart).toBeEnabled({timeout: 25_000});
      await expect(restart).toContainText("新任务 · 6 次");
      await expect(resume).toBeEnabled();
      await expect(resume).toContainText("原任务 · 剩 5 次");
      await expect(page.getByTestId("combat-diagnosis-center")).toBeHidden();
      await restart.click();
      const dialog = page.getByRole("dialog", {name: /重新生成/});
      await expect(dialog).toContainText("可用 6 次请求");
      await expect(dialog).toContainText("保留剩余 5 次");
      await dialog.getByRole("button", {name: "取消"}).click();
      expect(sends).toEqual([]);

      // Returning to this same task from the task center can be a fragment-only
      // navigation. It may reopen consent but must never submit by itself.
      await page.evaluate(() => { window.location.hash = "regenerate-skill-kit"; });
      await expect(dialog).toBeVisible();
      await page.keyboard.press("Escape");
      await expect(dialog).toBeHidden();
      expect(sends).toEqual([]);

      if (action === "regenerate") {
        // A resume in another tab invalidates a confirmation made against
        // this failure. Recheck the original task before any paid operation.
        await restart.click();
        await page.route(`**${generationPath}/${failedId}`, (route) => route.fulfill({
          json: {...failed, revision: failed.revision + 1, status: "RUNNING", effective_status: "RUNNING"},
        }), {times: 1});
        await dialog.getByRole("button", {name: "确认重新生成"}).click();
        await expect(page.getByText(/原任务或草稿状态已变化/).first()).toBeAttached();
        expect(sends).toEqual([]);
      }

      const expectedPath = action === "regenerate" ? generationPath : `${generationPath}/${failedId}/resume`;
      const submitted = page.waitForResponse((r) => new URL(r.url()).pathname === expectedPath && r.request().method() === "POST");
      if (action === "regenerate") {
        await restart.click();
        // Dispatch both clicks before the next React paint.
        await dialog.getByRole("button", {name: "确认重新生成"}).evaluate((button: HTMLButtonElement) => {
          button.click();
          button.click();
        });
      } else {
        page.once("dialog", async (confirmation) => {
          expect(confirmation.message()).toContain("最多再调用模型 5 次");
          await confirmation.accept();
        });
        await resume.click();
      }
      const response = await submitted;
      expect(response.status()).toBe(202);
      const accepted = await response.json();
      if (action === "regenerate") {
        const body = response.request().postDataJSON();
        expect(body).toMatchObject({brief, character_id: characterId, authoring_draft_id: draft.draft_id,
          authoring_draft_revision: draft.revision, scope: ["all"], client_request_id: accepted.run_id});
        expect(body.reuse_core_from_run_id).toBeUndefined();
        expect(accepted.run_id).not.toBe(failedId);
        expect(accepted.provider_transport_budget).toMatchObject({limit: 6, used: 0, remaining: 6});
        await expect(page.getByTestId("v6-candidate-acceptance")).toBeVisible({timeout: 45_000});
        expect(new URL(page.url()).searchParams.get("run_id")).toBe(accepted.run_id);
        expect(await readRun(failedId)).toEqual(failed);
      } else {
        expect(accepted.run_id).toBe(failedId);
        expect(accepted.provider_transport_budget).toMatchObject({limit: 6, used: 1, remaining: 5});
      }
      await expect.poll(async () => (await readRun(accepted.run_id)).status, {timeout: 30_000}).toBe("SUCCEEDED");
      const final = await readRun(accepted.run_id);
      expect(final.provider_transport_budget.used).toBe(action === "regenerate" ? 4 : 5);
      expect(sends).toEqual([expectedPath]);
      const saved = await (await request.get(draftUrl)).json();
      expect(saved.revision).toBe(draft.revision);
      expect(saved.draft).toEqual(draft.draft);
    } finally {
      const cleanup = await request.delete(draftUrl, {data: {expected_revision: draft.revision}});
      expect(cleanup.ok()).toBeTruthy();
    }
  });
}

for (const scenario of [
  {label: "without a draft", characterId: "char_combat_full_review_e2e", withDraft: false, fromPlan: false},
  {label: "using a new brief on an existing draft", characterId: "char_combat_review_e2e", withDraft: true, fromPlan: false},
  {label: "from a previously saved manuscript", characterId: "char_combat_no_draft_e2e", withDraft: true, fromPlan: true},
]) {
  test(`full kit generates once and goes straight to final review ${scenario.label}`, async ({page, request}) => {
    test.setTimeout(120_000);
    const {characterId, withDraft, fromPlan} = scenario;
    const brief = "围绕积累和释放战斗资源设计全套技能，配好技能数值、等级成长与六个命座。";
    const query = new URLSearchParams({character_id: characterId, view: "generation", from: "studio"});
    const initial = await readEvidence(request, characterId);
    expect(initial.drafts).toHaveLength(0);

    try {
      if (fromPlan) {
        // Set up a pre-existing text-only work, as found after returning to an older saved plan.
        const start = await request.post(`${fakeApi}${generationPath}`, {
          data: {character_id: characterId, brief: "保留原来设计的核心玩法。", scope: ["all"],
            workflow_mode: "product_workbench_vnext", generation_contract: "combat_designer_v6_unified",
            generation_mode: "design_first"},
        });
        expect(start.status()).toBe(202);
        const source = `${fakeApi}${generationPath}/${(await start.json()).run_id}`;
        await expect.poll(async () => (await (await request.get(source)).json()).status, {timeout: 30_000}).toBe("SUCCEEDED");
        const manuscript = await (await request.get(source)).json();
        const accepted = await request.post(`${source}/design-first-review`, {data: {
          action: "accept", save_as_new: true, expected_run_revision: manuscript.revision,
          markdown: manuscript.skill_proposal.body,
        }});
        expect(accepted.ok()).toBeTruthy();
        query.set("draft_id", (await accepted.json()).authoring_draft.draft_id);
        await page.setViewportSize({width: 390, height: 844});
      } else if (withDraft) {
        const response = await request.post(`${fakeApi}${draftsPath}`, {
          data: {character_id: characterId, creative_brief: "这份已保存的要求在最终确认前必须保持原样。"},
        });
        expect(response.ok()).toBeTruthy();
        query.set("draft_id", (await response.json()).draft_id);
      }
      const before = await readEvidence(request, characterId);
      expect(before.drafts).toHaveLength(withDraft ? 1 : 0);
      const submitted: string[] = [];
      const prompts: string[] = [];
      page.on("request", (call) => {
        const path = new URL(call.url()).pathname;
        if (call.method() !== "GET" && path.startsWith("/api/combat-designer/")) {
          submitted.push(`${call.method()} ${path}`);
        }
      });
      page.on("dialog", async (dialog) => {
        prompts.push(dialog.type());
        await dialog.accept();
      });

      await page.goto(`/skills?${query}`);
      const form = page.getByTestId("design-first-start");
      await expect(form).toBeVisible({timeout: 30_000});
      await expect(form.getByTestId("design-first-generate")).toBeHidden();
      const input = form.getByLabel("Design-first 创作要求");
      if (withDraft) await expect(input).toHaveValue(before.drafts[0].payload.creative_brief);
      if (fromPlan) {
        await expect(form.getByRole("checkbox", {name: /沿用已保存的策划文稿/})).toBeChecked();
        await input.fill("");
      } else {
        await input.fill(brief);
      }
      const submit = form.getByTestId("full-kit-generate");
      await expect(submit).toHaveText("生成完整技能组");
      await expect(submit).toBeEnabled();
      const started = page.waitForResponse((response) =>
        response.request().method() === "POST" && new URL(response.url()).pathname === generationPath,
      );
      await submit.click();
      const response = await started;
      expect(response.status()).toBe(202);
      const body = response.request().postDataJSON();
      expect(body).toMatchObject({
        character_id: characterId, scope: ["all"],
        workflow_mode: "product_workbench_vnext", generation_contract: "combat_designer_v6_unified",
      });
      if (fromPlan) expect(body.brief).toContain(before.drafts[0].payload.design_first_plan.reviewed_markdown.trim());
      else expect(body.brief).toBe(brief);
      expect(body.generation_mode).toBeUndefined();
      expect(body.deliverable_scope).toBeUndefined();
      expect(body.stop_after_stage).toBeUndefined();
      expect(body.authoring_draft_id).toBe(before.drafts[0]?.draft_id);
      expect(body.authoring_draft_revision).toBe(before.drafts[0]?.revision);

      // No intermediate text acceptance or separate numeric/constellation command is sent.
      const runId = (await response.json()).run_id as string;
      const review = page.getByTestId("v6-candidate-acceptance");
      await expect(review).toBeVisible({timeout: 60_000});
      expect(new URL(page.url()).searchParams.get("view")).toBe("review");
      await expect(page.getByTestId("design-first-review")).toHaveCount(0);
      expect(prompts).toEqual(["confirm"]);
      const impactRequest = `POST ${generationPath}/${runId}/authoring-draft/candidate-impact`;
      const startRequest = `POST ${generationPath}`;
      const run = await (await request.get(`${fakeApi}${generationPath}/${runId}`)).json();
      expect(run).toMatchObject({
        status: "SUCCEEDED", pipeline_version: 6, generation_mode: "runtime",
        stage_status: {core_concept: "SUCCEEDED", skill_mechanics: "SUCCEEDED",
          initial_numeric_design: "SUCCEEDED", numeric_constellations: "SUCCEEDED"},
      });
      for (const slot of skillSlots) {
        expect(run.skill_proposal.skills[slot].status).toBe("DEFINED");
        expect(run.final_kit.skills[slot].name).toBeTruthy();
        await expect(review.getByTestId(`v6-skill-review-${slot}`)).toContainText("合成机制建议");
      }
      const design = run.integrated_numeric_design;
      expect(design.status).toBe("CALIBRATED");
      expect(design.initial.proposal.constellations).toHaveLength(6);
      expect(design.calibrated.proposal.values.length).toBeGreaterThan(0);
      expect(design.calibration_changes.length).toBeGreaterThan(0);
      const correction = design.calibration_changes[0];
      await expect(review.getByTestId(`v6-numeric-row-${correction.target_id}`)).toContainText(String(correction.after));
      await expect(review.getByTestId("v6-constellation-relations").locator("article")).toHaveCount(6);
      const calls = await (await request.get(`${fakeApi}/__test__/provider-calls`)).json();

      // The impact endpoint checks the complete selection without another model request or a manual step.
      await expect(review.getByTestId("v6-save-draft")).toBeEnabled();
      if (fromPlan) {
        const action = await review.getByTestId("v6-save-draft").boundingBox();
        expect(action).not.toBeNull();
        expect(action!.x).toBeGreaterThanOrEqual(0);
        expect(action!.x + action!.width).toBeLessThanOrEqual(390);
      }
      expect(submitted).toContain(impactRequest);
      expect(submitted.filter((call) => call !== impactRequest)).toEqual([startRequest]);
      expect((await readEvidence(request, characterId, runId)).drafts).toEqual(before.drafts);
      await review.getByTestId("v6-save-draft").click();
      await expect(page.getByTestId("v6-candidate-history")).toBeVisible({timeout: 15_000});
      const after = await readEvidence(request, characterId, runId);
      expect(after.drafts).toHaveLength(1);
      const saved = after.drafts[0];
      if (withDraft) expect(saved.draft_id).toBe(before.drafts[0].draft_id);
      expect(saved.revision).toBe((before.drafts[0]?.revision ?? 0) + 1);
      // The generation service normalizes surrounding whitespace on submission.
      expect(saved.payload.creative_brief).toBe(body.brief.trim());
      if (fromPlan) expect(saved.payload.design_first_plan).toEqual(before.drafts[0].payload.design_first_plan);
      expect(saved.payload.finalization.status).toBe("IN_PROGRESS");
      expect(Object.keys(saved.payload.skills).sort()).toEqual([...skillSlots].sort());
      const numeric = saved.payload.numeric;
      expect(numeric.constellations.map((item: {id: string}) => item.id).sort()).toEqual(constellationIds);
      for (const item of numeric.constellations) expect(item.effect.trim()).toBeTruthy();
      const values = numeric.values as NumericEntry[];
      expect(values).toHaveLength(design.calibrated.proposal.values.length);
      const calibrated = values.find((item) => (item.target_id ?? item.authoring_id) === correction.target_id);
      expect(Number(calibrated?.value)).toBe(Number(correction.after));
      const stored = await (await request.get(`${fakeApi}${draftsPath}/${saved.draft_id}`)).json();
      expect(stored.completion_plan).toMatchObject({needs_constellations: false, needs_numeric_values: false});
      const growing = stored.numeric_target_catalog.targets.filter(
        (target: {growth_policy: string}) => target.growth_policy === "REQUIRED",
      );
      expect(growing.length).toBeGreaterThan(0);
      for (const target of growing) {
        const entry = values.find((item) => (item.target_id ?? item.authoring_id) === target.key);
        expect(entry?.level_values, target.key).toHaveLength(15);
      }

      await page.reload();
      await expect(page.getByTestId("v6-candidate-history")).toBeVisible({timeout: 20_000});
      await expect(page.getByTestId("v6-candidate-acceptance")).toHaveCount(0);
      expect(new URL(page.url()).searchParams.get("draft_id")).toBe(saved.draft_id);
      await page.getByRole("tab", {name: "成长与命座"}).click();
      const savedNumbers = page.getByTestId("saved-kit-numbers");
      await expect(savedNumbers).toBeVisible();
      await expect(savedNumbers.locator("[data-numeric-entry]")).toHaveCount(values.length);
      await expect(savedNumbers.getByText(/15 级/).first()).toBeVisible();
      expect(submitted.filter((call) => call !== impactRequest)).toEqual([
        startRequest, `POST ${generationPath}/${runId}/authoring-draft/apply-candidate`,
      ]);
      expect(await (await request.get(`${fakeApi}/__test__/provider-calls`)).json()).toEqual(calls);
    } finally {
      // The fixture begins with no drafts, and the isolated API owns this synthetic character.
      for (const draft of (await readEvidence(request, characterId)).drafts) {
        const cleanup = await request.delete(`${fakeApi}${draftsPath}/${draft.draft_id}`, {
          data: {expected_revision: draft.revision},
        });
        expect(cleanup.ok()).toBeTruthy();
      }
    }
  });
}

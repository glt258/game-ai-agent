import {mkdirSync} from "node:fs";
import {resolve} from "node:path";
import {expect, test} from "@playwright/test";

const api = "http://127.0.0.1:18501";

test("historical evidence creates an isolated editable review and persists only accepted mechanics", async ({page, request}) => {
  test.setTimeout(90000);
  const fixture = await (await request.get(`${api}/__test__/mechanic-recovery/evidence-fixture`)).json();
  const draftUrl = `${api}/api/combat-designer/authoring-drafts/${fixture.draft_id}`;
  const before = await (await request.get(draftUrl)).json();
  const calls = (await (await request.get(`${api}/__test__/mechanic-recovery/provider-calls`)).json()).calls;
  await page.route("**/api/**", async (route) => {
    const url = new URL(route.request().url());
    const response = await route.fetch({url: `${api}${url.pathname}${url.search}`});
    await route.fulfill({response});
  });
  await page.goto(`/skills?character_id=${fixture.character_id}&draft_id=${fixture.draft_id}&view=review&from=studio`);
  const restore = page.getByRole("button", {name: "从已有证据恢复候选（无费用）", exact: true});
  await expect(restore).toBeEnabled({timeout: 30000});
  const responsePromise = page.waitForResponse((r) => r.request().method() === "POST" && r.url().endsWith("/propose-mechanic-recovery"));
  await restore.click();
  const response = await responsePromise;
  expect(response.status()).toBe(200);
  const proposal = await response.json();
  expect(proposal.provider_call_count).toBe(0);
  expect(proposal.numeric_evidence.values[0].value).toBe("8");
  expect(proposal.skill_suggestions.map((item: {slot: string}) => item.slot)).toContain("basic_attack");
  const review = page.getByTestId("mechanic-recovery-review");
  await expect(review).toContainText("0 次模型调用");
  await expect(review).toContainText("缺少与原文唯一匹配的状态定义");
  await expect(review).toContainText("8 seconds");
  const afterPreview = await (await request.get(draftUrl)).json();
  expect(afterPreview.draft).toEqual(before.draft);
  expect(afterPreview.revision).toBe(before.revision);
  await page.reload();
  await expect(page.getByTestId("mechanic-recovery-review")).toContainText("0 次模型调用", {timeout: 30000});
  const basic = page.getByTestId("mechanic-recovery-skills-basic_attack");
  await basic.getByRole("button", {name: "拒绝建议", exact: true}).click();
  expect((await (await request.get(draftUrl)).json()).draft).toEqual(before.draft);
  await basic.getByRole("button", {name: "载入编辑器修改", exact: true}).click();
  await basic.getByRole("button", {name: "确认采用当前编辑", exact: true}).click();
  const output = resolve(process.env.COMBAT_DESIGNER_EVIDENCE_DIR ?? "test-results");
  mkdirSync(output, {recursive: true});
  await page.getByTestId("mechanic-recovery-review").screenshot({path: resolve(output, "historical-evidence-review-panel.png")});
  await page.screenshot({path: resolve(output, "historical-evidence-review.png"), fullPage: true});
  await page.getByRole("button", {name: "保存已确认项并重新检查", exact: true}).click();
  await expect.poll(async () => (await (await request.get(draftUrl)).json()).revision).toBe(before.revision + 1);
  const saved = await (await request.get(draftUrl)).json();
  expect(saved.typed_mechanic_sync.skills.basic_attack).toBe("CURRENT");
  expect(saved.draft.skills.e).toEqual(before.draft.skills.e);
  expect(saved.draft.skills.q).toEqual(before.draft.skills.q);
  expect(saved.draft.numeric).toEqual(before.draft.numeric);
  const sqlite = await (await request.get(`${api}/__test__/combat-review/sqlite-evidence`, {
    params: {character_id: fixture.character_id, run_id: fixture.run_id},
  })).json();
  expect(sqlite.storage).toBe("sqlite_file");
  expect(sqlite.integrity_check).toBe("ok");
  expect(sqlite.drafts.find((row: {draft_id: string}) => row.draft_id === fixture.draft_id).payload).toEqual(saved.draft);
  await page.reload();
  await expect(page.getByTestId("combat-character-context")).toContainText(`revision ${saved.revision}`, {timeout: 30000});
  expect((await (await request.get(draftUrl)).json()).draft).toEqual(saved.draft);
  expect((await (await request.get(`${api}/__test__/mechanic-recovery/provider-calls`)).json()).calls).toBe(calls);
});

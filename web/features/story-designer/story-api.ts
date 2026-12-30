import {ApiClientError, request} from "../../lib/api/client";
import type {StoryDraft, StoryRecord, StorySummary} from "./story-model";

function object(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object";
}

function isSummary(value: unknown): value is StorySummary {
  return object(value) && typeof value.id === "string" && !!value.id
    && typeof value.title === "string" && typeof value.revision === "number"
    && Number.isInteger(value.revision) && value.revision > 0
    && typeof value.updated_at === "string" && Number.isFinite(Date.parse(value.updated_at));
}

// Reject unusable editor state before replacing a manuscript already on screen.
function isStory(value: unknown): value is StoryRecord {
  if (!isSummary(value) || !("draft" in value) || !object(value.draft)) return false;
  const draft = value.draft;
  return draft.title === value.title && typeof draft.brief === "string"
    && Array.isArray(draft.reference_ids) && draft.reference_ids.every((id) => typeof id === "string")
    && Array.isArray(draft.scenes) && draft.scenes.length > 0
    && draft.scenes.every((scene) => object(scene) && typeof scene.id === "string" && !!scene.id
      && typeof scene.title === "string" && typeof scene.objective === "string" && typeof scene.script === "string")
    && new Set(draft.scenes.map((scene) => scene.id)).size === draft.scenes.length;
}

const invalidResponse = "STORY_DRAFT_RESPONSE_INVALID";
const base = "/story-drafts";
const path = (id: string) => base + "/" + encodeURIComponent(id);

export const storyApi = {
  async list() {
    const body = await request(base, {method: "GET", cache: "no-store"},
      (v): v is {drafts: StorySummary[]} => object(v) && Array.isArray(v.drafts) && v.drafts.every(isSummary),
      invalidResponse);
    return body.drafts;
  },
  get(id: string, version?: number) {
    const route = version === undefined ? path(id) : path(id) + "/versions/" + version;
    return request(route, {method: "GET", cache: "no-store"}, isStory, invalidResponse);
  },
  async history(id: string) {
    const body = await request(path(id) + "/versions", {method: "GET", cache: "no-store"},
      (v): v is {versions: StorySummary[]} => object(v) && Array.isArray(v.versions) && v.versions.every(isSummary),
      invalidResponse);
    return body.versions;
  },
  save(draft: StoryDraft, current: StorySummary | null) {
    return request(current ? path(current.id) : base, {
      method: current ? "PUT" : "POST",
      body: JSON.stringify(current ? {draft, expected_revision: current.revision} : {draft}),
    }, isStory, invalidResponse);
  },
};

export function storyError(error: unknown): string {
  if (!(error instanceof ApiClientError)) return error instanceof Error ? error.message : "操作失败，请重试。";
  if (error.statusCode === 409) return "这份草稿在别处有了新版本。可将当前内容另存为新稿，或从草稿库打开最新版。";
  if (error.statusCode === 404) return "找不到这份草稿或版本，请重新打开草稿库。";
  if (error.statusCode === 422) return "请检查标题、场景和字数限制，整份草稿最多 50 万字。";
  if (error.statusCode === 0) return "无法连接本地 Studio，当前内容仍在编辑器中。请检查服务后重试。";
  if (error.payload.error.code === invalidResponse) return "剧情数据格式异常，未替换当前内容。请检查服务版本。";
  return error.message;
}

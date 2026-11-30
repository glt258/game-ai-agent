export type ArtAssetCharacterKind = "canon" | "draft";
export type ArtAssetStatus =
  | "pending"
  | "needs_revision"
  | "adopted"
  | "deprecated"
  | "archived";

export interface ArtAssetType {
  id: string;
  label: string;
}

export interface ArtAssetCharacter {
  character_id: string;
  character_kind: ArtAssetCharacterKind;
  display_name: string;
  summary: string;
  current_portrait_version_id: string | null;
  current_portrait_image_url: string | null;
  pending_count: number;
}

export interface ArtAssetVersion {
  version_id: string;
  version_number: number;
  status: ArtAssetStatus;
  source: string | null;
  author_or_model: string | null;
  prompt: string | null;
  design_notes: string;
  review_notes: string;
  original_filename: string;
  mime_type: string;
  byte_size: number;
  width: number;
  height: number;
  content_sha256: string;
  created_at: string;
  updated_at: string;
  is_current_portrait: boolean;
  image_url: string;
}

export interface ArtAssetSeries {
  asset_id: string;
  character_id: string;
  character_kind: ArtAssetCharacterKind;
  asset_type: string;
  asset_name: string;
  created_at: string;
  updated_at: string;
  versions: ArtAssetVersion[];
}

export interface ArtAssetCharactersResponse {
  schema_version: "web-art-asset-characters/0.1";
  characters: ArtAssetCharacter[];
  total: number;
  pending_count: number;
  asset_types: ArtAssetType[];
}

export interface ArtAssetListResponse {
  schema_version: "web-art-asset-list/0.1";
  character_id: string;
  character_kind: ArtAssetCharacterKind;
  assets: ArtAssetSeries[];
  pending_count: number;
  asset_types: ArtAssetType[];
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

async function readJson<T>(response: Response): Promise<T> {
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  if (!response.ok) {
    const message = isRecord(body)
      && isRecord(body.error)
      && typeof body.error.message === "string"
      ? body.error.message
      : `美术资产请求失败（HTTP ${response.status}）。`;
    throw new Error(message);
  }
  return body as T;
}

export function artAssetImageUrl(versionId: string): string {
  return `/api/art-assets/versions/${encodeURIComponent(versionId)}/image`;
}

export async function getArtAssetCharacters(): Promise<ArtAssetCharactersResponse> {
  const response = await fetch("/api/art-assets/characters", {cache: "no-store"});
  return readJson<ArtAssetCharactersResponse>(response);
}

export async function getArtAssets(
  character: Pick<ArtAssetCharacter, "character_id" | "character_kind">,
): Promise<ArtAssetListResponse> {
  const query = new URLSearchParams({
    character_id: character.character_id,
    character_kind: character.character_kind,
  });
  const response = await fetch(`/api/art-assets?${query.toString()}`, {cache: "no-store"});
  return readJson<ArtAssetListResponse>(response);
}

export async function uploadArtAsset(form: FormData): Promise<ArtAssetListResponse> {
  const response = await fetch("/api/art-assets", {method: "POST", body: form});
  return readJson<ArtAssetListResponse>(response);
}

export async function uploadArtAssetVersion(
  assetId: string,
  form: FormData,
): Promise<ArtAssetListResponse> {
  const response = await fetch(
    `/api/art-assets/${encodeURIComponent(assetId)}/versions`,
    {method: "POST", body: form},
  );
  return readJson<ArtAssetListResponse>(response);
}

export async function reviewArtAssetVersion(
  versionId: string,
  input: {status: ArtAssetStatus; review_notes?: string; set_as_main?: boolean},
): Promise<ArtAssetListResponse> {
  const response = await fetch(
    `/api/art-assets/versions/${encodeURIComponent(versionId)}/review`,
    {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(input),
    },
  );
  return readJson<ArtAssetListResponse>(response);
}

export async function updateArtAssetNotes(
  versionId: string,
  input: {design_notes: string; review_notes: string},
): Promise<ArtAssetListResponse> {
  const response = await fetch(
    `/api/art-assets/versions/${encodeURIComponent(versionId)}/notes`,
    {
      method: "PATCH",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(input),
    },
  );
  return readJson<ArtAssetListResponse>(response);
}

export async function deleteArtAssetVersion(versionId: string): Promise<void> {
  const response = await fetch(
    `/api/art-assets/versions/${encodeURIComponent(versionId)}`,
    {method: "DELETE"},
  );
  if (!response.ok) {
    let message = `删除美术资产失败（HTTP ${response.status}）。`;
    try {
      const body: unknown = await response.json();
      if (isRecord(body) && isRecord(body.error) && typeof body.error.message === "string") {
        message = body.error.message;
      }
    } catch {
      // The response may have no JSON body; retain the useful HTTP status.
    }
    throw new Error(message);
  }
}

---
type: architecture
title: Art Assets V1
description: Local character art asset upload, review, version history, and current portrait storage boundary.
status: current
confidence: high
created: 2026-11-30
updated: 2026-11-30
tags: [studio, art-assets, persistence, private-content]
related: ["[[decisions/canon-authority]]", "../../docs/cli_and_studio_startup_contract_v0.1.md"]
sources: ["src/persistence/art_assets.py", "src/web/services/art_assets.py", "src/web/routes/art_assets.py", "web/features/art-assets"]
---

# Art Assets V1

Art Assets is a local Studio workspace for user-created character art. It does not call an image model, write Canon, or promote a saved character draft.

## Storage and privacy

- Image bytes and version metadata live in the same configured Studio SQLite file used by the existing persistence unit of work. Images are stored byte-for-byte in a BLOB; PNG transparency, dimensions, and source encoding are retained.
- The art tables are an additive, versioned extension (`art_asset_meta.schema_version = 1`). They are created in the first upload transaction, so the core Studio schema version and explicit-database startup checks do not change.
- Upload commits pass through `PersistenceUnitOfWork`, including its transaction, backup watermark, and integrity checks. A failed upload rolls back both metadata and image bytes.
- Public Git ignores SQLite database files and the `private/` tree. Art Assets does not create image files under the repository or add real artwork to tracked fixtures.
- Image reads use a version ID lookup in the configured local database. User filenames are display metadata only and never become filesystem paths.

## Identity and version model

- A series represents an independent design asset, identified by `asset_id`; every upload under that series adds an immutable `version_id` and increasing version number.
- Roles are keyed by `(character_kind, character_id)`. `canon` uses the existing stable Canon entity ID; `draft` uses the existing saved Studio character ID. Names are labels only.
- The current formal portrait is one pointer per role in `art_asset_current_portraits`. Only an adopted formal illustration can be selected. Replacing it leaves previous image versions intact; deleting or retiring the pointed version clears the pointer.
- Other adopted types remain independent and do not change the formal portrait or any Canon status.

## Upload boundary

The API accepts decoded PNG, JPEG, and WebP images up to 25 MiB and 40 million pixels. Pillow verifies the actual image encoding; filename extension and client MIME type are not trusted. The browser previews the selected bytes before upload and sends no model/provider request.

Add or change type labels in `ART_ASSET_TYPES` in `src/web/services/art_assets.py`; the database stores the type key as text so new types do not require a schema migration.

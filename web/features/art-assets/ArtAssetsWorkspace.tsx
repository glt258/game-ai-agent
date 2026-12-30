"use client";

import Link from "next/link";
import Image from "next/image";
import {useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState} from "react";

import {
  artAssetImageUrl,
  deleteArtAssetVersion,
  getArtAssetCharacters,
  getArtAssets,
  reviewArtAssetVersion,
  updateArtAssetNotes,
  uploadArtAsset,
  uploadArtAssetVersion,
  type ArtAssetCharacter,
  type ArtAssetCharacterKind,
  type ArtAssetListResponse,
  type ArtAssetSeries,
  type ArtAssetStatus,
  type ArtAssetType,
  type ArtAssetVersion,
} from "./api";
import styles from "./ArtAssetsWorkspace.module.css";

function roleKey(character: Pick<ArtAssetCharacter, "character_id" | "character_kind">): string {
  return `${character.character_kind}:${character.character_id}`;
}

function statusLabel(status: ArtAssetStatus): string {
  const labels: Record<ArtAssetStatus, string> = {
    pending: "待审核",
    needs_revision: "待修改",
    adopted: "已采用",
    deprecated: "已弃用",
    archived: "已归档",
  };
  return labels[status];
}

function statusTone(status: ArtAssetStatus): string {
  if (status === "adopted") return styles.statusAdopted;
  if (status === "pending") return styles.statusPending;
  if (status === "needs_revision") return styles.statusRevision;
  if (status === "deprecated") return styles.statusDeprecated;
  return styles.statusArchived;
}

function formatDate(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.valueOf())
    ? "时间未知"
    : new Intl.DateTimeFormat("zh-CN", {month: "short", day: "numeric", hour: "2-digit", minute: "2-digit"}).format(date);
}

function formatSize(bytes: number): string {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function characterKindLabel(kind: ArtAssetCharacterKind): string {
  return kind === "canon" ? "正式角色" : "工作台草稿";
}

function ImagePlaceholder({name, compact = false}: {name: string; compact?: boolean}) {
  return (
    <div className={compact ? styles.placeholderCompact : styles.placeholder} aria-label="立绘待补">
      <span aria-hidden="true">{name.slice(0, 1) || "?"}</span>
      <strong>立绘待补</strong>
    </div>
  );
}

function ArtImage({
  src,
  alt,
  className,
  onClick,
}: {
  src: string;
  alt: string;
  className?: string;
  onClick?: () => void;
}) {
  return (
    <button className={`${styles.imageCanvas} ${className ?? ""}`} type="button" onClick={onClick} aria-label={`放大查看：${alt}`}>
      <Image src={src} alt={alt} fill sizes="(max-width: 660px) 90vw, 28vw" unoptimized style={{objectFit: "contain"}} />
      <span className={styles.zoomHint}>点击放大</span>
    </button>
  );
}

function AssetDialog({label, labelledBy, onClose, children}: {
  label?: string;
  labelledBy?: string;
  onClose: () => void;
  children: React.ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    dialog.querySelector("button")?.focus({preventScroll: true});
    return () => dialog.close();
  }, []);
  return <dialog
    ref={ref}
    className={styles.overlay}
    aria-label={label}
    aria-labelledby={labelledBy}
    onClick={(event) => { if (event.target === event.currentTarget) onClose(); }}
    onCancel={(event) => {
      // All exit paths must respect pending saves and the unsaved-input confirmation.
      event.preventDefault();
      onClose();
    }}
  >{children}</dialog>;
}

function UploadDialog({
  characters,
  initialCharacter,
  series,
  types,
  onClose,
  onUploaded,
}: {
  characters: ArtAssetCharacter[];
  initialCharacter: ArtAssetCharacter;
  series: ArtAssetSeries | null;
  types: ArtAssetType[];
  onClose: () => void;
  onUploaded: (response: ArtAssetListResponse) => void;
}) {
  const [characterKey, setCharacterKey] = useState(roleKey(initialCharacter));
  const [assetType, setAssetType] = useState(series?.asset_type ?? "formal_illustration");
  const [assetName, setAssetName] = useState(series?.asset_name ?? `${initialCharacter.display_name} · 正式立绘`);
  const [nameTouched, setNameTouched] = useState(false);
  const [source, setSource] = useState("");
  const [authorOrModel, setAuthorOrModel] = useState("");
  const [prompt, setPrompt] = useState("");
  const [designNotes, setDesignNotes] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const previewUrlRef = useRef<string | null>(null);
  const selectedCharacter = characters.find((item) => roleKey(item) === characterKey) ?? initialCharacter;
  const selectedTypeLabel = types.find((item) => item.id === assetType)?.label ?? "美术资产";
  const effectiveAssetName = nameTouched ? assetName : `${selectedCharacter.display_name} · ${selectedTypeLabel}`;
  const requestClose = () => {
    if (busy) return;
    const edited = file || source || authorOrModel || prompt || designNotes || nameTouched
      || characterKey !== roleKey(initialCharacter) || assetType !== (series?.asset_type ?? "formal_illustration");
    if (!edited || window.confirm("关闭后会丢失已选图片和填写的内容。确认放弃本次提交？")) onClose();
  };

  useEffect(() => () => {
    if (previewUrlRef.current) URL.revokeObjectURL(previewUrlRef.current);
  }, []);

  const chooseFile = (candidate: File | null) => {
    if (busy) return;
    setError(null);
    if (!candidate) {
      if (inputRef.current) inputRef.current.value = "";
      if (previewUrlRef.current) URL.revokeObjectURL(previewUrlRef.current);
      previewUrlRef.current = null;
      setPreviewUrl(null);
      setFile(null);
      return;
    }
    const supported = ["image/png", "image/jpeg", "image/webp"].includes(candidate.type);
    if (!supported) {
      setError("请选择 PNG、JPEG 或 WebP 图片。");
      return;
    }
    if (candidate.size > 25 * 1024 * 1024) {
      setError("图片不能超过 25 MiB。");
      return;
    }
    if (previewUrlRef.current) URL.revokeObjectURL(previewUrlRef.current);
    previewUrlRef.current = URL.createObjectURL(candidate);
    setPreviewUrl(previewUrlRef.current);
    setFile(candidate);
  };

  const onPaste = (event: React.ClipboardEvent<HTMLElement>) => {
    const imageItem = Array.from(event.clipboardData.items).find((item) => item.type.startsWith("image/"));
    if (!imageItem) return;
    const pasted = imageItem.getAsFile();
    if (pasted) {
      event.preventDefault();
      const extension = pasted.type === "image/webp" ? "webp" : pasted.type === "image/jpeg" ? "jpg" : "png";
      chooseFile(new File([pasted], `clipboard-image.${extension}`, {type: pasted.type}));
    }
  };

  const onDrop = (event: React.DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    const dropped = event.dataTransfer.files[0];
    if (dropped) chooseFile(dropped);
  };

  const submit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (busy) return;
    if (!file) {
      setError("请先选择或粘贴图片，并确认预览后再提交。");
      return;
    }
    setBusy(true);
    setError(null);
    const form = new FormData();
    form.append("file", file);
    form.append("source", source);
    form.append("author_or_model", authorOrModel);
    form.append("prompt", prompt);
    form.append("design_notes", designNotes);
    try {
      let response: ArtAssetListResponse;
      if (!series) {
        form.append("character_id", selectedCharacter.character_id);
        form.append("character_kind", selectedCharacter.character_kind);
        form.append("asset_type", assetType);
        form.append("asset_name", effectiveAssetName);
        response = await uploadArtAsset(form);
      } else {
        response = await uploadArtAssetVersion(series.asset_id, form);
      }
      onUploaded(response);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "图片上传失败，请重试。 ");
    } finally {
      setBusy(false);
    }
  };

  return (
    <AssetDialog labelledBy="upload-title" onClose={requestClose}>
      <section className={styles.uploadDialog} onPaste={onPaste}>
        <div className={styles.dialogHeading}>
          <div>
            <p className={styles.eyebrow}>{series ? "版本管理" : "新建美术资产"}</p>
            <h2 id="upload-title">{series ? `为「${series.asset_name}」提交新版本` : "提交角色美术资产"}</h2>
            <p>保留原始图片文件，不裁切、不压缩。上传后会进入待审核列表。</p>
          </div>
          <button className={styles.iconButton} type="button" disabled={busy} onClick={requestClose} aria-label="关闭上传窗口">×</button>
        </div>

        <form className={styles.uploadForm} onSubmit={(event) => void submit(event)}>
          <div className={styles.uploadFields} inert={busy}>
            {series ? (
              <div className={styles.readonlyField}>
                <span>关联角色</span>
                <strong>{initialCharacter.display_name} · {characterKindLabel(initialCharacter.character_kind)}</strong>
              </div>
            ) : (
              <label className={styles.field}>
                <span>关联角色 <b>必填</b></span>
                <select value={characterKey} onChange={(event) => setCharacterKey(event.target.value)}>
                  {characters.map((character) => (
                    <option key={roleKey(character)} value={roleKey(character)}>
                      {character.display_name} · {characterKindLabel(character.character_kind)}
                    </option>
                  ))}
                </select>
              </label>
            )}

            {series ? (
              <div className={styles.readonlyField}>
                <span>资产类型</span>
                <strong>{types.find((item) => item.id === series.asset_type)?.label ?? "其他"}</strong>
              </div>
            ) : (
              <label className={styles.field}>
                <span>资产类型 <b>必填</b></span>
                <select value={assetType} onChange={(event) => setAssetType(event.target.value)}>
                  {types.map((type) => <option key={type.id} value={type.id}>{type.label}</option>)}
                </select>
              </label>
            )}

            {!series && (
              <label className={styles.field}>
                <span>资产名称</span>
                <input value={effectiveAssetName} maxLength={160} onChange={(event) => {setNameTouched(true); setAssetName(event.target.value);}} />
              </label>
            )}
            <label className={styles.field}>
              <span>创作来源 <small>可选</small></span>
              <input value={source} maxLength={200} placeholder="例如：外部绘图模型、人工绘制" onChange={(event) => setSource(event.target.value)} />
            </label>
            <label className={styles.field}>
              <span>作者或使用模型 <small>可选</small></span>
              <input value={authorOrModel} maxLength={200} placeholder="例如：作者名称或模型名称" onChange={(event) => setAuthorOrModel(event.target.value)} />
            </label>
            <label className={`${styles.field} ${styles.fullField}`}>
              <span>绘图提示词 <small>可选</small></span>
              <textarea value={prompt} maxLength={12000} rows={3} placeholder="可留空；填写后可以在版本卡片中复制" onChange={(event) => setPrompt(event.target.value)} />
            </label>
            <label className={`${styles.field} ${styles.fullField}`}>
              <span>设计备注 <small>可选</small></span>
              <textarea value={designNotes} maxLength={4000} rows={3} placeholder="记录服装、配色、构图等设计说明" onChange={(event) => setDesignNotes(event.target.value)} />
            </label>
          </div>

          <div
            className={styles.dropZone}
            inert={busy}
            onDragOver={(event) => event.preventDefault()}
            onDrop={onDrop}
            tabIndex={0}
            aria-label="图片预览和拖放区域"
          >
            {previewUrl ? (
              <div className={styles.uploadPreview}>
                <div className={styles.uploadPreviewImage}>
                  <Image src={previewUrl} alt="上传前图片预览" fill sizes="(max-width: 660px) 90vw, 210px" unoptimized style={{objectFit: "contain"}} />
                </div>
                <div className={styles.fileCaption}>
                  <strong>{file?.name}</strong>
                  <span>{file ? formatSize(file.size) : ""} · 保持原始宽高比</span>
                </div>
                <button className={styles.quietButton} type="button" onClick={() => chooseFile(null)}>移除图片</button>
              </div>
            ) : (
              <div className={styles.dropPrompt}>
                <div className={styles.uploadGlyph} aria-hidden="true">＋</div>
                <strong>拖入图片、粘贴剪贴板图片，或从本地选择</strong>
                <span>支持 PNG、JPEG、WebP，包括透明背景；单张不超过 25 MiB</span>
                <button className={styles.secondaryButton} type="button" onClick={() => inputRef.current?.click()}>选择本地图片</button>
              </div>
            )}
            <input
              ref={inputRef}
              className={styles.hiddenInput}
              type="file"
              accept="image/png,image/jpeg,image/webp"
              onChange={(event) => chooseFile(event.target.files?.[0] ?? null)}
              aria-label="选择图片文件"
            />
          </div>
          {error && <p className={styles.errorMessage} role="alert">{error}</p>}
          <div className={styles.dialogActions}>
            <button className={styles.quietButton} type="button" disabled={busy} onClick={requestClose}>取消</button>
            <button className={styles.primaryButton} type="submit" disabled={busy || characters.length === 0}>
              {busy ? "正在保存…" : series ? "提交新版本" : "提交待审核资产"}
            </button>
          </div>
        </form>
      </section>
    </AssetDialog>
  );
}

function VersionCard({
  series,
  version,
  typeLabel,
  selectedForCompare,
  onCompareChange,
  onOpenImage,
  onReview,
  onEditNotes,
  onDelete,
  onCopyPrompt,
}: {
  series: ArtAssetSeries;
  version: ArtAssetVersion;
  typeLabel: string;
  selectedForCompare: boolean;
  onCompareChange: (versionId: string, checked: boolean) => void;
  onOpenImage: (version: ArtAssetVersion, assetName: string) => void;
  onReview: (version: ArtAssetVersion, status: ArtAssetStatus, setAsMain?: boolean, reviewNotes?: string) => void;
  onEditNotes: (version: ArtAssetVersion, assetName: string) => void;
  onDelete: (version: ArtAssetVersion, assetName: string) => void;
  onCopyPrompt: (prompt: string) => void;
}) {
  const [feedbackOpen, setFeedbackOpen] = useState(false);
  const [feedback, setFeedback] = useState(version.review_notes);
  const formalIllustration = series.asset_type === "formal_illustration";

  return (
    <article className={styles.versionCard}>
      <div className={styles.versionImageWrap}>
        <ArtImage src={version.image_url} alt={`${series.asset_name} V${version.version_number}`} onClick={() => onOpenImage(version, series.asset_name)} />
        {version.is_current_portrait && <span className={styles.mainPortraitBadge}>当前正式立绘</span>}
      </div>
      <div className={styles.versionBody}>
        <div className={styles.versionHeading}>
          <div>
            <span className={styles.versionNumber}>V{version.version_number}</span>
            <h3>{series.asset_name}</h3>
          </div>
          <span className={`${styles.statusBadge} ${statusTone(version.status)}`}>{statusLabel(version.status)}</span>
        </div>
        <p className={styles.assetTypeLine}>{typeLabel} · {formatDate(version.created_at)}</p>
        <p className={styles.imageMeta}>{version.width} × {version.height} · {formatSize(version.byte_size)} · {version.original_filename}</p>
        {version.source && <p className={styles.metadataLine}><span>来源</span>{version.source}</p>}
        {version.author_or_model && <p className={styles.metadataLine}><span>作者 / 模型</span>{version.author_or_model}</p>}
        {version.design_notes && <p className={styles.noteText}>{version.design_notes}</p>}
        {version.review_notes && <p className={styles.reviewText}><span>修改意见：</span>{version.review_notes}</p>}
        <div className={styles.versionTools}>
          <label className={styles.compareCheckbox}>
            <input type="checkbox" checked={selectedForCompare} onChange={(event) => onCompareChange(version.version_id, event.target.checked)} />
            <span>加入对比</span>
          </label>
          {version.prompt && <button className={styles.textAction} type="button" onClick={() => onCopyPrompt(version.prompt ?? "")}>复制提示词</button>}
          <button className={styles.textAction} type="button" onClick={() => onEditNotes(version, series.asset_name)}>编辑备注</button>
          <a className={styles.textAction} href={artAssetImageUrl(version.version_id)} target="_blank" rel="noreferrer">查看原图</a>
        </div>
        {feedbackOpen && (
          <div className={styles.feedbackEditor}>
            <label>
              <span>修改意见</span>
              <textarea value={feedback} maxLength={2000} rows={3} placeholder="说明需要调整的部分" onChange={(event) => setFeedback(event.target.value)} />
            </label>
            <div>
              <button className={styles.textAction} type="button" onClick={() => setFeedbackOpen(false)}>取消</button>
              <button className={styles.textAction} type="button" onClick={() => {onReview(version, "needs_revision", false, feedback); setFeedbackOpen(false);}}>保存意见并待修改</button>
            </div>
          </div>
        )}
        <div className={styles.reviewActions}>
          {formalIllustration ? (
            version.is_current_portrait
              ? <span className={styles.currentLabel}>已作为当前正式立绘</span>
              : <button className={styles.primaryButton} type="button" onClick={() => onReview(version, "adopted", true)}>采用并设为正式立绘</button>
          ) : version.status === "adopted" ? (
            <span className={styles.currentLabel}>已采用</span>
          ) : (
            <button className={styles.primaryButton} type="button" onClick={() => onReview(version, "adopted")}>采用</button>
          )}
          <button className={styles.quietButton} type="button" onClick={() => setFeedbackOpen((open) => !open)}>待修改</button>
          <button className={styles.quietButton} type="button" onClick={() => onReview(version, "deprecated")}>弃用</button>
          <button className={styles.quietButton} type="button" onClick={() => onReview(version, "archived")}>归档</button>
          <button className={styles.deleteAction} type="button" onClick={() => onDelete(version, series.asset_name)}>删除</button>
        </div>
      </div>
    </article>
  );
}

function CompareDialog({
  versions,
  onClose,
  onCopyPrompt,
}: {
  versions: Array<{version: ArtAssetVersion; assetName: string}>;
  onClose: () => void;
  onCopyPrompt: (prompt: string) => void;
}) {
  if (versions.length !== 2) return null;
  return (
    <AssetDialog labelledBy="compare-title" onClose={onClose}>
      <section className={styles.compareDialog}>
        <div className={styles.dialogHeading}>
          <div><p className={styles.eyebrow}>版本比较</p><h2 id="compare-title">并排查看两张设计图</h2></div>
          <button className={styles.iconButton} type="button" onClick={onClose} aria-label="关闭版本对比">×</button>
        </div>
        <div className={styles.compareGrid}>
          {versions.map(({version, assetName}) => (
            <article key={version.version_id} className={styles.compareItem}>
              <div className={styles.compareImage}><Image src={version.image_url} alt={`${assetName} V${version.version_number}`} fill sizes="(max-width: 660px) 90vw, 50vw" unoptimized style={{objectFit: "contain"}} /></div>
              <h3>{assetName} · V{version.version_number}</h3>
              <p>{version.width} × {version.height} · {statusLabel(version.status)}</p>
              {version.design_notes && <p className={styles.noteText}>{version.design_notes}</p>}
              {version.prompt && <button className={styles.textAction} type="button" onClick={() => onCopyPrompt(version.prompt ?? "")}>复制这版提示词</button>}
            </article>
          ))}
        </div>
      </section>
    </AssetDialog>
  );
}

export function ArtAssetsWorkspace() {
  const [characters, setCharacters] = useState<ArtAssetCharacter[]>([]);
  const [types, setTypes] = useState<ArtAssetType[]>([]);
  const [selectedRoleKey, setSelectedRoleKey] = useState("");
  const [assets, setAssets] = useState<ArtAssetSeries[]>([]);
  const [query, setQuery] = useState("");
  const [kindFilter, setKindFilter] = useState<"all" | ArtAssetCharacterKind>("all");
  const [typeFilter, setTypeFilter] = useState("all");
  const [loadingRoles, setLoadingRoles] = useState(true);
  const [loadingAssets, setLoadingAssets] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [uploadSeries, setUploadSeries] = useState<ArtAssetSeries | null | undefined>(undefined);
  const [viewer, setViewer] = useState<{version: ArtAssetVersion; assetName: string} | null>(null);
  const [notesEditor, setNotesEditor] = useState<{version: ArtAssetVersion; assetName: string} | null>(null);
  const [compareIds, setCompareIds] = useState<string[]>([]);
  const [compareOpen, setCompareOpen] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const assetRequestRef = useRef(0);

  const selectedCharacter = characters.find((item) => roleKey(item) === selectedRoleKey) ?? null;
  const loadRoles = useCallback(async () => {
    try {
      const response = await getArtAssetCharacters();
      setCharacters(response.characters);
      setTypes(response.asset_types);
      setError(null);
      let requestedRoleKey: string | null = null;
      let requestedUploadRoleKey: string | null = null;
      if (typeof window !== "undefined") {
        const url = new URL(window.location.href);
        const requestedId = url.searchParams.get("character_id");
        const requestedKind = url.searchParams.get("character_kind") as ArtAssetCharacterKind | null;
        const requestedCharacter = response.characters.find(
          (item) => item.character_id === requestedId && item.character_kind === requestedKind,
        );
        if (requestedCharacter) requestedRoleKey = roleKey(requestedCharacter);
        if (requestedCharacter && url.searchParams.get("action") === "upload") {
          requestedUploadRoleKey = roleKey(requestedCharacter);
          url.searchParams.delete("action");
          window.history.replaceState({}, "", `${url.pathname}${url.search}${url.hash}`);
        }
      }
      if (requestedUploadRoleKey) {
        setSelectedRoleKey(requestedUploadRoleKey);
        setUploadSeries(null);
      } else {
        setSelectedRoleKey((current) => {
          if (current && response.characters.some((item) => roleKey(item) === current)) return current;
          if (requestedRoleKey) return requestedRoleKey;
          return response.characters.length ? roleKey(response.characters[0]) : "";
        });
      }
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "角色列表暂时无法读取。");
    } finally {
      setLoadingRoles(false);
    }
  }, []);

  const loadAssets = useCallback(async (character: ArtAssetCharacter) => {
    const requestId = assetRequestRef.current + 1;
    assetRequestRef.current = requestId;
    setLoadingAssets(true);
    setError(null);
    try {
      const response = await getArtAssets(character);
      if (requestId !== assetRequestRef.current) return;
      setAssets(response.assets);
    } catch (caught) {
      if (requestId !== assetRequestRef.current) return;
      setError(caught instanceof Error ? caught.message : "美术资产暂时无法读取。");
      setAssets([]);
    } finally {
      if (requestId === assetRequestRef.current) setLoadingAssets(false);
    }
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => { void loadRoles(); }, 0);
    return () => window.clearTimeout(timer);
  }, [loadRoles]);
  useEffect(() => {
    const timer = window.setTimeout(() => {
      if (selectedCharacter) void loadAssets(selectedCharacter);
      else setAssets([]);
    }, 0);
    return () => window.clearTimeout(timer);
  }, [loadAssets, selectedCharacter]);

  const visibleCharacters = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase();
    return characters.filter((character) => {
      if (kindFilter !== "all" && character.character_kind !== kindFilter) return false;
      if (!needle) return true;
      return `${character.display_name} ${character.summary}`.toLocaleLowerCase().includes(needle);
    });
  }, [characters, kindFilter, query]);

  const currentPortrait = useMemo(
    () => assets.flatMap((asset) => asset.versions.map((version) => ({asset, version}))).find(({version}) => version.is_current_portrait) ?? null,
    [assets],
  );
  const filteredAssets = useMemo(
    () => typeFilter === "all" ? assets : assets.filter((asset) => asset.asset_type === typeFilter),
    [assets, typeFilter],
  );
  const allVersions = useMemo(
    () => assets.flatMap((asset) => asset.versions.map((version) => ({version, assetName: asset.asset_name}))),
    [assets],
  );
  const comparedVersions = compareIds
    .map((id) => allVersions.find((item) => item.version.version_id === id))
    .filter((item): item is {version: ArtAssetVersion; assetName: string} => Boolean(item));

  const updateFromResponse = async (response: ArtAssetListResponse) => {
    const role = characters.find((item) => item.character_id === response.character_id && item.character_kind === response.character_kind);
    if (role) setSelectedRoleKey(roleKey(role));
    setAssets(response.assets);
    setCompareIds([]);
    await loadRoles();
  };

  const handleReview = async (
    version: ArtAssetVersion,
    status: ArtAssetStatus,
    setAsMain = false,
    reviewNotes?: string,
  ) => {
    try {
      const response = await reviewArtAssetVersion(version.version_id, {
        status,
        set_as_main: setAsMain,
        ...(reviewNotes === undefined ? {} : {review_notes: reviewNotes}),
      });
      setAssets(response.assets);
      setToast(setAsMain ? "已切换当前正式立绘。" : `已更新为「${statusLabel(status)}」。`);
      await loadRoles();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "审核操作失败。");
    }
  };

  const handleDelete = async (version: ArtAssetVersion, assetName: string) => {
    const confirmed = window.confirm(`确定删除「${assetName}」V${version.version_number}？图片和该版本备注会一并删除。`);
    if (!confirmed) return;
    try {
      await deleteArtAssetVersion(version.version_id);
      if (selectedCharacter) await loadAssets(selectedCharacter);
      await loadRoles();
      setCompareIds((current) => current.filter((id) => id !== version.version_id));
      setToast("该版本及其图片已删除。若它是当前正式立绘，档案已解除关联。");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "删除美术资产失败。");
    }
  };

  const handleCopyPrompt = async (prompt: string) => {
    try {
      await navigator.clipboard.writeText(prompt);
      setToast("绘图提示词已复制。");
    } catch {
      setError("浏览器没有授予剪贴板写入权限。");
    }
  };

  const toggleCompare = (versionId: string, checked: boolean) => {
    if (checked && !compareIds.includes(versionId) && compareIds.length >= 2) {
      setError("一次只能选择两个版本进行对比。");
      return;
    }
    setCompareIds((current) => {
      if (!checked) return current.filter((id) => id !== versionId);
      if (current.includes(versionId)) return current;
      return [...current, versionId];
    });
  };

  const assetTypeName = (assetType: string) => types.find((item) => item.id === assetType)?.label ?? "其他";
  const pendingCount = characters.reduce((sum, item) => sum + item.pending_count, 0);

  return (
    <main className={styles.page}>
      <header className={styles.pageHeader}>
        <div>
          <p className={styles.eyebrow}>角色设计资料 · ART ASSETS</p>
          <h1>美术资产</h1>
          <p>按角色整理立绘、设定草图与设计版本。图片保留原始比例和画质；采用视觉设计不会自动写入角色 Canon。</p>
        </div>
        <div className={styles.headerActions}>
          <div className={styles.pendingCounter}><span>待审核</span><strong>{pendingCount}</strong><small>个版本</small></div>
          <button className={styles.primaryButton} type="button" disabled={!selectedCharacter} onClick={() => setUploadSeries(null)}>＋ 提交新资产</button>
        </div>
      </header>

      <div className={styles.workspace}>
        <aside className={styles.rolePanel} aria-label="角色列表">
          <div className={styles.rolePanelHeading}><div><span>角色档案</span><strong>{characters.length}</strong></div><span className={styles.rolePanelHint}>按稳定角色 ID 关联</span></div>
          <label className={styles.searchField}>
            <span className={styles.srOnly}>搜索角色</span>
            <input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索角色名称" aria-label="搜索角色" />
          </label>
          <div className={styles.roleFilters} aria-label="角色类型筛选">
            <button type="button" aria-pressed={kindFilter === "all"} onClick={() => setKindFilter("all")}>全部</button>
            <button type="button" aria-pressed={kindFilter === "canon"} onClick={() => setKindFilter("canon")}>正式角色</button>
            <button type="button" aria-pressed={kindFilter === "draft"} onClick={() => setKindFilter("draft")}>草稿</button>
          </div>
          {loadingRoles ? <p className={styles.sideState}>正在读取角色档案…</p> : visibleCharacters.length ? (
            <div className={styles.roleList}>
              {visibleCharacters.map((character) => (
                <button
                  key={roleKey(character)}
                  type="button"
                  className={styles.roleItem}
                  data-selected={roleKey(character) === selectedRoleKey}
                  onClick={() => {setSelectedRoleKey(roleKey(character)); setTypeFilter("all"); setCompareIds([]);}}
                >
                  <span className={styles.roleThumb}>
                    {character.current_portrait_image_url
                      ? <Image src={character.current_portrait_image_url} alt="" fill sizes="48px" unoptimized style={{objectFit: "contain"}} />
                      : <span aria-hidden="true">{character.display_name.slice(0, 1)}</span>}
                  </span>
                  <span className={styles.roleText}>
                    <strong>{character.display_name}</strong>
                    <small>{characterKindLabel(character.character_kind)} · {character.current_portrait_version_id ? "已有正式立绘" : "立绘待补"}</small>
                  </span>
                  {character.pending_count > 0 && <span className={styles.pendingDot} aria-label={`${character.pending_count} 个待审核版本`}>{character.pending_count}</span>}
                </button>
              ))}
            </div>
          ) : <p className={styles.sideState}>{characters.length ? "没有匹配的角色。" : "暂无可关联角色。"}</p>}
          <p className={styles.rolePanelFootnote}>角色资料直接读取现有档案；美术资产不会改变草稿或正式状态。</p>
        </aside>

        <section className={styles.assetPanel} aria-label="美术资产工作区">
          {error && !selectedCharacter && <div className={styles.errorBanner} role="alert"><span>{error}</span><button type="button" onClick={() => setError(null)} aria-label="关闭错误提示">×</button></div>}
          {selectedCharacter ? (
            <>
              <header className={styles.characterHeading}>
                <div>
                  <p className={styles.eyebrow}>{characterKindLabel(selectedCharacter.character_kind)} · ART WORKSPACE</p>
                  <h2>{selectedCharacter.display_name}</h2>
                  <p>{selectedCharacter.summary || "角色美术设计与版本管理"}</p>
                </div>
                <div className={styles.characterActions}>
                  <Link
                    className={styles.quietButton}
                    href={selectedCharacter.character_kind === "canon"
                      ? `/archive/${encodeURIComponent(selectedCharacter.character_id)}`
                      : `/studio?character=${encodeURIComponent(selectedCharacter.character_id)}`}
                  >打开角色档案</Link>
                  <button className={styles.primaryButton} type="button" onClick={() => setUploadSeries(null)}>＋ 提交新资产</button>
                </div>
              </header>

              <section className={styles.heroPortrait} aria-label="当前正式立绘">
                <div className={styles.heroImage}>
                  {currentPortrait
                    ? <ArtImage src={currentPortrait.version.image_url} alt={`${currentPortrait.asset.asset_name} V${currentPortrait.version.version_number}`} onClick={() => setViewer({version: currentPortrait.version, assetName: currentPortrait.asset.asset_name})} />
                    : <ImagePlaceholder name={selectedCharacter.display_name} />}
                </div>
                <div className={styles.heroPortraitInfo}>
                  <p className={styles.eyebrow}>CURRENT PORTRAIT</p>
                  <h3>{currentPortrait ? currentPortrait.asset.asset_name : "当前没有正式立绘"}</h3>
                  <p>{currentPortrait
                    ? `V${currentPortrait.version.version_number} · ${currentPortrait.version.width} × ${currentPortrait.version.height} · ${formatDate(currentPortrait.version.updated_at)}`
                    : "提交一张立绘并采用后，这里会展示角色当前正式形象。"}</p>
                  <div className={styles.heroActions}>
                    {currentPortrait && <a className={styles.quietButton} href={artAssetImageUrl(currentPortrait.version.version_id)} target="_blank" rel="noreferrer">查看原图</a>}
                    <button className={styles.primaryButton} type="button" onClick={() => setUploadSeries(null)}>提交立绘</button>
                  </div>
                </div>
                <span className={styles.heroStatus}>{currentPortrait ? "正式立绘" : "尚未提交"}</span>
              </section>

              <div className={styles.assetToolbar}>
                <div><h3>资产与版本</h3><span>{assets.length} 条独立资产 · {assets.reduce((sum, item) => sum + item.versions.length, 0)} 个版本</span></div>
                <div className={styles.toolbarControls}>
                  {compareIds.length === 2 && <button className={styles.secondaryButton} type="button" onClick={() => setCompareOpen(true)}>并排比较（2）</button>}
                  <label className={styles.typeFilter}>
                    <span>类型</span>
                    <select value={typeFilter} onChange={(event) => setTypeFilter(event.target.value)}>
                      <option value="all">全部类型</option>
                      {types.map((type) => <option key={type.id} value={type.id}>{type.label}</option>)}
                    </select>
                  </label>
                </div>
              </div>

              {error && <div className={styles.errorBanner} role="alert"><span>{error}</span><button type="button" onClick={() => setError(null)} aria-label="关闭错误提示">×</button></div>}
              {toast && <div className={styles.successBanner} role="status"><span>{toast}</span><button type="button" onClick={() => setToast(null)} aria-label="关闭提示">×</button></div>}

              {loadingAssets ? <div className={styles.panelState} role="status">正在读取美术资产…</div> : filteredAssets.length ? (
                <div className={styles.assetGrid}>
                  {filteredAssets.map((asset) => (
                    <section className={styles.assetSeries} key={asset.asset_id}>
                      <div className={styles.seriesHeading}>
                        <div><span>{assetTypeName(asset.asset_type)}</span><h3>{asset.asset_name}</h3></div>
                        <button className={styles.quietButton} type="button" onClick={() => setUploadSeries(asset)}>＋ 新版本</button>
                      </div>
                      <div className={styles.versionGrid}>
                        {asset.versions.map((version) => (
                          <VersionCard
                            key={version.version_id}
                            series={asset}
                            version={version}
                            typeLabel={assetTypeName(asset.asset_type)}
                            selectedForCompare={compareIds.includes(version.version_id)}
                            onCompareChange={toggleCompare}
                            onOpenImage={(selectedVersion, assetName) => setViewer({version: selectedVersion, assetName})}
                            onReview={(selectedVersion, status, setAsMain, notes) => void handleReview(selectedVersion, status, setAsMain, notes)}
                            onEditNotes={(selectedVersion, assetName) => setNotesEditor({version: selectedVersion, assetName})}
                            onDelete={(selectedVersion, assetName) => void handleDelete(selectedVersion, assetName)}
                            onCopyPrompt={(value) => void handleCopyPrompt(value)}
                          />
                        ))}
                      </div>
                    </section>
                  ))}
                </div>
              ) : (
                <div className={styles.emptyAssets}>
                  <div className={styles.emptyMark} aria-hidden="true">◇</div>
                  <h3>{assets.length ? "这个类型下还没有资产" : "从第一张角色设计图开始"}</h3>
                  <p>{assets.length ? "可以更改类型筛选，或提交一个新的独立资产。" : "可以先提交立绘、头像或设计草稿；提示词和作者信息都可以留空。"}</p>
                  <button className={styles.primaryButton} type="button" onClick={() => setUploadSeries(null)}>＋ 提交第一张图片</button>
                </div>
              )}
            </>
          ) : (
            <div className={styles.panelState} role="status">{loadingRoles ? "正在读取角色档案…" : "选择一个角色，开始管理美术资产。"}</div>
          )}
        </section>
      </div>

      {uploadSeries !== undefined && selectedCharacter && (
        <UploadDialog
          characters={characters}
          initialCharacter={selectedCharacter}
          series={uploadSeries}
          types={types}
          onClose={() => setUploadSeries(undefined)}
          onUploaded={(response) => {
            void updateFromResponse(response);
            setUploadSeries(undefined);
            setToast("图片已保存，进入待审核状态。");
          }}
        />
      )}
      {viewer && (
        <AssetDialog label={`${viewer.assetName} V${viewer.version.version_number} 原图预览`} onClose={() => setViewer(null)}>
          <section className={styles.viewerDialog}>
            <button className={styles.viewerClose} type="button" onClick={() => setViewer(null)} aria-label="关闭原图预览">×</button>
            <Image
              src={viewer.version.image_url}
              alt={`${viewer.assetName} V${viewer.version.version_number}`}
              width={viewer.version.width}
              height={viewer.version.height}
              unoptimized
              style={{width: "auto", height: "auto", maxWidth: "100%", maxHeight: "calc(100% - 33px)"}}
            />
            <div className={styles.viewerCaption}>{viewer.assetName} · V{viewer.version.version_number} · {viewer.version.width} × {viewer.version.height}</div>
          </section>
        </AssetDialog>
      )}
      {notesEditor && (
        <NotesDialog
          value={notesEditor.version}
          title={`${notesEditor.assetName} · V${notesEditor.version.version_number}`}
          onClose={() => setNotesEditor(null)}
          onSave={async (designNotes, reviewNotes) => {
            const response = await updateArtAssetNotes(notesEditor.version.version_id, {design_notes: designNotes, review_notes: reviewNotes});
            setAssets(response.assets);
            setNotesEditor(null);
            setToast("版本备注已保存。");
          }}
        />
      )}
      {compareOpen && <CompareDialog versions={comparedVersions} onClose={() => setCompareOpen(false)} onCopyPrompt={(value) => void handleCopyPrompt(value)} />}
    </main>
  );
}

function NotesDialog({
  value,
  title,
  onClose,
  onSave,
}: {
  value: ArtAssetVersion;
  title: string;
  onClose: () => void;
  onSave: (designNotes: string, reviewNotes: string) => Promise<void>;
}) {
  const [designNotes, setDesignNotes] = useState(value.design_notes);
  const [reviewNotes, setReviewNotes] = useState(value.review_notes);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const requestClose = () => {
    if (busy) return;
    const dirty = designNotes !== value.design_notes || reviewNotes !== value.review_notes;
    if (!dirty || window.confirm("放弃尚未保存的备注和审核意见？")) onClose();
  };
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      await onSave(designNotes, reviewNotes);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "备注保存失败，请重试。");
    } finally {
      setBusy(false);
    }
  };
  return (
    <AssetDialog labelledBy="notes-title" onClose={requestClose}>
      <section className={styles.notesDialog}>
        <div className={styles.dialogHeading}><div><p className={styles.eyebrow}>版本备注</p><h2 id="notes-title">{title}</h2></div><button className={styles.iconButton} type="button" disabled={busy} onClick={requestClose} aria-label="关闭备注编辑">×</button></div>
        <label className={styles.field}><span>设计备注</span><textarea rows={5} maxLength={4000} disabled={busy} value={designNotes} onChange={(event) => setDesignNotes(event.target.value)} /></label>
        <label className={styles.field}><span>审核意见</span><textarea rows={4} maxLength={2000} disabled={busy} value={reviewNotes} onChange={(event) => setReviewNotes(event.target.value)} /></label>
        {error && <p className={styles.errorMessage} role="alert">{error}</p>}
        <div className={styles.dialogActions}>
          <button className={styles.quietButton} type="button" disabled={busy} onClick={requestClose}>取消</button>
          <button className={styles.primaryButton} type="button" disabled={busy} onClick={() => void save()}>{busy ? "正在保存…" : "保存备注"}</button>
        </div>
      </section>
    </AssetDialog>
  );
}

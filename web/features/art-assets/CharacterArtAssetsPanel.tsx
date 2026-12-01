"use client";

import Link from "next/link";
import Image from "next/image";
import {useEffect, useState} from "react";

import {artAssetImageUrl, getArtAssets, type ArtAssetCharacterKind, type ArtAssetListResponse} from "./api";
import styles from "./CharacterArtAssetsPanel.module.css";

export function CharacterArtAssetsPanel({
  characterId,
  characterKind,
  displayName = "角色",
}: {
  characterId: string;
  characterKind: ArtAssetCharacterKind;
  displayName?: string;
}) {
  const identity = `${characterKind}:${characterId}`;
  const [loadState, setLoadState] = useState<{
    identity: string;
    result: ArtAssetListResponse | null;
    error: string | null;
  }>(() => ({identity: "", result: null, error: null}));

  useEffect(() => {
    let active = true;
    void getArtAssets({character_id: characterId, character_kind: characterKind})
      .then((response) => { if (active) setLoadState({identity, result: response, error: null}); })
      .catch((caught: unknown) => {
        if (active) setLoadState({
          identity,
          result: null,
          error: caught instanceof Error ? caught.message : "美术资产暂时无法读取。",
        });
      });
    return () => { active = false; };
  }, [characterId, characterKind, identity]);

  const isCurrentResult = loadState.identity === identity;
  const result = isCurrentResult ? loadState.result : null;
  const error = isCurrentResult ? loadState.error : null;
  const loading = !isCurrentResult;
  const assets = result?.assets ?? [];
  const versions = assets.flatMap((asset) => asset.versions.map((version) => ({asset, version})));
  const portrait = versions.find(({version}) => version.is_current_portrait) ?? null;
  const adoptedAssets = versions.filter(({asset, version}) => asset.asset_type !== "formal_illustration" && version.status === "adopted");
  const target = `/art-assets?character_id=${encodeURIComponent(characterId)}&character_kind=${characterKind}`;
  const uploadTarget = `${target}&action=upload`;

  return (
    <section className={styles.panel} aria-label={`${displayName}美术资产`}>
      <div className={styles.heading}>
        <div>
          <p>角色设计资料 · ART ASSETS</p>
          <h2>美术资产</h2>
        </div>
        <div className={styles.actions}>
          <Link className={styles.secondaryLink} href={target}>管理版本</Link>
          <Link className={styles.primaryLink} href={uploadTarget}>＋ 提交新立绘</Link>
        </div>
      </div>

      {loading ? <p className={styles.state} role="status">正在读取美术资产…</p> : error ? (
        <div className={styles.error} role="alert">{error}</div>
      ) : (
        <div className={styles.content}>
          <div className={styles.portrait}>
            {portrait ? (
              <a href={artAssetImageUrl(portrait.version.version_id)} target="_blank" rel="noreferrer" aria-label="在新窗口查看当前正式立绘原图">
                <Image
                  src={portrait.version.image_url}
                  alt={`${displayName}当前正式立绘`}
                  width={portrait.version.width}
                  height={portrait.version.height}
                  unoptimized
                  style={{width: "auto", height: "auto", maxWidth: "100%", maxHeight: "260px"}}
                />
              </a>
            ) : (
              <div className={styles.placeholder}>
                <span>{displayName.slice(0, 1) || "?"}</span>
                <strong>立绘待补</strong>
              </div>
            )}
          </div>
          <div className={styles.assetSummary}>
            <div className={styles.summaryHeading}>
              <div><span>当前正式立绘</span><strong>{portrait ? portrait.asset.asset_name : "尚未采用"}</strong></div>
              {portrait && <small>V{portrait.version.version_number}</small>}
            </div>
            <p>{portrait
              ? `${portrait.version.width} × ${portrait.version.height} · ${portrait.version.design_notes || "保留原图比例与透明背景"}`
              : "提交一张立绘并采用后，会在这里显示当前正式形象。"}</p>
            {adoptedAssets.length > 0 && (
              <div className={styles.adoptedStrip} aria-label="其他已采用美术资产">
                {adoptedAssets.slice(0, 5).map(({asset, version}) => (
                  <a key={version.version_id} href={artAssetImageUrl(version.version_id)} target="_blank" rel="noreferrer" title={`${asset.asset_name} V${version.version_number}`}>
                    <Image src={version.image_url} alt={asset.asset_name} fill sizes="48px" unoptimized style={{objectFit: "contain"}} />
                  </a>
                ))}
              </div>
            )}
            <Link className={styles.moreLink} href={target}>查看角色头像与其他已采用资产 →</Link>
          </div>
        </div>
      )}
    </section>
  );
}

import type {ReactNode} from "react";

import {CharacterArtAssetsPanel} from "../../../features/art-assets/CharacterArtAssetsPanel";
import styles from "./layout.module.css";

export default async function CharacterArchiveDetailLayout({
  children,
  params,
}: {
  children: ReactNode;
  params: Promise<{characterId: string}>;
}) {
  const {characterId} = await params;
  return (
    <>
      {children}
      <div className={styles.artAssetsFrame}>
        <CharacterArtAssetsPanel characterId={characterId} characterKind="canon" />
      </div>
    </>
  );
}

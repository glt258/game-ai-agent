import {Suspense} from "react";
import {ReferenceCharactersBrowser} from "../../features/reference-characters/ReferenceCharactersBrowser";

export default function CharactersPage() {
  return <Suspense fallback={<p role="status">正在读取参考角色…</p>}><ReferenceCharactersBrowser /></Suspense>;
}

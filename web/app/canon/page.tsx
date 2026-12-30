import {Suspense} from "react";
import {CanonExplorer} from "../../features/canon/CanonExplorer";

export default function CanonPage() {
  return <Suspense fallback={<p role="status">正在读取世界观资料…</p>}><CanonExplorer /></Suspense>;
}

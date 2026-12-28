import { Download } from "lucide-react";
import { Button } from "./nxPrimitives.jsx";

// Keep the originating PC in the URL. An anchor doesn't use fetch's routing header.
export function SaveHere({ path, sha256 }) {
  const pc = window.__NEYVIA_PHONE_PC__;
  if (!pc || !path || window.top === window) return null;
  const save = event => {
    event.stopPropagation();
    const query = new URLSearchParams({ phonePC: pc, path });
    if (/^[0-9a-f]{64}$/.test(sha256)) query.set("sha256", sha256);
    const link = document.createElement("a");
    link.href = "/api/phone-entry/download?" + query;
    link.target = "_blank";
    link.rel = "noopener";
    link.download = path.split(/[\\/]/).pop();
    document.body.appendChild(link);
    link.click();
    link.remove();
  };
  return <Button size="sm" icon={Download} onClick={save} title="Save on the device using Neyvia">Download</Button>;
}

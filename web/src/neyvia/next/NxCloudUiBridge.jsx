import { useEffect } from "react";
import "./nxCloudUi.css";

// The device controls (C10) mount outside the shell. Carry the resolved palette,
// including custom Look settings, into that portal without creating a second theme.
export function NxCloudUiBridge({ rootRef }) {
  useEffect(() => {
    const root = rootRef.current;
    if (!root) return;
    function sync() {
      const host = document.getElementById("nx-device-accessibility");
      if (!host) return;
      const style = getComputedStyle(root);
      for (const key of style) if (key.startsWith("--nx-")) host.style.setProperty(key, style.getPropertyValue(key));
      host.dataset.nxTheme = root.dataset.nxTheme;
      host.style.colorScheme = style.colorScheme;
      host.style.fontFamily = style.fontFamily;
    }
    sync();
    const observer = new MutationObserver(sync);
    observer.observe(root, { attributes: true, attributeFilter: ["data-nx-theme", "style", "data-nx-text", "data-nx-font"] });
    observer.observe(document.body, { childList: true });
    return () => observer.disconnect();
  }, [rootRef]);
  return null;
}

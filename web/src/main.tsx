import { ensureBasePack } from "./basePackGate.js";
import { installServiceAuth } from "./neyvia/next/nxServiceAuth.js";
import { installConnectionBudget } from "./neyvia/nxConnectionBudget.js";
// @ts-ignore plain JavaScript module
import { installOwnerMemory } from "./neyvia/next/nxOwner.js";
import { captureInstall } from "./phoneInstall.js";
import { installPhoneRouting } from "./phoneRouting.js";
import { installNotificationNavigation } from "./notificationNavigation.js";
import { isUnreachableError, showReconnect } from "./neyvia/neyviaReconnect.js";
// @ts-ignore plain JavaScript module
import { installNestedForms } from "./neyvia/next/nxNestedForms.js";
// @ts-ignore plain JavaScript module
import { installWebLinks } from "./neyvia/next/nxWebLinks.js";

installWebLinks();
installNestedForms();

// Desktop only: service calls carry the session the webview cannot send as a cookie.
installServiceAuth();
// Service calls share six browser connections with the code itself: keep one free so screens open on a busy PC.
installConnectionBudget();
// Another person's account: what the service just refused it is not asked again every few seconds.
installOwnerMemory();
captureInstall(window);
installNotificationNavigation(window);
installPhoneRouting(window);

// Importing the workspace starts backend reads. Bootstrap must finish first. If its code can't be fetched (the
// PC service is restarting), say so and reconnect rather than leave the window empty.
if (window.location.pathname === '/phone') {
  void import('./neyvia/next/NxPhoneEntry.jsx');
} else void ensureBasePack()
  .then(() => {
    // Download/parse the chat shell beside auth/storage boot, not afterwards.
    void import("./neyvia/next/NxShell.jsx").catch(() => {});
    // Desktop: a native page left drawn by the window before this reload would cover the new interface.
    if ((window as any).__TAURI_INTERNALS__) void import("./neyvia/next/nxBrowserApi.js").then(m => m.hideNativeAfterReload()).catch(() => {});
    return import("./workspace");
  })
  .catch(error => {
    if (isUnreachableError(error)) showReconnect(error);
    else throw error;
  });

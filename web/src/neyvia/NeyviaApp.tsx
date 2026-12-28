import { RecoveryScreen } from "./NeyviaRootBoundary.jsx";
import React from "react";

import { NeyviaSignIn } from "./NeyviaSignIn.jsx";
import { NeyviaWelcome } from "./NeyviaWelcome.jsx";
import { neyviaBootMounted, neyviaBootReady } from "./neyviaBoot.js";
import { isUnreachableError, showBootWait, showReconnect } from "./neyviaReconnect.js";
import { ownsThisPc, rememberBrowserSession, takeForGuest } from "./next/nxOwner.js";
import { acceptServiceSession, serviceOrigin, serviceRefusal, watchServiceRefusal } from "./next/nxServiceAuth.js";
import "./neyviaRecovery.css";

// The workspace shell is the only thing a console or desktop visit shows, so
// its download starts with this module instead of after the session check.
// One shell for every console and desktop visit, including old saved URLs.
// The chunk comes from the PC service. When the service goes away mid-download (a release switch), keep a
// screen up and reconnect; the reload that follows starts with a clean module cache.
const NeyviaNextShell = React.lazy(() =>
  import("./next/NxShell.jsx").then(module => ({ default: module.NxShell })).catch(error => {
    if (!isUnreachableError(error)) throw error;
    showReconnect(error);
    return new Promise<never>(() => {});
  }),
);

/** Something visible while code or the session is on its way: the splash leaves after 6 s regardless. */
function NeyviaBootWait() {
  React.useEffect(() => showBootWait(), []);
  return null;
}

/** Screens with no conversation list to wait for reveal themselves at once. */
function BootReady({ children }: { children: React.ReactNode }) {
  React.useEffect(() => neyviaBootReady(), []);
  return <>{children}</>;
}

/** The workspace shows itself at once, except on a first start: there setup shows it (NxOnboarding), 3 s later at most. */
function ShellReady({ children }: { children: React.ReactNode }) {
  React.useEffect(() => {
    let gone = false;
    let later = 0;
    void import("./next/nxFirstRun.js").then(module => module.setupComesFirst()).catch(() => false).then(first => {
      if (gone) return;
      if (first) later = window.setTimeout(neyviaBootReady, 3000);
      else neyviaBootReady();
    });
    return () => { gone = true; window.clearTimeout(later); };
  }, []);
  return <>{children}</>;
}

const PRODUCT_NAME = "Neyvia";
function hasTauriBackend() {
  return Boolean((globalThis as any).window?.__TAURI__ || (globalThis as any).window?.__TAURI_INTERNALS__);
}

function webBackendBaseUrl(): string {
  const configured =
    (import.meta as any).env?.VITE_FLUXIO_BACKEND_URL ||
    (globalThis as any).window?.__FLUXIO_BACKEND_URL__ ||
    "";
  return String(configured || "").trim().replace(/\/$/, "");
}

function isLocalBrowserOrigin(): boolean {
  if (typeof window === "undefined") {
    return false;
  }
  const hostname = String(window.location.hostname || "").trim().toLowerCase();
  return hostname === "127.0.0.1" || hostname === "localhost" || hostname === "::1" || hostname === "[::1]";
}

function isConsolePath(): boolean {
  if (typeof window === "undefined") {
    return false;
  }
  return window.location.pathname.startsWith("/control") || window.location.pathname.startsWith("/console") || /^\/api\/neyvia-update\/preview\/\d{8}-\d{6}\/control$/.test(window.location.pathname);
}

function isDevControlPreview(): boolean {
  if (typeof window === "undefined") {
    return false;
  }
  return Boolean(
    (import.meta as any).env?.DEV &&
      isConsolePath() &&
      new URLSearchParams(window.location.search).get("preview-control") === "1",
  );
}

// A phone reaching the PC through a relayed tailnet path needs several round
// trips before the first byte; 1.8 s reported a running backend as offline.
async function fetchWithTimeout(url: string, init: RequestInit = {}, timeoutMs = 8000) {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, { ...init, signal: controller.signal });
  } finally {
    window.clearTimeout(timer);
  }
}

type AuthAnswer = { ok: boolean; status: number; payload: any };

/** Who does the PC say this is? The opening screen of another device has already asked (index.html): that answer is used once. */
async function askAuthStatus(timeoutMs: number): Promise<AuthAnswer> {
  const w = window as any;
  const early: Promise<AuthAnswer> | null = webBackendBaseUrl() ? null : w.__neyviaAuthStatus || null;
  w.__neyviaAuthStatus = null;
  if (early) {
    return Promise.race([early, new Promise<never>((_, reject) => window.setTimeout(() => reject(new Error("No answer yet")), timeoutMs))]);
  }
  const response = await fetchWithTimeout(`${webBackendBaseUrl()}/api/auth/status`, { credentials: "include" }, timeoutMs);
  return { ok: response.ok, status: response.status, payload: await response.json().catch(() => ({})) };
}

function SidebarProvider({ children }: { children: React.ReactNode }) {
  return <>{children}</>;
}

type BoundaryProps = {
  children: React.ReactNode;
  getLastAction: () => string;
  getBootDiagnostics: () => string[];
  onRecover: () => void;
};

type BoundaryState = {
  error: Error | null;
  capturedAt: string;
};

function hardReloadControl(reason: string) {
  try {
    const url = new URL(window.location.href);
    url.searchParams.set("_neyvia_reload", `${Date.now()}`);
    url.searchParams.set("_neyvia_reason", reason);
    window.location.replace(url.toString());
  } catch {
    window.location.reload();
  }
}

class NeyviaErrorBoundary extends React.Component<BoundaryProps, BoundaryState> {
  state: BoundaryState = {
    error: null,
    capturedAt: "",
  };

  static getDerivedStateFromError(error: Error): BoundaryState {
    return {
      error,
      capturedAt: new Date().toISOString(),
    };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo) {
    if (isUnreachableError(error)) showReconnect(error); // a chunk the service could not send, not a UI bug
    console.error(`${PRODUCT_NAME} UI crashed`, {
      error,
      info,
      lastAction: this.props.getLastAction(),
      capturedAt: new Date().toISOString(),
    });
  }

  handleRecover = () => {
    hardReloadControl("recover");
  };

  render() {
    if (!this.state.error) {
      return this.props.children;
    }
    if (isUnreachableError(this.state.error)) {
      return null; // "Reconnecting to your PC…" covers the window (componentDidCatch)
    }

    return <RecoveryScreen error={this.state.error} at={this.state.capturedAt} onRetry={this.handleRecover}
      lastAction={this.props.getLastAction()} boot={this.props.getBootDiagnostics()} />;
  }
}

function makeBootDiagnostics(): string[] {
  return [
    `Boot timestamp: ${new Date().toISOString()}`,
    `Location: ${window.location.href}`,
    `User agent: ${window.navigator.userAgent}`,
  ];
}

type AuthState = {
  checked: boolean;
  authenticated: boolean;
  backendAvailable: boolean;
  productName: string;
  user: { username?: string; displayName?: string; role?: string } | null;
  accountHints: { username?: string; displayName?: string }[];
  note?: string; // the PC's own words for why it asks for a password here
};

function NeyviaLogin({
  auth,
  onAuthenticated,
  onRetry,
}: {
  auth: AuthState;
  onAuthenticated: (next: AuthState) => void;
  onRetry: () => Promise<void>;
}) {
  const signIn = React.useCallback(async (username: string, password: string) => {
    let response: Response;
    try {
      response = await fetch(`${webBackendBaseUrl() || (hasTauriBackend() ? serviceOrigin() : "")}/api/auth/login`, {
        method: "POST",
        credentials: hasTauriBackend() ? "omit" : "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username, password }),
      });
    } catch {
      throw new Error("Your PC did not answer. Check that it is on and Neyvia is open on it, then sign in again.");
    }
    const payload = await response.json().catch(() => ({}));
    if (response.status === 401) throw new Error("That username and password don't match.");
    if (!response.ok || payload?.ok === false) throw new Error(payload?.error || "Signing in failed. Try again.");
    if (!hasTauriBackend()) {
      // The saved chats of whoever was signed in here before are gone (below), but the workspace code may have read them
      // already, and nothing is saved until the page starts anew.
      window.location.reload();
      return;
    }
    if (!acceptServiceSession(payload?.data?.sessionToken)) {
      throw new Error(`That is right, but this window can't stay signed in yet. Open ${serviceOrigin()} in your browser and sign in there.`);
    }
    const known = await fetchWithTimeout(`${serviceOrigin()}/api/auth/status`, { credentials: "omit" }).then(answer => answer.json()).catch(() => null);
    if (!ownsThisPc(payload?.data?.user, known?.data?.accountHints)) takeForGuest();
    rememberBrowserSession(false);
    onAuthenticated({
      checked: true,
      authenticated: true,
      backendAvailable: true,
      productName: payload?.data?.productName || PRODUCT_NAME,
      user: payload?.data?.user || { username, role: "account" },
      accountHints: auth.accountHints,
    });
  }, [auth.accountHints, onAuthenticated]);
  return (
    <NeyviaSignIn
      accountHints={auth.accountHints}
      away={!auth.backendAvailable}
      note={auth.note}
      onRetry={onRetry}
      onSignIn={signIn}
    />
  );
}

export function NeyviaApp() {
  const devControlPreview = isDevControlPreview();
  const consolePath = isConsolePath();
  const [instanceKey, setInstanceKey] = React.useState(0);
  const [auth, setAuth] = React.useState<AuthState>({
    checked: hasTauriBackend() || devControlPreview || !consolePath,
    authenticated: hasTauriBackend() || devControlPreview,
    backendAvailable: hasTauriBackend() || devControlPreview,
    productName: PRODUCT_NAME,
    user: devControlPreview ? { username: "preview", displayName: "Preview", role: "account" } : null,
    accountHints: devControlPreview ? [{ username: "preview", displayName: "Preview" }] : [],
  });
  const retryRef = React.useRef<() => Promise<void>>(async () => {});
  const lastActionRef = React.useRef("boot:initialize");
  const bootDiagnosticsRef = React.useRef<string[]>(makeBootDiagnostics());


  React.useEffect(() => {
    const handleWindowError = (event: ErrorEvent) => {
      lastActionRef.current = `window:error:${event.message || "unknown"}`;
    };
    const handleUnhandledRejection = (event: PromiseRejectionEvent) => {
      const reason =
        event.reason instanceof Error ? event.reason.message : String(event.reason || "unknown");
      lastActionRef.current = `window:unhandled_rejection:${reason}`;
    };

    window.addEventListener("error", handleWindowError);
    window.addEventListener("unhandledrejection", handleUnhandledRejection);
    return () => {
      window.removeEventListener("error", handleWindowError);
      window.removeEventListener("unhandledrejection", handleUnhandledRejection);
    };
  }, []);

  React.useEffect(() => {
    if (hasTauriBackend() || devControlPreview || !consolePath) {
      return;
    }
    let cancelled = false;
    let timer = 0;
    let tries = 0;
    let flight: Promise<void> | null = null;
    const check = async () => {
      tries += 1;
      try {
        // A busy PC may need longer than the first 8 s, so each further try waits longer for its answer.
        const status = await askAuthStatus(Math.min(8000 * tries, 30000));
        // The shared phone entry has no chats of its own: it asks which PC first.
        if (status.payload?.code === "phone_pc_required") { window.location.replace("/phone"); return; }
        if (status.status >= 500) throw new Error("The PC answered with an error");
        let payload = status.payload;
        let note = "";
        if (
          status.ok &&
          !payload?.data?.authenticated &&
          // This computer, or the owner's own phone/PC on their Tailscale account (the service decides which).
          (isLocalBrowserOrigin() || payload?.data?.ownerSignIn)
        ) {
          const localSessionResponse = await fetchWithTimeout(
            `${webBackendBaseUrl()}/api/auth/local-session`,
            {
              method: "POST",
              credentials: "include",
              headers: { "Content-Type": "application/json" },
              body: "{}",
            },
          );
          if (localSessionResponse.status >= 500) throw new Error("The PC answered with an error");
          const localSessionPayload = await localSessionResponse.json().catch(() => ({}));
          if (localSessionResponse.ok && localSessionPayload?.data?.authenticated) {
            payload = { ...localSessionPayload, data: { ...localSessionPayload.data, accountHints: payload?.data?.accountHints } };
          } else if (/password/i.test(localSessionPayload?.error || "")) note = String(localSessionPayload.error);
        }
        // Signed out, perhaps from another device: what this browser kept of the chats goes before anything is shown.
        // Only on a clear "no", never because the PC was slow or away. Unsent words stay.
        if (status.ok && payload?.data?.authenticated === false && !payload.data.ownerSignIn) {
          await import("./next/nxListCache.js").then(module => module.forgetSavedChats()).catch(() => {});
        }
        if (cancelled) {
          return;
        }
        const accountHints = Array.isArray(payload?.data?.accountHints) ? payload.data.accountHints : [];
        rememberBrowserSession(payload?.data?.automaticHere ?? (payload?.data?.localSession ? isLocalBrowserOrigin() : undefined));
        if (!ownsThisPc(payload?.data?.user, accountHints)) takeForGuest();
        setAuth({
          checked: true,
          authenticated: Boolean(payload?.data?.authenticated),
          backendAvailable: true,
          productName: payload?.data?.productName || PRODUCT_NAME,
          user: payload?.data?.user || null,
          accountHints,
          note,
        });
      } catch {
        if (cancelled) {
          return;
        }
        setAuth({
          checked: true,
          authenticated: false,
          backendAvailable: false,
          productName: PRODUCT_NAME,
          user: null,
          accountHints: [],
        });
        timer = window.setTimeout(() => void checkAuth(), Math.min(2000 * tries, 10000));
      }
    };
    const checkAuth = () => {
      window.clearTimeout(timer);
      flight ||= check().finally(() => { flight = null; });
      return flight;
    };
    retryRef.current = checkAuth;
    void checkAuth();
    // A command was refused for want of a sign-in, or live updates stopped. Only a clear "no" from the PC leaves the page.
    let asking = false;
    const signInNeeded = async () => {
      if (asking || flight) return;
      asking = true;
      try {
        const { ok, payload } = await askAuthStatus(8000);
        if (!cancelled && ok && payload?.data?.authenticated === false) await checkAuth();
      } catch { /* away or slow: the connection notice covers that */ } finally { window.setTimeout(() => { asking = false; }, 3000); }
    };
    window.addEventListener("neyvia:sign-in-needed", signInNeeded);
    return () => {
      window.removeEventListener("neyvia:sign-in-needed", signInNeeded);
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [consolePath, devControlPreview]);

  // The desktop window opens without a password too, unless its service says this is another account's window on a shared
  // computer: then it says so, in the service's own words, and asks for the name and password.
  React.useEffect(() => {
    if (!hasTauriBackend()) return;
    const refused = () => {
      const note = serviceRefusal();
      if (note) setAuth(current => ({ ...current, authenticated: false, backendAvailable: true, note }));
    };
    refused();
    return watchServiceRefusal(refused);
  }, []);

  // Outside /control there is nothing to open but the workspace, so an address that a PC answers leads to it. The page
  // about Neyvia is for the public site, where no PC answers.
  const elsewhere = !consolePath && !hasTauriBackend();
  const [noPc, setNoPc] = React.useState(false);
  React.useEffect(() => {
    if (!elsewhere) return;
    let live = true;
    const go = (path: string) => window.location.replace(`${path}${window.location.search}${window.location.hash}`);
    // On this PC the splash says "Opening your workspace": "/" opens it.
    if (isLocalBrowserOrigin() && window.location.pathname === "/") { go("/control"); return; }
    askAuthStatus(5000).then(({ status, payload }) => {
      if (!live) return;
      if (payload?.code === "phone_pc_required") go("/phone");
      else if (status >= 500 || typeof payload?.data?.authenticated === "boolean") go("/control");
      else setNoPc(true);
    }).catch(error => {
      if (!live) return;
      // Nothing at all answers there: the page came from elsewhere. An answer that is only slow is a PC's.
      if (isUnreachableError(error)) setNoPc(true); else go("/control");
    });
    return () => { live = false; };
  }, [elsewhere]);

  const recoverShell = React.useCallback(() => {
    lastActionRef.current = "recover:manual";
    setInstanceKey(current => current + 1);
  }, []);

  React.useEffect(() => {
    neyviaBootMounted();
  }, []);

  if (elsewhere) {
    return noPc ? <BootReady><NeyviaWelcome /></BootReady> : <NeyviaBootWait />;
  }

  // The splash, then the same "opening" screen, stay up while the session is checked.
  if (!auth.checked) {
    return <NeyviaBootWait />;
  }

  if (!auth.authenticated) {
    return <BootReady><NeyviaLogin auth={auth} onAuthenticated={setAuth} onRetry={() => retryRef.current()} /></BootReady>;
  }

  return (
    <SidebarProvider>
      <NeyviaErrorBoundary
        getBootDiagnostics={() => bootDiagnosticsRef.current}
        getLastAction={() => lastActionRef.current}
        onRecover={recoverShell}
      >
        {/* The splash, then the "opening" screen, cover the shell download (never an empty window). */}
        <React.Suspense fallback={<NeyviaBootWait />}>
          <ShellReady><NeyviaNextShell key={instanceKey} /></ShellReady>
        </React.Suspense>
      </NeyviaErrorBoundary>
    </SidebarProvider>
  );
}

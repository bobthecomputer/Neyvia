import { ErrorNotice } from "./next/NxErrorNotice.jsx";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowRight,
  Check,
  CircleDashed,
  ExternalLink,
  KeyRound,
  Link2,
  ShieldAlert,
  X,
} from "lucide-react";

import { Button } from "./next/nxPrimitives.jsx";

const PROVIDERS = Object.freeze([
  { id: "openai-codex", label: "OpenAI / Codex", checked: true },
  { id: "openrouter", label: "OpenRouter", checked: true },
  { id: "minimax-portal", label: "MiniMax", checked: true },
  { id: "anthropic", label: "Anthropic / Claude", checked: true },
  { id: "hermes-anthropic", label: "Hermes / Claude extra credits", checked: false },
]);

function list(value) {
  return Array.isArray(value) ? value : [];
}

function errorMessage(error) {
  return error instanceof Error ? error.message : String(error || "Unknown connection error");
}

function flowUrl(state) {
  const flow = state?.nextAction?.flow || {};
  return String(flow.authUrl || flow.verificationUrl || "").trim();
}

// Said only while there is something to say: a list nobody started has no state.
const STATUS_WORDS = { running: "Signing in", blocked: "Needs you", completed: "Done", cancelled: "Stopped" };

function stateIcon(state) {
  if (state === "connected") return Check;
  if (state === "skipped" || state === "cancelled") return X;
  return CircleDashed;
}

// ``focus``: a provider id the Connections screen asked for (its card's Sign in): only that one is ticked and the
// queue scrolls into view, so one click on Connect starts that provider's own sign-in.
// ``only``: the provider ids this place offers (Connections: the API providers; the Hermes row: Claude extra credits).
// With one provider there is nothing to choose, so the list is hidden and the button signs in to it.
export function NeyviaProviderAuthQueue({ callBackend, focus = "", only = null, title = "The accounts you use",
  intro = "Neyvia opens one sign-in page at a time and goes on to the next by itself. API keys stay a separate setup path." }) {
  const providers = only ? PROVIDERS.filter(provider => only.includes(provider.id)) : PROVIDERS;
  const single = providers.length === 1;
  const [selected, setSelected] = useState(() =>
    Object.fromEntries(providers.map(provider => [provider.id, single || provider.checked])),
  );
  const sectionRef = useRef(null);
  useEffect(() => {
    if (!focus || !providers.some(provider => provider.id === focus)) return;
    setSelected(Object.fromEntries(providers.map(provider => [provider.id, provider.id === focus])));
    requestAnimationFrame(() => sectionRef.current?.scrollIntoView?.({ block: "center", behavior: "smooth" }));
  }, [focus]);
  const [queue, setQueue] = useState(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const authWindowRef = useRef(null);
  const activeProviderRef = useRef("");

  const routeAuthWindow = useCallback(state => {
    const url = flowUrl(state);
    if (!url) return false;
    try {
      const popup = authWindowRef.current && !authWindowRef.current.closed
        ? authWindowRef.current
        : window.open("about:blank", "neyvia-provider-auth", "popup,width=980,height=760");
      if (!popup) {
        setNotice("Your browser blocked the connection window. Use “Open connection” below.");
        return false;
      }
      authWindowRef.current = popup;
      if (popup.location.href !== url) popup.location.replace(url);
      popup.focus();
      return true;
    } catch {
      setNotice(<ErrorNotice error={"Use “Open connection” below to continue in the provider tab."} />);
      return false;
    }
  }, []);

  const refresh = useCallback(async () => {
    if (typeof callBackend !== "function") return;
    try {
      const state = await callBackend("advance_provider_auth_queue_command", {
        callbackBaseUrl: window.location.origin,
      });
      setQueue(state || null);
      const active = String(state?.activeProviderId || "");
      if (active && active !== activeProviderRef.current) {
        activeProviderRef.current = active;
        routeAuthWindow(state);
      }
      if (!active) activeProviderRef.current = "";
    } catch (error) {
      setNotice(<ErrorNotice error={errorMessage(error)} />);
    }
  }, [callBackend, routeAuthWindow]);

  useEffect(() => {
    if (typeof callBackend !== "function") return undefined;
    void callBackend("get_provider_auth_queue_command", {
      callbackBaseUrl: window.location.origin,
    })
      .then(value => {
        setQueue(value || null);
        activeProviderRef.current = String(value?.activeProviderId || "");
      })
      .catch(() => {});
    return undefined;
  }, [callBackend]);

  useEffect(() => {
    if (queue?.status !== "running") return undefined;
    const timer = window.setInterval(() => void refresh(), 1600);
    return () => window.clearInterval(timer);
  }, [queue?.status, refresh]);

  async function startQueue() {
    const providerIds = providers.filter(provider => selected[provider.id]).map(
      provider => provider.id,
    );
    if (!providerIds.length || busy) return;
    setBusy(true);
    setNotice("");
    try {
      authWindowRef.current = window.open(
        "about:blank",
        "neyvia-provider-auth",
        "popup,width=980,height=760",
      );
      const state = await callBackend("start_provider_auth_queue_command", {
        providerIds,
        callbackBaseUrl: window.location.origin,
      });
      setQueue(state);
      activeProviderRef.current = String(state?.activeProviderId || "");
      if (!routeAuthWindow(state) && authWindowRef.current && !authWindowRef.current.closed) {
        authWindowRef.current.close();
      }
      setNotice(
        state?.status === "completed"
          ? "Those providers were already connected."
          : single ? "Finish on the page that opened. Neyvia notices when you are done." : "Finish on the page that opened. Neyvia notices when you are done and opens the next one.",
      );
    } catch (error) {
      setNotice(<ErrorNotice error={errorMessage(error)} />);
      if (authWindowRef.current && !authWindowRef.current.closed) authWindowRef.current.close();
    } finally {
      setBusy(false);
    }
  }

  async function skipActive() {
    const providerId = String(queue?.activeProviderId || "");
    if (!providerId) return;
    try {
      const state = await callBackend("skip_provider_auth_queue_item_command", {
        providerId,
        callbackBaseUrl: window.location.origin,
      });
      setQueue(state);
      activeProviderRef.current = String(state?.activeProviderId || "");
      routeAuthWindow(state);
    } catch (error) {
      setNotice(<ErrorNotice error={errorMessage(error)} />);
    }
  }

  async function cancelQueue() {
    try {
      const state = await callBackend("cancel_provider_auth_queue_command", {});
      setQueue(state);
      activeProviderRef.current = "";
      if (authWindowRef.current && !authWindowRef.current.closed) authWindowRef.current.close();
    } catch (error) {
      setNotice(<ErrorNotice error={errorMessage(error)} />);
    }
  }

  const activeFlow = queue?.nextAction?.flow || {};

  return (
    <><section ref={sectionRef} className="neyvia-provider-auth" data-provider-auth-queue={queue?.status || "idle"} data-provider-auth-focus={focus || undefined}>
      <header>
        <strong>{title}</strong>
        {STATUS_WORDS[queue?.status] ? <span>{STATUS_WORDS[queue.status]}</span> : null}
      </header>

      {intro ? <p>{intro}</p> : null}

      {single ? null : <div className="neyvia-provider-auth__choices">
        {providers.map(provider => (
          <label key={provider.id}>
            <input
              checked={Boolean(selected[provider.id])}
              disabled={queue?.status === "running"}
              onChange={event =>
                setSelected(current => ({ ...current, [provider.id]: event.target.checked }))
              }
              type="checkbox"
            />
            <span>{provider.label}</span>
          </label>
        ))}
      </div>}

      {selected["hermes-anthropic"] ? <p>Claude through Hermes is paid from extra-usage credits you bought for Claude Max, not from what the plan includes. Claude Pro does not work here. The sign-in opens on the PC Neyvia runs on.</p> : null}

      {list(queue?.items).length ? (
        <ol className="neyvia-provider-auth__steps">
          {list(queue.items).map(item => {
            const Icon = stateIcon(item.state);
            return (
              <li data-state={item.state} key={item.providerId}>
                <Icon size={15} />
                <div>
                  <strong>{item.label}</strong>
                  <small>{item.message}</small>
                  {item.state === "active" && list(item.consumers).length ? (
                    <span>
                      <Link2 size={12} />
                      {list(item.consumers).map(consumer => consumer.id).join(" · ")}
                    </span>
                  ) : null}
                  {item.warning ? (
                    <span className="warning"><ShieldAlert size={12} />{item.warning}</span>
                  ) : null}
                  {item.state === "active" && item.flow?.command ? (
                    <code>{item.flow.command}</code>
                  ) : null}
                </div>
                {item.state === "active" ? <ArrowRight size={15} /> : null}
              </li>
            );
          })}
        </ol>
      ) : null}

      {queue?.activeProviderId ? (
        <div className="neyvia-provider-auth__active">
          <strong>{queue.nextAction?.label}</strong>
          <p>{activeFlow.message || "Complete this provider before Neyvia starts the next one."}</p>
          {activeFlow.userCode ? <code>{activeFlow.userCode}</code> : null}
          <div>
            {flowUrl(queue) ? (
              <Button variant="outline" onClick={() => routeAuthWindow(queue)}>
                <ExternalLink size={14} /> Open connection
              </Button>
            ) : null}
            <Button onClick={() => void skipActive()}>Skip this one</Button>
          </div>
        </div>
      ) : null}

      <div className="neyvia-provider-auth__actions">
        <Button variant="outline" icon={KeyRound} loading={busy} disabled={queue?.status === "running" || !providers.some(provider => selected[provider.id])}
          onClick={() => void startQueue()}>{busy ? "Preparing…" : single ? "Sign in" : "Start signing in"}</Button>
        {queue?.status === "running" ? <Button onClick={() => void cancelQueue()}>Stop</Button> : null}
      </div>
      {notice ? <div role="status">{notice}</div> : null}
    </section></>
  );
}

export default NeyviaProviderAuthQueue;

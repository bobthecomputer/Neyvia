import { Component, createContext, lazy, Suspense, useContext, useEffect, useState } from "react";
import { neyviaBootReady } from "../neyviaBoot.js";
import { isUnreachableError } from "../neyviaReconnect.js";
import { PanelError } from "./NxErrorNotice.jsx";

// Suspense can start a render again before it ever commits. A rejected lazy
// component must stay rejected for that render, but not for a person's retry.
const Attempt = createContext({});

/**
 * A screen whose code is fetched when it is first needed. `Screen.preload()` fetches it early (nxPreloadScreens, once Home
 * is quiet); after that it draws in the same frame as the click, with no loading state. A failed fetch is asked again.
 */
export function lazyScreen(load, name = "default") {
  let ready = null;
  const views = new WeakMap();
  const fetch = () => load().then(module => { ready = module[name]; return { default: ready }; });
  function Screen(props) {
    const attempt = useContext(Attempt);
    const [View] = useState(() => {
      if (ready) return ready;
      if (!views.has(attempt)) views.set(attempt, lazy(fetch));
      return views.get(attempt);
    });
    return <View {...props} />;
  }
  Screen.preload = fetch;
  return Screen;
}

/** One screen that breaks says so in its own place, with Try again; the chats, the sidebar and what you typed stay. */
export class SurfaceBoundary extends Component {
  state = { error: null, at: "", attempt: {} };

  static getDerivedStateFromError(error) { return { error, at: new Date().toISOString() }; }

  componentDidCatch(error, info) {
    // The full-window reconnect screen belongs to initial startup. Other
    // panes and the chat remain usable when just this screen fails to load.
    neyviaBootReady();
    console.error(`${this.props.name || "A screen"} stopped drawing`, { error, info });
  }

  render() {
    const { error, at } = this.state;
    if (!error) return <Attempt.Provider value={this.state.attempt}>{this.props.children}</Attempt.Provider>;
    const { name = "This screen" } = this.props;
    const offline = isUnreachableError(error);
    const message = offline ? "Try again when your PC is reachable. Your chats and what you typed are still here."
      : `${name} ran into a problem. Your chats and what you typed are still here.`;
    return <div className="nx-pane-honest"><PanelError kind="screen" title={offline ? `${name} could not load` : ""}
      onRetry={() => this.setState({ error: null, attempt: {} })}
      error={{ message, problem: String(error), stack: error?.stack, capturedAt: at }} /></div>;
  }
}

/** Parts nobody needs in the first second (tours, setup, voice): drawn once the page has settled, one after another. */
export function AfterPaint({ children }) {
  const [now, setNow] = useState(false);
  useEffect(() => {
    const show = () => setNow(true);
    const id = window.requestIdleCallback ? requestIdleCallback(show, { timeout: 1500 }) : setTimeout(show, 600);
    return () => (window.cancelIdleCallback || clearTimeout)(id);
  }, []);
  return now ? <Suspense fallback={null}>{children}</Suspense> : null;
}

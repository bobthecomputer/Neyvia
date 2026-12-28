import { ArrowUpRight, Eye, FolderOpen, KeyRound, ListChecks, Moon, Split, Terminal } from "lucide-react";

import "./next/nxTokens.css";
import "./next/nxThemes.css";
import "./neyviaWelcome.css";

// The public site's page, for someone who has never seen Neyvia. On a PC that runs it, "/" opens the app instead
// (NeyviaApp.tsx). Same column, rows and type as setup and sign-in, so the first app screen is no surprise.
const REPOSITORY = "https://github.com/bobthecomputer/Neyvia";

const DOES = [
  { Icon: Split, name: "Share one job between agents", line: "Claude Code, Codex and Neyvia's own agent each take a part, on the model you pick for it." },
  { Icon: Eye, name: "Let an agent look at the app it is building", line: "It sees the app's window as it runs, so it fixes what the code alone doesn't show." },
  { Icon: ListChecks, name: "Check each step", line: "A manual is a list of steps Neyvia runs for you. Every step ends in a pass or a fail you can open." },
  { Icon: Moon, name: "Leave it working", line: "Trust your work folder once and set how far agents go. Money, access and matters of taste still wait for you." },
];

const STEPS = [
  { Icon: Terminal, name: "Install and open it", line: "On Windows, run the installer and open Neyvia; it fetches what it needs by itself. From source, type these in the downloaded folder, with Node.js 22.12 or newer and uv.", code: "npm ci\nnpm run neyvia" },
  { Icon: KeyRound, name: "Say which AI you use", line: "Sign in with the Claude or ChatGPT plan you already have, or bring a key. It stays on your PC." },
  { Icon: FolderOpen, name: "Start a chat", line: "Choose a project folder and ask for something small." },
];

function Rows({ items }) {
  return <ul className="ny-we-rows">{items.map(({ Icon, name, line, code }) => (
    <li key={name}><Icon size={18} strokeWidth={1.75} aria-hidden="true" />
      <div><h3>{name}</h3><p>{line}</p>{code ? <pre aria-label="Commands to type"><code>{code}</code></pre> : null}</div></li>
  ))}</ul>;
}

export function NeyviaWelcome() {
  const light = globalThis.matchMedia?.("(prefers-color-scheme: light)").matches;
  return (
    <main className="nx ny-we" data-nx-theme={light ? "light" : "dark"}>
      <div className="ny-we-page">
        <header className="ny-we-top"><img src="/icons/neyvia-mark.svg" alt="" width="20" height="20" />Neyvia</header>
        <section className="ny-we-ask">
          <h1>Claude Code, Codex and your other AI agents, in one window on your PC</h1>
          <p>It uses the sign-ins and plans you already have.</p>
          <div className="ny-we-buttons"><a className="ny-we-primary" href="/control">Open Neyvia</a><a href="#setup">How to install it</a></div>
        </section>
        <section><h2>What it does</h2><Rows items={DOES} /></section>
        <section id="setup"><h2>Install it</h2><Rows items={STEPS} />
          <div className="ny-we-buttons"><a href={`${REPOSITORY}/releases/latest`} target="_blank" rel="noreferrer">Windows installer<ArrowUpRight size={16} aria-hidden="true" /></a><a href={`${REPOSITORY}#readme`} target="_blank" rel="noreferrer">Full guide and source code on GitHub<ArrowUpRight size={16} aria-hidden="true" /></a></div>
        </section>
      </div>
    </main>
  );
}

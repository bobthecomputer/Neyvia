import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useMemo, useState } from "react";
import { Copy, FolderSearch, Package, TriangleAlert } from "lucide-react";

import { callNx } from "./nxApi.js";
import { Button, Icon, IconButton, StatusDot, local } from "./nxPrimitives.jsx";
import { os } from "./nxOsStore.js";
import { GameFolderLine, GamePathField } from "./NxGameFolder.jsx";
import { defaultModExport, formatBytes, friendlyError, modPackProblem, shortPath } from "./nxGameDevModel.js";

// Mod packaging (gamedev.mod_inspect / gamedev.mod_pack): list a project's
// files in the game workspace, pick the ones that make the mod, and write a
// new .zip with a hash manifest. Nothing is installed into a game; the
// originals are never touched and an existing file is never overwritten.

const copy = text => navigator.clipboard?.writeText(text).then(() => os.notify({ level: "info", message: "Copied" }), () => {});
const ENGINE_WORDS = { godot: "Godot project", unity: "Unity project" };

export function ModPackCard() {
  const [project, setProject] = useState(() => local.get("gamedev.mod.project", ""));
  const [game, setGame] = useState(() => local.get("gamedev.mod.game", ""));
  const [path, setPath] = useState("");
  const [inventory, setInventory] = useState(null);
  const [selected, setSelected] = useState(() => new Set());
  const [filter, setFilter] = useState("");
  const [busy, setBusy] = useState("");
  const [problem, setProblem] = useState("");
  const [packed, setPacked] = useState(null);

  const shown = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    return (inventory?.files || []).filter(row => !needle || row.path.toLowerCase().includes(needle));
  }, [inventory, filter]);
  const selectedBytes = useMemo(() => (inventory?.files || []).reduce((sum, row) => sum + (selected.has(row.path) ? row.bytes : 0), 0), [inventory, selected]);
  const blocker = modPackProblem({ inventory, selected, game, path });

  const inspect = async () => {
    setBusy("inspect"); setProblem(""); setPacked(null);
    local.set("gamedev.mod.project", project.trim());
    try {
      const result = await callNx("gamedev_mod_inspect_command", { projectPath: project.trim() });
      setInventory(result);
      setSelected(new Set((result.files || []).map(row => row.path)));
      setPath(current => current || defaultModExport(result.projectPath, game));
    } catch (failure) {
      setInventory(null);
      setProblem(friendlyError(failure?.message || "The project couldn't be listed."));
    } finally { setBusy(""); }
  };

  const pack = async () => {
    setBusy("pack"); setProblem(""); setPacked(null);
    local.set("gamedev.mod.game", game.trim());
    try {
      const files = inventory.files.map(row => row.path).filter(name => selected.has(name));
      setPacked(await callNx("gamedev_mod_pack_command", { projectPath: project.trim(), files, path: path.trim(), game: game.trim() }));
    } catch (failure) {
      setProblem(friendlyError(failure?.message || "The package couldn't be written."));
    } finally { setBusy(""); }
  };

  const toggle = name => setSelected(current => {
    const next = new Set(current);
    if (next.has(name)) next.delete(name); else next.add(name);
    return next;
  });
  const setShown = on => setSelected(current => {
    const next = new Set(current);
    for (const row of shown) if (on) next.add(row.path); else next.delete(row.path);
    return next;
  });

  return (
    <section className="nx-gd-card" aria-label="Pack a mod">
      <p className="nx-desk-copy">Pick the files that make your mod and get one .zip. Your files stay as they are, and nothing is put into a game.</p>
      <form className="nx-gd-setup" onSubmit={event => { event.preventDefault(); if (project.trim()) void inspect(); }}>
        <GamePathField label="The mod's folder" value={project} placeholder="my-mod" onChange={path => { setProject(path); setInventory(null); setPacked(null); }} />
        <Button type="submit" variant={inventory ? "outline" : "primary"} icon={FolderSearch} disabled={Boolean(busy) || !project.trim()}>
          {busy === "inspect" ? "Listing" : inventory ? "List again" : "List files"}
        </Button>
      </form>
      <GameFolderLine what="It" />

      {inventory ? (
        <>
          <p className="nx-gd-meta">
            <code title={inventory.projectPath}>{shortPath(inventory.projectPath)}</code>
            <span>{inventory.files.length} {inventory.files.length === 1 ? "file" : "files"}, {formatBytes(inventory.totalBytes)}</span>
            {ENGINE_WORDS[inventory.engineHint] ? <span>looks like a {ENGINE_WORDS[inventory.engineHint]}</span> : null}
          </p>
          {inventory.files.length ? (
            <div className="nx-gd-modfiles">
              <div className="nx-gd-modfiles-bar">
                <input className="nx-input" value={filter} onChange={event => setFilter(event.target.value)} placeholder="Filter files" aria-label="Filter files" spellCheck={false} />
                <Button onClick={() => setShown(true)}>All{filter ? " shown" : ""}</Button>
                <Button onClick={() => setShown(false)}>None{filter ? " shown" : ""}</Button>
              </div>
              <ul className="nx-gd-modlist" aria-label="Files to package">
                {shown.map(row => (
                  <li key={row.path}>
                    <label className="nx-gd-check">
                      <input type="checkbox" checked={selected.has(row.path)} onChange={() => toggle(row.path)} />
                      <span className="nx-gd-modpath" title={`${row.path}\nSHA-256 ${row.sha256}`}>{row.path}</span>
                      <span className="nx-gd-muted">{formatBytes(row.bytes)}</span>
                    </label>
                  </li>
                ))}
                {!shown.length ? <li className="nx-gd-muted">No file matches “{filter}”.</li> : null}
              </ul>
              <p className="nx-gd-muted" aria-live="polite">{selected.size} of {inventory.files.length} picked · {formatBytes(selectedBytes)}</p>
            </div>
          ) : <p className="nx-gd-note">Nothing to package here. Hidden files, build folders, keys and .zip files are left out.</p>}

          <form className="nx-gd-modform" onSubmit={event => { event.preventDefault(); if (!blocker) void pack(); }}>
            <label className="nx-gd-field"><span>Game it's for</span>
              <input className="nx-input" value={game} onChange={event => setGame(event.target.value)} placeholder="The game's name, like Stardew Valley" spellCheck={false} /></label>
            <label className="nx-gd-field"><span>Save the package as (in your game folder)</span>
              <input className="nx-input is-mono" value={path} onChange={event => setPath(event.target.value)} placeholder="mod-exports/my-mod.zip" spellCheck={false} /></label>
            <div className="nx-gd-form-foot">
              {blocker ? <span className="nx-gd-muted">{blocker}</span> : null}
              <Button type="submit" variant="primary" icon={Package} disabled={Boolean(busy) || Boolean(blocker)}>{busy === "pack" ? "Packaging" : "Package"}</Button>
            </div>
          </form>
        </>
      ) : null}

      {problem ? <p className="nx-gd-error" role="alert"><Icon as={TriangleAlert} size={14} />{(<ErrorNotice error={problem} />)}</p> : null}
      {packed ? (
        <div className="nx-gd-setup-done" role="status">
          <p className="nx-gd-result is-green"><StatusDot tone="green" /><strong>Package written</strong> with {packed.manifest?.files?.length || 0} files for {packed.manifest?.game}.</p>
          <dl className="nx-gd-facts">
            <dt>File</dt><dd><code title={packed.path}>{shortPath(packed.path, 3)}</code><IconButton icon={Copy} label="Copy the package path" onClick={() => copy(packed.path)} /></dd>
            <dt>SHA-256</dt><dd><code title={packed.sha256}>{String(packed.sha256 || "").slice(0, 16)}</code><IconButton icon={Copy} label="Copy SHA-256" onClick={() => copy(packed.sha256)} /></dd>
            <dt>Manifest</dt><dd><code>neyvia-mod.json</code> · {packed.manifest?.schema}</dd>
            <dt>Installed</dt><dd>{packed.installed ? "Yes" : "No. Install it with the game's own mod tools or loader."}</dd>
          </dl>
        </div>
      ) : null}
    </section>
  );
}

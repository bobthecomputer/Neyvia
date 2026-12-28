import { DisclosureSummary } from "./NxDisclosure.jsx";
import { useEffect, useState } from "react";
import { ListTree } from "lucide-react";
import { Icon, ago } from "./nxPrimitives.jsx";
import { formatVector } from "./nxGameDevModel.js";

const describe = value => { try { return typeof value === "object" ? JSON.stringify(value, null, 2) : String(value); } catch { return "Not readable"; } };
function SceneNode({ node, selected, onSelect, depth = 0, parent = "" }) {
  const id = node.path || `${parent}/${node.name}`;
  const children = node.children || [];
  return <li className="nx-gd-node"><button type="button" className="nx-gd-node-pick" aria-pressed={selected === id} onClick={() => onSelect({ node, id })}><span>{node.name}</span><small>{node.type}</small>{node.changed ? <span>Changed</span> : node.new ? <span>New</span> : null}</button>{children.length ? <details open={depth < 2}><DisclosureSummary>{children.length} {children.length === 1 ? "child" : "children"}</DisclosureSummary><ul>{children.map(child => <SceneNode key={child.path || child.name} node={child} parent={id} depth={depth + 1} selected={selected} onSelect={onSelect} />)}</ul></details> : null}</li>;
}

export function NxGameInspection({ receipt, running }) {
  const result = receipt.result || {};
  const [selected, setSelected] = useState(null);
  useEffect(() => { setSelected(null); }, [receipt.id]);
  const node = selected?.node || result.tree;
  return <section className="nx-gd-inspection" aria-label="Scene and selected node">
    <header className="nx-gd-card-head"><strong><Icon as={ListTree} size={14} />{running ? "What the game sees" : "What the editor sees"}</strong><span className="nx-gd-muted">{ago(receipt.finishedAt || receipt.createdAt)}{result.playing != null ? result.playing ? " · game running" : " · game stopped" : ""}</span></header>
    {result.scene ? <p className="nx-gd-meta">Scene {result.scene}</p> : null}
    <div className="nx-gd-inspection-grid"><nav aria-label="Scene tree"><h3>Scene tree</h3><p className="nx-gd-copy">Choose a node to see its recorded properties.</p><ul className="nx-gd-tree">{result.tree ? <SceneNode node={result.tree} selected={selected?.id} onSelect={setSelected} /> : null}</ul></nav>
      <section aria-label="Selected node"><h3>{node?.name || "Select a node"}</h3>{node ? <><p className="nx-gd-copy">{node.type}{node.path ? ` · ${node.path}` : ""}</p>{node.position ? <p>Position {formatVector(node.position)}</p> : null}<dl className="nx-gd-node-properties">{Object.entries(node).filter(([key]) => !["children","name","type","path","position"].includes(key)).map(([key,value]) => <div key={key}><dt>{key.replaceAll("_", " ")}</dt><dd><pre>{describe(value)}</pre></dd></div>)}</dl></> : null}{result.interaction ? <p className="nx-gd-copy">Game answered {describe(result.interaction)}</p> : null}</section>
    </div>
  </section>;
}

import { createContext, memo, useContext, useEffect, useMemo, useState } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { isLiveMessage } from "./neyviaLiveMessages.js";
import { GenUiContext, NxGenUi } from "./next/NxGenUi.jsx";
import { GENUI_LANG } from "./next/nxGenUi.js";
import "./NeyviaMessageBody.css";
import NxStreamingMarkdown from "./next/NxStreamingMarkdown.jsx";
import { useRunView } from "./next/nxRunViewApi.js";
import { outputLinks, remarkOutputLinks } from "./next/nxOutputLinks.js";
import { OutputLink } from "./next/NxOutputLink.jsx";
import { hideMemoryIds } from "./next/nxMemoryCitations.js";
import { prepareMarkdown, rehypeDirection, remarkMessage } from "./next/nxMessageMarkdown.js";
import { jumpInMessage, MessageCode, MessageFormula, MessageTable } from "./next/NxMessageParts.jsx";

const hastText = node => (node?.type === "text" ? node.value : (node?.children || []).map(hastText).join(""));

// A ```neyvia-ui block is drawn from Neyvia's component catalog (NxGenUi); every other code block stays code.
function Pre({ node, children, ...rest }) {
  const code = node?.children?.find(child => child.type === "element");
  const classes = code?.tagName === "code" ? [].concat(code.properties?.className || []) : [];
  if (classes.includes(`language-${GENUI_LANG}`)) return <NxGenUi source={hastText(code)} at={node.position?.start?.offset || 0} />;
  return <MessageCode {...rest} text={hastText(node).replace(/\n$/, "")}>{children}</MessageCode>;
}

const components = {
  pre: Pre,
  table: MessageTable,
  "nx-formula": MessageFormula,
  a: ({ children, href, id, className, "aria-describedby": describedBy, "aria-label": label }) => href?.startsWith("#")
    ? <a href={href} id={id} className={className} aria-describedby={describedBy} aria-label={label} onClick={event => jumpInMessage(event, href)}>{children}</a> : <a href={href} target="_blank" rel="noopener noreferrer" onClick={event => event.stopPropagation()}>{children}</a>,
  // A model-authored image URL must not trigger a background request on render.
  img: ({ alt, src }) => src ? <a href={src} target="_blank" rel="noopener noreferrer" onClick={event => event.stopPropagation()}>{alt || "Open image"}</a> : <span>{alt}</span>,
};

const OutputContext = createContext(null);
// Keep the Markdown component type stable when the run view refreshes, so an
// open image keeps its viewer and gallery position while the agent works.
function MessageLink(props) {
  const { links, view, sessionId } = useContext(OutputContext);
  if (props.href?.startsWith("#nx-output:")) {
    const name = decodeURIComponent(props.href.slice(11));
    const asset = links.get(name) || links.get(name.replaceAll("/", "\\")) || { path: name, name };   // a file the agent linked itself opens in the file pane
    if (asset) return <OutputLink asset={asset} view={view} sessionId={sessionId}>{props.children}</OutputLink>;
  }
  return components.a(props);
}
const linkedComponents = { ...components, a: MessageLink };

// Tables, task lists and bare links keep the existing GFM parser.
const REMARK = [remarkGfm, remarkMessage];
const REHYPE = [rehypeDirection];

/** Preserve the original lines in notes and local answers, including unnumbered rows.
 *  Lists, headings and code are left as Markdown makes them. */
function remarkBreaks() {
  const walk = node => {
    if (!node.children) return;
    node.children = node.children.flatMap(child => {
      if (child.type === "text" && child.value.includes("\n")) {
        return child.value.split(/\r?\n/).flatMap((part, index) => [...(index ? [{ type: "break" }] : []), ...(part ? [{ type: "text", value: part }] : [])]);
      }
      walk(child);
      return [child];
    });
  };
  return tree => walk(tree);
}

// A reply drawn once is not parsed again when its chat comes back (17 Dec: parsing was the largest part of going back to
// a chat). What is drawn depends on the words and on which output names become links; the most recent ones are kept.
const drawn = new Map();
const DRAWN_MAX = 300, DRAWN_CHARS = 1500000;
let drawnChars = 0;
function drawnMarkdown(value, remark, links, breaks = false) {
  const key = `${breaks ? "breaks\u0000" : ""}${[...links.keys()].join("\n")}\u0000${value}`;
  let element = drawn.get(key);
  if (element) drawn.delete(key);
  else {
    element = Markdown({ skipHtml: true, components: linkedComponents, remarkPlugins: remark, rehypePlugins: REHYPE, children: prepareMarkdown(value) });
    drawnChars += key.length;
  }
  drawn.set(key, element);
  for (const old of drawn.keys()) {
    if (drawn.size <= DRAWN_MAX && drawnChars <= DRAWN_CHARS) break;
    drawn.delete(old); drawnChars -= old.length;
  }
  return element;
}

export default memo(function NeyviaMessageBody({ text, streaming = false, revealKey = "", sessionId = null, breaks = false }) {
  const { view } = useRunView(sessionId);
  const links = useMemo(() => outputLinks(view?.assets), [view?.assets]);
  const outputs = useMemo(() => ({ links, view, sessionId }), [links, view, sessionId]);
  const remark = useMemo(() => [...REMARK, ...(breaks ? [remarkBreaks] : []), [remarkOutputLinks, { links }]], [links, breaks]);
  const value = hideMemoryIds(text);
  // A historical reply is immediate. Once a live reply starts, keep its same
  // renderer through the final drain; transport completion never dumps a queue.
  const [flow, setFlow] = useState(() => streaming || isLiveMessage(revealKey));
  useEffect(() => { if (streaming) setFlow(true); }, [streaming]);
  // Blocks learn their chat (for Send to agent) and whether the reply is still arriving.
  const genui = useMemo(() => ({ sessionId, streaming: Boolean(streaming), messageKey: revealKey, assets: view?.assets || [] }), [sessionId, streaming, revealKey, view?.assets]);
  return (
    <div className="neyvia-message-body neyvia-type-voice">
      <GenUiContext.Provider value={genui}>
        <OutputContext.Provider value={outputs}>
        {flow ? <NxStreamingMarkdown text={value} streaming={streaming} revealKey={revealKey} components={linkedComponents} remarkPlugins={remark} />
          : drawnMarkdown(value, remark, links, breaks)}
        </OutputContext.Provider>
      </GenUiContext.Provider>
    </div>
  );
});

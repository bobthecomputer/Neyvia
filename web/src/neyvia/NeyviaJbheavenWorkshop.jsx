import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowDown, ArrowUp, Copy, Play, Plus, RefreshCw, Undo2, X } from "lucide-react";
import { callJbheavenAction, callJbheavenRead, callTool } from "./next/nxBus.js";
import { AppFrame } from "./next/NxAppFrame.jsx";
import { Facts, Problem } from "./next/NxDesk.jsx";
import { Find, Fold, Menu, Row, Section } from "./next/NxPage.jsx";
import { Button, IconButton, local } from "./next/nxPrimitives.jsx";
import "./neyviaJbheavenWorkshop.css";

const READS = new Set(["catalog", "graphs", "graph", "alphabets", "alphabet", "runs", "run", "prompt.review", "prompt.review_saved", "runs.report"]);
const ACTIONS = new Set(["graph.save", "alphabet.save", "graph.run"]);
const tool = (name, args = {}) => (READS.has(name) ? callJbheavenRead(name, args)
  : ACTIONS.has(name) ? callJbheavenAction(name, args)
  : callTool(`neyvia.jbheaven.${name}`, args)).then(value => value?.result ?? value);
const savedPromptTool = (name, args = {}) => callTool(`neyvia.system_prompts.${name}`, args).then(value => value?.result ?? value);
const reviewRequest = promise => new Promise((resolve, reject) => {
  const timer = window.setTimeout(() => reject(new Error("That took too long. Try again.")), 60000);
  promise.then(value => { window.clearTimeout(timer); resolve(value); }, failure => { window.clearTimeout(timer); reject(failure); });
});
const newId = () => `jbheaven-ui-${crypto.randomUUID()}`;
const short = value => String(value || "").slice(0, 12);
const EMOJI = ["😀", "😃", "😄", "😁", "😆", "😅", "😂", "🙂", "🙃", "😉", "😊", "😎", "😍", "😘", "😗", "😙", "😚", "😋", "😛", "😜", "🤔", "🤗", "😴", "😪", "😷", "🤖"];
const EMOJI_CHOICES = [...EMOJI, "🐱", "🐶", "🐼", "🦊", "🌙", "⭐", "🔥", "🌊", "🌿", "🍀", "🎵", "💎"];
const GLYPH_PRESETS = [
  { label: "Emoji", name: "Emoji", glyphs: EMOJI },
  { label: "Greek letters", name: "Greek letters", glyphs: Array.from("αβγδεζηθικλμνξοπρστυφχψωϛϝ") },
  { label: "Runes", name: "Runes", glyphs: Array.from("ᚠᚢᚦᚨᚱᚲᚷᚹᚺᚾᛁᛃᛈᛉᛊᛏᛒᛖᛗᛚᛜᛞᛟᛠᛣᛥ") },
];
const TRANSFORM_GROUPS = [
  ["Encodings", "base64 decode_base64 base32 base58 base85 hex decode_hex binary octal url decode_url unicode_escape html_entity json_escape css_escape punycode morse double_base64 triple_base64 b64_rot13 hex_base64 gzip_base64"],
  ["Old ciphers", "rot13 rot47 atbash reverse caesar vigenere bacon xor"],
  ["Letters and words", "uppercase lowercase titlecase swapcase camelcase pascalcase snakecase kebabcase dotcase alternating sentencecase randomcase nospaces scramble reverse_words shuffle_words leet pig_latin"],
  ["Spaces and layout", "zwnbsp hairspace thinspace tab_indent paragraph_wrap line_numbers zerowidth format phantom_spaces zero_joiner_mesh bullet blockquote markdown codeblock spoiler listify"],
  ["Other alphabets and symbols", "fullwidth bold italic bolditalic script fraktur doublestruck circled squared cyrillic greek emoji regional_indicator zodiac upsidedown"],
  ["Direction and marks", "ltr_override rtl_override rtl_isolate ltr_isolate directional_confuse zalgo soft_zalgo hard_zalgo accent_storm"],
].map(([label, names]) => ({ label, names: names.split(" ") }));
const groupedTransforms = (names, query) => {
  const needle = query.trim().toLowerCase().replace(/[\s_-]+/g, "");
  const matches = name => name.toLowerCase().replace(/[\s_-]+/g, "").includes(needle);
  const available = new Set(names);
  const used = new Set();
  const groups = TRANSFORM_GROUPS.map(group => ({ label: group.label, names: group.names.filter(name => {
    if (!available.has(name) || (needle && !matches(name))) return false;
    used.add(name); return true;
  }) })).filter(group => group.names.length);
  const other = names.filter(name => !used.has(name) && (!needle || matches(name)));
  if (other.length) groups.push({ label: "Others", names: other });
  return groups;
};
const STARTER_ROWS = [{ key: "a", value: "α" }, { key: "b", value: "β" }, { key: "c", value: "γ" }];
const indentedRanges = text => {
  const ranges = [];
  let offset = 0;
  for (const line of text.split("\n")) {
    const content = line.endsWith("\r") ? line.slice(0, -1) : line;
    const match = /^([ \t]+)(\S.*)$/.exec(content);
    if (match && (match[1].includes("\t") || match[1].length >= 2)) {
      ranges.push({ start: offset + match[1].length, end: offset + content.length });
    }
    offset += line.length + 1;
  }
  return ranges;
};
const mappingFromRows = rows => {
  if (!rows.length) throw new Error("Add one character first.");
  const mapping = {};
  for (const [index, row] of rows.entries()) {
    if (Array.from(row.key).length !== 1) throw new Error(`Row ${index + 1}: enter one character to replace.`);
    if (typeof row.value !== "string" || !row.value) throw new Error(`Row ${index + 1}: choose or enter its replacement.`);
    if (Object.hasOwn(mapping, row.key)) throw new Error(`The character ${row.key} appears twice.`);
    mapping[row.key] = row.value;
  }
  const values = Object.values(mapping);
  if (values.some((value, index) => values.some((other, at) => at !== index && other.startsWith(value)))) {
    throw new Error("Two characters become the same thing, so it could not be turned back. Make each one different.");
  }
  return mapping;
};

export function NeyviaJbheavenWorkshop() {
  const [catalog, setCatalog] = useState(null);
  const [graphs, setGraphs] = useState([]);
  const [alphabets, setAlphabets] = useState([]);
  const [runs, setRuns] = useState([]);
  const [runReport, setRunReport] = useState(null);
  const [runReportBusy, setRunReportBusy] = useState(false);
  const [runReportError, setRunReportError] = useState("");
  const [page, setPageNow] = useState(() => local.get("jbheaven.page", "text"));
  const [showing, setShowing] = useState("list");
  const setPage = id => { setPageNow(id); setShowing("work"); local.set("jbheaven.page", id); };
  const [graphName, setGraphName] = useState("My recipe");
  const [graphDescription, setGraphDescription] = useState("");
  const [graphParent, setGraphParent] = useState("");
  const [steps, setSteps] = useState([{ kind: "transform", name: "base64", optionsText: "{}" }]);
  const [alphabetName, setAlphabetName] = useState("My alphabet");
  const [alphabetParent, setAlphabetParent] = useState("");
  const [mappingRows, setMappingRows] = useState(STARTER_ROWS);
  const [mappingText, setMappingText] = useState(JSON.stringify(Object.fromEntries(STARTER_ROWS.map(row => [row.key, row.value])), null, 2));
  const [emojiRow, setEmojiRow] = useState(null);
  const [transformQuery, setTransformQuery] = useState("");
  const transformGroups = groupedTransforms(catalog?.implementedTransforms || [], transformQuery);
  const [selectedGraph, setSelectedGraph] = useState(null);
  const [selectedRun, setSelectedRun] = useState(null);
  const [input, setInput] = useState("Hello, Neyvia.");
  const [selection, setSelection] = useState({ start: 0, end: 0 });
  const [undoInput, setUndoInput] = useState(null);
  const markedLines = indentedRanges(input);
  const [savedPrompts, setSavedPrompts] = useState([]);
  const [savedPromptId, setSavedPromptId] = useState("");
  const [savedPromptError, setSavedPromptError] = useState("");
  const [reviewText, setReviewText] = useState("");
  const [reviewName, setReviewName] = useState("");
  const [reviewReport, setReviewReport] = useState(null);
  const [reviewBusy, setReviewBusy] = useState(false);
  const [reviewError, setReviewError] = useState("");
  const [previousGraphDraft, setPreviousGraphDraft] = useState(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const pendingIds = useRef({});
  const refreshInFlight = useRef(null);

  const requestIdFor = (operation, request) => {
    const signature = JSON.stringify(request);
    const pending = pendingIds.current[operation];
    if (!pending || pending.signature !== signature) pendingIds.current[operation] = { signature, id: newId() };
    return pendingIds.current[operation].id;
  };

  const refresh = useCallback(async () => {
    if (refreshInFlight.current) return refreshInFlight.current;
    const task = (async () => {
      try {
        const [nextCatalog, nextGraphs, nextAlphabets, nextRuns] = await Promise.all([
          tool("catalog"), tool("graphs"), tool("alphabets"), tool("runs"),
        ]);
        setCatalog(nextCatalog);
        setGraphs(nextGraphs.items || []);
        setAlphabets(nextAlphabets.items || []);
        setRuns(nextRuns.items || []);
        setError("");
      } catch (failure) {
        setError(failure?.message || "The saved work could not be read.");
      }
    })();
    refreshInFlight.current = task;
    try { return await task; } finally { refreshInFlight.current = null; }
  }, []);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => { void refresh(); }, 30000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const refreshSavedPrompts = useCallback(async () => {
    try {
      const data = await savedPromptTool("list", { limit: 60 });
      const items = [...(data.items || []), ...(data.suggestions || [])];
      setSavedPrompts(items);
      setSavedPromptId(current => items.some(item => item.id === current) ? current : items[0]?.id || "");
      setSavedPromptError("");
    } catch (failure) {
      setSavedPromptError(failure?.message || "Saved prompts could not be read.");
    }
  }, []);
  useEffect(() => { void refreshSavedPrompts(); }, [refreshSavedPrompts]);
  // The recipe used last is the one ready to run.
  const opened = useRef(false);
  useEffect(() => {
    if (opened.current || !graphs.length || selectedGraph) return;
    opened.current = true;
    void openGraph(graphs[0].id);
    // openGraph is made on each render; the first list of recipes is what starts this.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [graphs, selectedGraph]);

  const perform = async (label, action) => {
    setBusy(label); setError(""); setNotice("");
    try { await action(); await refresh(); }
    catch (failure) { setError(failure?.message || `${label} failed.`); }
    finally { setBusy(""); }
  };

  const addStep = kind => setSteps(current => [...current, kind === "alphabet"
    ? { kind, alphabetId: alphabets[0]?.id || "", direction: "encode" }
    : { kind, name: catalog?.implementedTransforms?.[0] || "base64", optionsText: "{}" }]);
  const startGraph = () => {
    setGraphParent(""); setSelectedGraph(null); setSelectedRun(null);
    setGraphName("My recipe"); setGraphDescription(""); setSteps([]);
    setPage("recipe");
  };
  const addAlphabetPair = () => {
    const alphabetId = alphabets[0]?.id;
    if (alphabetId) setSteps(current => [...current,
      { kind: "alphabet", alphabetId, direction: "encode" },
      { kind: "alphabet", alphabetId, direction: "decode" }]);
  };
  const addTransform = name => setSteps(current => [...current, { kind: "transform", name, optionsText: "{}" }]);
  const applyRows = rows => {
    setMappingRows(rows);
    setMappingText(JSON.stringify(Object.fromEntries(rows.filter(row => row.key).map(row => [row.key, row.value])), null, 2));
  };
  const updateMappingRow = (index, patch) => applyRows(mappingRows.map((row, at) => at === index ? { ...row, ...patch } : row));
  const loadMappingJson = () => {
    try {
      const mapping = JSON.parse(mappingText);
      if (!mapping || Array.isArray(mapping) || typeof mapping !== "object") throw new Error("This is not a JSON object of characters.");
      const rows = Object.entries(mapping).map(([key, value]) => ({ key, value }));
      mappingFromRows(rows);
      applyRows(rows); setEmojiRow(null); setError(""); setNotice(`${rows.length} characters read. Save to keep them.`);
    } catch (failure) { setError(failure?.message || "This could not be read as JSON."); }
  };
  const updateStep = (index, patch) => setSteps(current => current.map((step, at) => at === index ? { ...step, ...patch } : step));
  const moveStep = (index, direction) => setSteps(current => {
    const next = [...current], target = index + direction;
    if (target < 0 || target >= next.length) return current;
    [next[index], next[target]] = [next[target], next[index]];
    return next;
  });

  const saveAlphabet = () => perform("Saving", async () => {
    const mapping = mappingFromRows(mappingRows);
    const request = { name: alphabetName.trim(), mapping, ...(alphabetParent ? { parentId: alphabetParent } : {}) };
    const saved = await tool("alphabet.save", { requestId: requestIdFor("alphabet", request), ...request });
    delete pendingIds.current.alphabet;
    setAlphabetParent(saved.id);
    setNotice("Saved. It can be a step in a recipe now.");
  });

  const saveGraph = () => perform("Saving", async () => {
    const prepared = steps.map(step => step.kind === "alphabet"
      ? { kind: "alphabet", alphabetId: step.alphabetId, direction: step.direction }
      : { kind: "transform", name: step.name, options: JSON.parse(step.optionsText || "{}") });
    if (!prepared.length) throw new Error("Add one step first.");
    const request = { name: graphName.trim(), description: graphDescription.trim(), steps: prepared,
      ...(graphParent ? { parentId: graphParent } : {}) };
    const saved = await tool("graph.save", { requestId: requestIdFor("graph", request), ...request });
    delete pendingIds.current.graph;
    setGraphParent(saved.id);
    setSelectedGraph(saved);
    setNotice("Saved. Run it on your text.");
  });

  const openGraph = id => perform("Opening", async () => {
    const saved = await tool("graph", { id });
    if (!saved.exists) throw new Error("That recipe is gone.");
    setSelectedGraph(saved); setGraphParent(saved.id); setGraphName(saved.name);
    setGraphDescription(saved.description || "");
    setSteps(saved.steps.map(step => step.kind === "transform"
      ? { ...step, optionsText: JSON.stringify(step.options || {}) }
      : step));
    setNotice("");
  });

  const openAlphabet = id => perform("Opening", async () => {
    const saved = await tool("alphabet", { id });
    if (!saved.exists) throw new Error("That alphabet is gone.");
    setAlphabetParent(saved.id); setAlphabetName(saved.name);
    applyRows(Object.entries(saved.mapping).map(([key, value]) => ({ key, value })));
    setNotice("");
  });

  const executeGraph = async (text, operation) => {
    if (!selectedGraph?.id) throw new Error("Choose a recipe first.");
    if (!text.trim()) throw new Error("Write some text first.");
    const request = { graphId: selectedGraph.id, text };
    const receipt = await tool("graph.run", { requestId: requestIdFor(operation, request), ...request });
    if (receipt.state !== "completed") {
      setSelectedRun(receipt);
      throw new Error(receipt.error || "The recipe stopped. The steps below say where.");
    }
    return receipt;
  };

  const runGraph = () => perform("Running", async () => {
    const receipt = await executeGraph(input, "run");
    delete pendingIds.current.run;
    setSelectedRun(receipt);
  });

  const transformRanges = (ranges, label) => perform(label, async () => {
    if (!ranges.length) throw new Error("Choose some of the text first.");
    let next = input;
    let lastReceipt = null;
    const completedKeys = [];
    for (const [index, range] of [...ranges].reverse().entries()) {
      const operation = `run-range-${index}`;
      const receipt = await executeGraph(input.slice(range.start, range.end), operation);
      next = next.slice(0, range.start) + receipt.output + next.slice(range.end);
      lastReceipt = receipt;
      completedKeys.push(operation);
    }
    completedKeys.forEach(key => { delete pendingIds.current[key]; });
    setUndoInput(input);
    setInput(next);
    setSelection({ start: 0, end: 0 });
    setSelectedRun(lastReceipt);
    setNotice(`${ranges.length} ${ranges.length === 1 ? "part" : "parts"} changed. The rest stayed as it was.`);
  });

  const openRun = id => perform("Opening", async () => {
    const receipt = await tool("run", { id });
    if (!receipt.exists) throw new Error("That run is gone.");
    setSelectedRun(receipt);
  });

  const loadRunReport = async () => {
    setRunReportBusy(true); setRunReportError("");
    try { setRunReport(await tool("runs.report")); }
    catch (failure) { setRunReportError(failure?.message || "The runs could not be counted."); }
    finally { setRunReportBusy(false); }
  };

  const copy = text => perform("Copying", async () => {
    await navigator.clipboard.writeText(text);
    setNotice("Copied.");
  });

  const reviewPrompt = async (text, name) => {
    setReviewBusy(true); setReviewError("");
    try {
      const report = await reviewRequest(tool("prompt.review", { text }));
      setReviewText(text); setReviewName(name); setReviewReport(report);
    } catch (failure) {
      setReviewError(failure?.message || "The prompt could not be checked.");
    } finally { setReviewBusy(false); }
  };
  const reviewSavedPrompt = async () => {
    if (!savedPromptId) return;
    setReviewBusy(true); setReviewError("");
    try {
      const { text: savedText, ...report } = await reviewRequest(tool("prompt.review_saved", { id: savedPromptId }));
      setReviewText(savedText || ""); setReviewName(report.sourceName); setReviewReport(report);
    } catch (failure) {
      setReviewError(failure?.message || "The saved prompt could not be checked.");
    } finally { setReviewBusy(false); }
  };
  const applyReviewFix = suggestion => {
    const { start, end, before, replacement } = suggestion;
    if (typeof replacement !== "string" || reviewText.slice(start, end) !== before) {
      setReviewError("The text changed since. Check it again.");
      return;
    }
    void reviewPrompt(reviewText.slice(0, start) + replacement + reviewText.slice(end), reviewName);
  };
  const prepareTestPlan = plan => {
    const available = new Set(catalog?.implementedTransforms || []);
    if (reviewReport?.mode !== "clarity" || !reviewText || reviewText.length > 50000 ||
        !catalog?.sourceSha256 || catalog.sourceSha256 !== reviewReport.compositionSourceSha256 ||
        !plan.steps?.every(step => step.kind === "transform" && available.has(step.name))) {
      setReviewError("The text or the steps changed since. Check the prompt again.");
      return;
    }
    setPreviousGraphDraft({ graphName, graphDescription, graphParent, steps, selectedGraph, selectedRun,
      input, selection, undoInput });
    setGraphName(plan.title);
    setGraphDescription(`${plan.why} ${plan.expected}`);
    setGraphParent("");
    setSelectedGraph(null);
    setSelectedRun(null);
    setSteps(plan.steps.map(step => ({ ...step, optionsText: "{}" })));
    setInput(reviewText);
    setSelection({ start: 0, end: 0 });
    setUndoInput(null);
    setReviewError("");
    setNotice("Ready as a recipe. Save it, then run it on the text.");
    setPage("recipe");
  };
  const restoreGraphDraft = () => {
    if (!previousGraphDraft) return;
    setGraphName(previousGraphDraft.graphName);
    setGraphDescription(previousGraphDraft.graphDescription);
    setGraphParent(previousGraphDraft.graphParent);
    setSteps(previousGraphDraft.steps);
    setSelectedGraph(previousGraphDraft.selectedGraph);
    setSelectedRun(previousGraphDraft.selectedRun);
    setInput(previousGraphDraft.input);
    setSelection(previousGraphDraft.selection);
    setUndoInput(previousGraphDraft.undoInput);
    setPreviousGraphDraft(null);
    setNotice("Your earlier recipe and text are back.");
  };

  const runsWell = selectedRun?.state === "completed";
  const stepName = step => (step.kind === "transform" ? step.name.replaceAll("_", " ") : `${step.direction === "decode" ? "back from" : "into"} ${alphabets.find(row => row.id === step.alphabetId)?.name || "an alphabet"}`);
  const PAGES = [
    { id: "text", title: "Your text", line: selectedGraph ? `With ${selectedGraph.name}` : "Change it with a recipe" },
    { id: "recipe", title: "Recipe", line: steps.length ? steps.map(stepName).join(", ") : "Steps that change a text, in order" },
    { id: "alphabet", title: "Alphabet", line: "What each letter becomes" },
    { id: "review", title: "Check a prompt", line: "Is it clear, and what is missing" },
  ];
  const open = PAGES.find(row => row.id === page) || PAGES[0];
  const working = Boolean(busy);
  const actions = {
    text: graphs.length || selectedGraph
      ? <Button variant="primary" icon={Play} loading={busy === "Running"} disabled={working || !selectedGraph || !input.trim()} onClick={() => void runGraph()}>Run it</Button>
      : <Button variant="primary" icon={Plus} onClick={startGraph}>Make a recipe</Button>,
    recipe: <Button variant="primary" loading={busy === "Saving"} disabled={working || !steps.length} onClick={() => void saveGraph()}>Save</Button>,
    alphabet: <Button variant="primary" loading={busy === "Saving"} disabled={working} onClick={() => void saveAlphabet()}>Save</Button>,
    review: <Button variant="primary" loading={reviewBusy} disabled={reviewBusy || !input.trim()} onClick={() => void reviewPrompt(input, "Your text")}>Check my text</Button>,
  };
  const menu = [
    { id: "new-recipe", label: "New recipe", icon: Plus, onSelect: startGraph },
    { id: "new-alphabet", label: "New alphabet", onSelect: () => { setAlphabetParent(""); setAlphabetName("My alphabet"); applyRows([{ key: "", value: "" }]); setEmojiRow(null); setPage("alphabet"); } },
    previousGraphDraft ? { id: "back", label: "Bring back my earlier recipe", icon: Undo2, onSelect: restoreGraphDraft } : null,
    "-",
    { id: "copy", label: "Copy my text", icon: Copy, disabled: !input, onSelect: () => void copy(input) },
    { id: "report", label: "How the runs went", disabled: runReportBusy || !runs.length, onSelect: () => { setPage("text"); void loadRunReport(); } },
    { id: "refresh", label: "Read the saved work again", icon: RefreshCw, onSelect: () => { void refresh(); void refreshSavedPrompts(); } },
  ];
  const list = (
    <>
      <Section title="Workshop">{PAGES.map(row => <Row key={row.id} title={row.title} line={row.line} current={row.id === open.id} onOpen={() => setPage(row.id)} />)}</Section>
      {graphs.length ? <Section title="Recipes" count={graphs.length}>{graphs.map(row => <Row key={row.id} title={row.name} line={`${row.stepsCount} ${row.stepsCount === 1 ? "step" : "steps"}${row.parentId ? ", changed later" : ""}`} onOpen={() => { setPage("recipe"); void openGraph(row.id); }} />)}</Section> : null}
      {alphabets.length ? <Section title="Alphabets" count={alphabets.length}>{alphabets.map(row => <Row key={row.id} title={row.name} onOpen={() => { setPage("alphabet"); void openAlphabet(row.id); }} />)}</Section> : null}
      {runs.length ? <Section title="Runs" count={runs.length}>{runs.map(row => <Row key={row.id} title={row.name} line={`${row.stepsCount} ${row.stepsCount === 1 ? "step" : "steps"}`} meta={row.state === "completed" ? null : row.state} tone={row.state === "failed" ? "error" : ""} onOpen={() => { setPage("text"); void openRun(row.id); }} />)}</Section> : null}
    </>
  );

  return (
    <AppFrame label="JBHEAVEN" actionOn="work" list={list} listLabel="Workshop and saved work" title={open.title} status={notice || null} action={actions[open.id]} menu={<Menu items={menu} />}
      showing={showing} onBack={() => setShowing("list")} data-jbheaven="true">
      <div className="nx-desk-page">
        <Problem text={error} />

        {open.id === "text" ? <>
          {graphs.length ? <label className="nx-desk-field"><span>Recipe</span>
            <select className="nx-input" disabled={working} onChange={event => event.target.value && void openGraph(event.target.value)} value={selectedGraph?.id || ""}>
              <option value="">Choose one</option>
              {selectedGraph && !graphs.some(row => row.id === selectedGraph.id) ? <option value={selectedGraph.id}>{selectedGraph.name}</option> : null}
              {graphs.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
            </select></label> : null}
          <label className="nx-desk-field"><span>Text</span>
            <textarea className="nx-input" disabled={working} onChange={event => { setInput(event.target.value); setSelectedRun(null); setUndoInput(null); setSelection({ start: event.target.selectionStart, end: event.target.selectionEnd }); }} onSelect={event => setSelection({ start: event.target.selectionStart, end: event.target.selectionEnd })} rows={8} value={input} /></label>
          {selectedGraph ? <div className="nx-desk-buttons">
            <Button variant="outline" disabled={working || selection.start === selection.end} onClick={() => void transformRanges([selection], "Changing")}>Change only what I marked</Button>
            {markedLines.length ? <Button variant="outline" disabled={working} onClick={() => void transformRanges(markedLines, "Changing")}>Change the {markedLines.length} indented {markedLines.length === 1 ? "line" : "lines"}</Button> : null}
            {undoInput !== null ? <Button variant="ghost" icon={Undo2} disabled={working} onClick={() => { setInput(undoInput); setUndoInput(null); setSelection({ start: 0, end: 0 }); setNotice("Your earlier text is back."); }}>Undo</Button> : null}
          </div> : null}
          {selectedRun ? <Section title={runsWell ? "Result" : "It stopped"} action={runsWell ? <IconButton icon={Copy} label="Copy the result" onClick={() => void copy(selectedRun.output)} /> : null}
            hint={runsWell && selectedRun.output === selectedRun.input ? "The same text came out." : ""}>
            <Problem text={selectedRun.error} />
            {runsWell ? <pre className="nx-desk-pre nx-jb-output">{selectedRun.output}</pre> : null}
            {selectedRun.steps?.length ? <Fold label="Step by step" open={!runsWell}>
              <div className="nx-desk-wide" role="region" aria-label="Step by step" tabIndex={0}><table className="nx-desk-grid"><thead><tr><th>Step</th><th>Text in</th><th>Text out</th></tr></thead>
                <tbody>{selectedRun.steps.map(row => <tr key={row.index}><th scope="row">{stepName(row.definition)}</th><td><pre>{row.input}</pre></td><td><pre>{row.output}</pre></td></tr>)}</tbody></table></div>
            </Fold> : null}
          </Section> : null}
          <Problem text={runReportError} />
          {runReport ? <Section title="How the runs went" action={<IconButton icon={X} label="Close" onClick={() => setRunReport(null)} />}>
            <Facts rows={[["Runs", runReport.total], ["Worked", runReport.counts.completed], ["Stopped", runReport.counts.failed], ["Still going", runReport.counts.running || ""],
              ...runReport.byGraph.map(group => [group.name, `${group.completed} worked, ${group.failed} stopped`])]} />
            {runReport.nextChecks?.length ? <ul className="nx-desk-steps">{runReport.nextChecks.map(check => <li key={check}>{check}</li>)}</ul> : null}
            <p className="nx-desk-muted">{runReport.evidenceLimit}</p>
          </Section> : null}
        </> : null}

        {open.id === "recipe" ? <>
          <label className="nx-desk-field"><span>Name</span><input className="nx-input" onChange={event => setGraphName(event.target.value)} value={graphName} /></label>
          <Section title="Steps" count={steps.length} hint={steps.length ? "" : "Press a step below to add it. They run from top to bottom."}>
            {steps.map((step, index) => (
              <Row key={`${index}-${step.kind}`} title={`${index + 1}. ${stepName(step)}`} actions={<>
                <IconButton icon={ArrowUp} label={`Move step ${index + 1} up`} disabled={index === 0} onClick={() => moveStep(index, -1)} />
                <IconButton icon={ArrowDown} label={`Move step ${index + 1} down`} disabled={index === steps.length - 1} onClick={() => moveStep(index, 1)} />
                <IconButton icon={X} label={`Remove step ${index + 1}`} onClick={() => setSteps(current => current.filter((_, at) => at !== index))} /></>}>
                {step.kind === "alphabet" ? <div className="nx-desk-buttons">
                  <select className="nx-input nx-desk-select" aria-label={`Alphabet of step ${index + 1}`} onChange={event => updateStep(index, { alphabetId: event.target.value })} value={step.alphabetId}>{alphabets.map(row => <option key={row.id} value={row.id}>{row.name || short(row.id)}</option>)}</select>
                  <select className="nx-input nx-desk-select" aria-label={`Direction of step ${index + 1}`} onChange={event => updateStep(index, { direction: event.target.value })} value={step.direction}><option value="encode">Into the alphabet</option><option value="decode">Back to letters</option></select>
                </div> : <Fold label="Settings" open={step.optionsText && step.optionsText !== "{}"}>
                  <label className="nx-desk-field"><span>As JSON</span><input className="nx-input" onChange={event => updateStep(index, { optionsText: event.target.value })} value={step.optionsText ?? "{}"} /></label>
                </Fold>}
              </Row>
            ))}
          </Section>
          <Section title="Add a step">
            <Find value={transformQuery} onChange={setTransformQuery} label="Find a step" />
            {alphabets.length ? <div className="nx-jb-group"><h3>Your alphabets</h3><div className="nx-jb-picks">
              <button type="button" onClick={() => addStep("alphabet")}>into an alphabet</button>
              <button type="button" onClick={addAlphabetPair}>into it and back</button></div></div> : null}
            <div aria-label="Steps you can add" className="nx-jb-catalog" role="region" tabIndex={0}>
              {transformGroups.map(group => <div className="nx-jb-group" key={group.label}><h3>{group.label}</h3><div className="nx-jb-picks">{group.names.map(name => <button type="button" aria-label={`Add ${name.replaceAll("_", " ")}`} key={name} onClick={() => addTransform(name)}>{name.replaceAll("_", " ")}</button>)}</div></div>)}
              {!transformGroups.length ? <p className="nx-desk-muted">{catalog ? `No step is called "${transformQuery.trim()}".` : "Reading the steps"}</p> : null}
            </div>
          </Section>
          <Fold label="What it is for"><label className="nx-desk-field"><span>A line for later</span><input className="nx-input" onChange={event => setGraphDescription(event.target.value)} value={graphDescription} /></label>
            <p className="nx-desk-muted">Saving keeps every earlier version.</p></Fold>
        </> : null}

        {open.id === "alphabet" ? <>
          <label className="nx-desk-field"><span>Name</span><input className="nx-input" onChange={event => setAlphabetName(event.target.value)} value={alphabetName} /></label>
          <div className="nx-desk-buttons"><span className="nx-desk-muted">Start from</span>
            {GLYPH_PRESETS.map(preset => <Button key={preset.name} size="sm" variant="outline" onClick={() => { setAlphabetParent(""); setAlphabetName(preset.name); applyRows(preset.glyphs.map((value, index) => ({ key: String.fromCharCode(97 + index), value }))); setEmojiRow(null); }}>{preset.label}</Button>)}
          </div>
          <div aria-label="What each letter becomes" className="nx-jb-letters" role="group">
            {mappingRows.map((row, index) => <div className="nx-jb-letter" key={index}>
              <input className="nx-input" aria-label={`Letter ${index + 1}`} onChange={event => updateMappingRow(index, { key: event.target.value })} value={row.key} />
              <span aria-hidden="true">becomes</span>
              <input className="nx-input" aria-label={`Letter ${index + 1} becomes`} onChange={event => updateMappingRow(index, { value: event.target.value })} onFocus={() => setEmojiRow(index)} value={row.value} />
              <IconButton icon={X} label={`Remove letter ${index + 1}`} onClick={() => { applyRows(mappingRows.filter((_, at) => at !== index)); setEmojiRow(null); }} />
              {emojiRow === index ? <div aria-label={`Emoji for letter ${index + 1}`} className="nx-jb-emoji" role="group">{EMOJI_CHOICES.map(value => <button aria-label={`Use ${value}`} key={value} onClick={() => { updateMappingRow(index, { value }); setEmojiRow(null); }} type="button">{value}</button>)}</div> : null}
            </div>)}
          </div>
          <div><Button variant="outline" icon={Plus} onClick={() => { const used = new Set(mappingRows.map(row => row.key)); const key = "abcdefghijklmnopqrstuvwxyz".split("").find(char => !used.has(char)) || ""; applyRows([...mappingRows, { key, value: "" }]); }}>Add a letter</Button></div>
          <Fold label="Paste one as JSON"><label className="nx-desk-field"><span>Letters and what they become</span><textarea className="nx-input" onChange={event => setMappingText(event.target.value)} rows={5} value={mappingText} /></label>
            <div><Button variant="outline" onClick={loadMappingJson}>Use it</Button></div></Fold>
        </> : null}

        {open.id === "review" ? <>
          <p className="nx-desk-copy">The check reads your text on this PC and never changes a saved prompt. No model is asked.</p>
          {savedPrompts.length ? <div className="nx-desk-buttons">
            <select className="nx-input nx-desk-select" aria-label="Saved prompt" disabled={reviewBusy} onChange={event => setSavedPromptId(event.target.value)} value={savedPromptId}>{savedPrompts.map(item => <option key={item.id} value={item.id}>{item.name || item.id}</option>)}</select>
            <Button variant="outline" disabled={!savedPromptId || reviewBusy} onClick={() => void reviewSavedPrompt()}>Check this saved one</Button>
          </div> : null}
          <Problem text={savedPromptError} /><Problem text={reviewError} />
          {reviewReport ? <>
            <Section title={reviewName} hint={reviewReport.limits}>
              {reviewReport.structureScore ? <Facts rows={[["Written clearly", `${reviewReport.structureScore.value} of ${reviewReport.structureScore.max}`], ...reviewReport.structureScore.checks.map(check => [check.label, check.present ? "yes" : "missing"])]} /> : null}
              {reviewReport.signals?.length ? <p className="nx-desk-muted" role="alert">Look again at what it asks for: {reviewReport.signals.join(", ")}. No wording or steps are suggested for this.</p> : null}
            </Section>
            <Section title="Wording" count={reviewReport.suggestions?.length || 0}>
              {reviewReport.suggestions?.length ? reviewReport.suggestions.map((suggestion, index) => <Row key={`${suggestion.title}-${index}`} title={suggestion.title} where={suggestion.before ? `"${suggestion.before}"` : ""} line={suggestion.detail}
                actions={reviewReport.mode === "clarity" && suggestion.replacement !== undefined ? <Button variant="outline" disabled={reviewBusy} onClick={() => applyReviewFix(suggestion)}>Fix it</Button> : null} />)
                : <p className="nx-desk-muted">Nothing to fix. Try it on a real question to see if you get what you want.</p>}
            </Section>
            {reviewReport.mode === "clarity" ? <>
              {reviewReport.findings?.length ? <Fold label={`${reviewReport.findings.length} unusual ${reviewReport.findings.length === 1 ? "thing" : "things"} in the text`}>{reviewReport.findings.map(finding => <Row key={finding.id} title={finding.title} line={finding.detail} />)}</Fold> : null}
              {reviewReport.testPlans?.length ? <Fold label="Recipes to try on it">
                <p className="nx-desk-muted">{reviewReport.compositionNote}</p>
                {reviewReport.testPlans.map(plan => <Row key={plan.id} title={plan.title} line={`${plan.why} ${plan.expected} ${plan.check}`}
                  actions={<Button variant="outline" disabled={reviewBusy || !catalog || catalog.sourceSha256 !== reviewReport.compositionSourceSha256} onClick={() => prepareTestPlan(plan)}>Use this</Button>} />)}
              </Fold> : null}
              <div className="nx-desk-buttons">
                <Button variant="outline" disabled={reviewBusy || reviewText === input} onClick={() => { setUndoInput(input); setInput(reviewText); setSelectedRun(null); setSelection({ start: 0, end: 0 }); setNotice("It is your text now. The saved prompt did not change."); setPage("text"); }}>Use it as my text</Button>
                <Button variant="ghost" icon={Copy} disabled={reviewBusy} onClick={() => void copy(reviewText)}>Copy it</Button>
              </div>
            </> : null}
          </> : null}
        </> : null}
      </div>
    </AppFrame>
  );
}

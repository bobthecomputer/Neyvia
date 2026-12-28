// The browser remembers a failed module request for the lifetime of a tab.
// Keep Vite's normal imports (including its CSS preloads) on the first attempt.
// A later request for the same failed pane can then use a fresh module URL.
// This function is included in the chunks that open panels, before hashing.
function __neyviaPane(path, base, load) {
  const retries = __neyviaPane.retries ||= new Map();
  const attempt = retries.get(path) || 0;
  const promise = attempt ? import(new URL(path + "?retry=" + attempt, base).href) : load();
  return promise.catch(error => {
    if (/dynamically imported module|Importing a module script failed|Loading chunk .* failed/i.test(error?.message)) {
      retries.set(path, attempt + 1);
    }
    throw error;
  });
}

export function retryPaneImports() {
  return {
    name: "neyvia-pane-retry",
    apply: "build",
    transform(code, id) {
      if (id !== "\0vite/preload-helper.js") return null;
      // Both pinned builders remember the stylesheet *before* it loads and
      // also look for an existing link. Clear both on error, retaining the
      // original rejection. The next open will wait for a real stylesheet.
      const start = 'link.addEventListener("error",';
      if (!code.includes(start) || !code.includes("seen[dep]")) this.error("Check the Vite stylesheet retry after upgrading Vite");
      return { code: code.replace(start, 'link.addEventListener("error", () => { delete seen[dep]; link.remove(); }); $&'), map: null };
    },
    renderChunk(code, chunk) {
      if (!chunk.dynamicImports.length || !chunk.moduleIds.some(id =>
        /\/neyvia\/next\/Nx(?:Shell|ShellParts|Panes|Stage|Settings|ToolScreens)\.jsx$/.test(id.replaceAll("\\", "/")))) return null;
      // Only compiled, relative module references. No runtime strings, worker
      // URLs, or user input can select the file to run.
      const imports = [];
      function visit(node) {
        if (node.type === "ImportExpression" && /^\.\/[^?/#]+\.js$/.test(node.source?.value)) imports.push(node);
        for (const child of Object.values(node)) {
          if (Array.isArray(child)) { for (const item of child) if (item?.type) visit(item); }
          else if (child?.type) visit(child);
        }
      }
      visit(this.parse(code));
      if (!imports.length) return null;
      for (const { start, end, source } of imports.sort((a, b) => b.start - a.start)) {
        const expression = code.slice(start, end);
        if (!expression.startsWith("import(")) this.error("Cannot identify a screen import in " + chunk.fileName);
        code = code.slice(0, start) + `__neyviaPane(${JSON.stringify(source.value)}, import.meta.url, () => ${expression})` + code.slice(end);
      }
      return { code: code + "\n" + __neyviaPane.toString(), map: null };
    },
  };
}

// Bounded source migration/audit. Run with --write only after inspecting its inventory.
import { readFileSync, writeFileSync, readdirSync, mkdirSync } from 'node:fs';
import { resolve, relative, dirname } from 'node:path';
import { parse } from '@babel/parser';
import traverseModule from '@babel/traverse';
const traverse = traverseModule.default;
const root = resolve(import.meta.dirname, '..');
const proof = 'C:/Users/user/Projects/plans/logs/n6/errors/proof';
const write = process.argv.includes('--write');
const rows = [], excluded = [], changed = [];
function files(dir) { return readdirSync(dir, { withFileTypes: true }).flatMap(e => e.isDirectory() ? files(resolve(dir, e.name)) : /\.[jt]sx$/.test(e.name) ? [resolve(dir, e.name)] : []); }
function errorValue(node) {
  if (!node) return false;
  if (node.type === 'Identifier') return /^(?:[a-z]*Error|error|failure|fault|problem|readError|outputError)$/i.test(node.name);
  if (node.type === 'MemberExpression' || node.type === 'OptionalMemberExpression') return /^(?:[a-z]*Error|error|failure|fault|problem|lastError)$/i.test(node.property?.name || '') || (/^(message|text|detail)$/.test(node.property?.name) && errorValue(node.object));
  return false;
}
function containsError(node) {
  if (!node || typeof node !== 'object') return false;
  if (errorValue(node)) return true;
  return Object.entries(node).some(([k, v]) => !['loc', 'comments', 'tokens'].includes(k) && (Array.isArray(v) ? v.some(containsError) : typeof v === 'object' && containsError(v)));
}
function containsJsx(node) { return node && typeof node === 'object' && (/^JSX/.test(node.type) || Object.entries(node).some(([k, v]) => k !== 'loc' && (Array.isArray(v) ? v.some(containsJsx) : typeof v === 'object' && containsJsx(v)))); }
// Roll back ONLY exact edits from the first inventory pass; never restore whole files over somebody's work.
if (process.argv.includes('--repair-first-pass')) {
  const migration = JSON.parse(readFileSync(resolve(proof, 'migration.json'), 'utf8'));
  for (const path of migration.files) {
    const file = resolve(root, path); let text = readFileSync(file, 'utf8');
    for (const row of migration.rows.filter(row => row.file === path.replaceAll('\\', '/'))) text = text.replace(`<${row.component} error={${row.expression}} />`, `{${row.expression}}`);
    text = text.replace(/^import \{ (?:ErrorNotice|ErrorSummary)(?:, (?:ErrorNotice|ErrorSummary))* \} from "[^"]+NxErrorNotice.jsx";\r?\n/, '');
    writeFileSync(file, text);
  }
}
for (const file of files(resolve(root, 'web/src'))) {
  if (/NxErrorNotice\.jsx$/.test(file)) continue;
  const source = readFileSync(file, 'utf8'), eol = source.includes('\r\n') ? '\r\n' : '\n';
  const ast = parse(source, { sourceType: 'module', plugins: ['jsx', 'typescript'] });
    const edits = [], imports = new Set();
  traverse(ast, { JSXExpressionContainer(path) {
    const n = path.node, expr = n.expression;
    if (!containsError(expr) || containsJsx(expr) || path.parent.type === 'JSXAttribute') return;
    const raw = source.slice(expr.start, expr.end);
    const ancestors = path.getAncestry().filter(p => p.node.type === 'JSXElement');
    const names = ancestors.map(p => p.node.openingElement.name.name);
    const record = { file: relative(root, file).replaceAll('\\', '/'), line: n.loc.start.line, expression: raw };
    if (names.some(name => ['pre', 'code', 'details'].includes(name))) { excluded.push({ ...record, disposition: 'Already in explicit diagnostics/details' }); return; }
    const component = names.some(name => ['button', 'Button', 'a', 'summary', 'option', 'IconButton'].includes(name)) ? 'ErrorSummary' : 'ErrorNotice';
    const rawOf = node => source.slice(node.start, node.end);
    const notice = node => `(<${component} error={${rawOf(node)}} />)`;
    // Transform value branches, never conditions, status maps, progress or successful fallback text.
    function render(node) {
      if (errorValue(node)) return notice(node);
      if (node.type === 'LogicalExpression') {
        if (['||', '??'].includes(node.operator) && errorValue(node.left)) return `(${rawOf(node.left)} ? ${notice(node.left)} : ${render(node.right)})`;
        const right = render(node.right);
        return right === rawOf(node.right) ? rawOf(node) : `(${rawOf(node.left)} ${node.operator} ${right})`;
      }
      if (node.type === 'ConditionalExpression') {
        const yes = render(node.consequent), no = render(node.alternate);
        return yes === rawOf(node.consequent) && no === rawOf(node.alternate) ? rawOf(node) : `(${rawOf(node.test)} ? ${yes} : ${no})`;
      }
      if (node.type === 'TemplateLiteral' && node.expressions.some(containsError)) return notice(node);
      if (node.type === 'CallExpression' && node.arguments.some(containsError)) return notice(node);
      return rawOf(node);
    }
    const replacement = render(expr);
    if (replacement === raw) { excluded.push({ ...record, disposition: 'Condition/status or human explanatory text, not raw error output' }); return; }
    rows.push({ ...record, component });
    edits.push({ start: n.start, end: n.end, text: `{${replacement}}` });
    imports.add(component);
  }});
  if (!edits.length) continue;
  let next = source;
  for (const edit of edits.sort((a, b) => b.start - a.start)) next = next.slice(0, edit.start) + edit.text + next.slice(edit.end);
  let path = relative(dirname(file), resolve(root, 'web/src/neyvia/next/NxErrorNotice.jsx')).replaceAll('\\', '/');
  if (!path.startsWith('.')) path = './' + path;
  next = `import { ${[...imports].join(', ')} } from "${path}";${eol}` + next;
  if (write) writeFileSync(file, next);
  changed.push(relative(root, file));
}
mkdirSync(proof, { recursive: true });
writeFileSync(resolve(proof, write ? 'migration.json' : 'inventory-rendered-errors.json'), JSON.stringify({ rows, excluded, files: changed }, null, 2));
console.log(JSON.stringify({ write, displays: rows.length, diagnosticsAlreadyFolded: excluded.length, files: changed.length }));

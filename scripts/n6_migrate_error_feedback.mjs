import { readFileSync, writeFileSync, readdirSync } from 'node:fs';
import { resolve, relative, dirname } from 'node:path';
import { parse } from '@babel/parser';
import traverseModule from '@babel/traverse';
const traverse = traverseModule.default, root = resolve(import.meta.dirname, '..'), receipts = [];
const files = dir => readdirSync(dir, { withFileTypes: true }).flatMap(e => e.isDirectory() ? files(resolve(dir, e.name)) : /\.[jt]sx$/.test(e.name) ? [resolve(dir, e.name)] : []);
for (const file of files(resolve(root, 'web/src'))) {
  const source = readFileSync(file, 'utf8'), edits = [];
  if (!/set(?:Note|Notice|Message)\(/.test(source)) continue;
  const ast = parse(source, { sourceType: 'module', plugins: ['jsx', 'typescript'] });
  traverse(ast, { CallExpression(path) {
    if (!/^set(?:Note|Notice|Message)$/.test(path.node.callee.name || '') || !path.findParent(p => p.node.type === 'CatchClause')) return;
    const arg = path.node.arguments[0];
    if (!arg || arg.type === 'JSXElement' || arg.type === 'ArrowFunctionExpression' || (arg.type === 'StringLiteral' && !arg.value)) return;
    const text = source.slice(arg.start, arg.end);
    edits.push({ start: arg.start, end: arg.end, text: `<ErrorNotice error={${text}} />` });
    receipts.push({ file: relative(root, file).replaceAll('\\', '/'), line: arg.loc.start.line, expression: text, disposition: 'Caught failure rendered as ErrorNotice; successful feedback remains unchanged' });
  }});
  if (!edits.length) continue;
  let next = source;
  for (const e of edits.sort((a, b) => b.start - a.start)) next = next.slice(0, e.start) + e.text + next.slice(e.end);
  if (!/import \{[^}]*\bErrorNotice\b[^}]*\} from ["'][^"']*NxErrorNotice.jsx/.test(source)) {
    let path = relative(dirname(file), resolve(root, 'web/src/neyvia/next/NxErrorNotice.jsx')).replaceAll('\\', '/');
    if (!path.startsWith('.')) path = './' + path;
    const existing = /import \{ ([^}]+) \} from ["'][^"']*NxErrorNotice.jsx["'];/.exec(next);
    next = existing ? next.replace(existing[0], existing[0].replace(existing[1], existing[1] + ', ErrorNotice')) : `import { ErrorNotice } from "${path}";${source.includes('\r\n') ? '\r\n' : '\n'}` + next;
  }
  writeFileSync(file, next);
}
writeFileSync('C:/Users/user/Projects/plans/logs/n6/errors/proof/feedback-migration.json', JSON.stringify(receipts, null, 2));
console.log(`Migrated ${receipts.length} caught feedback displays`);

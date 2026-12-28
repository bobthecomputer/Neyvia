#!/usr/bin/env node
'use strict';

// Names a web module uses but never binds, where another web module exports that name.
// That is the "commandText is not defined" crash class: a helper called without its import.
// Reads stdin JSONL {file, source}; writes one JSONL row per file {file, exports, unbound}.
// Never reads files or writes state; Python owns the file list.
const readline = require('node:readline');
const { parse } = require(process.env.P22_BABEL_PARSER_PATH);
const traverse = require(process.env.P22_BABEL_TRAVERSE_PATH).default;

function collect(source, filename) {
  const plugins = ['jsx', 'decorators-legacy', 'importAttributes', 'topLevelAwait'];
  if (/\.(ts|tsx|mts|cts)$/i.test(filename)) plugins.push('typescript');
  const ast = parse(source, { sourceType: 'module', sourceFilename: filename, allowAwaitOutsideFunction: true,
    errorRecovery: true, plugins });
  const exports = new Set();
  const unbound = new Map();
  traverse(ast, {
    ExportNamedDeclaration(path) {
      const decl = path.node.declaration;
      if (decl && decl.id && decl.id.name) exports.add(decl.id.name);
      if (decl && decl.declarations) for (const d of decl.declarations) if (d.id && d.id.name) exports.add(d.id.name);
      for (const s of path.node.specifiers || []) if (s.exported && s.exported.name) exports.add(s.exported.name);
    },
    ReferencedIdentifier(path) {
      const name = path.node.name;
      if (path.parentPath.isJSXMemberExpression() || path.isJSXIdentifier() && /^[a-z]/.test(name)) return;
      if (path.scope.hasBinding(name, true)) return;
      if (!unbound.has(name)) unbound.set(name, path.node.loc ? path.node.loc.start.line : 0);
    },
  });
  return { exports: [...exports], unbound: [...unbound].map(([name, line]) => ({ name, line })) };
}

const input = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
input.on('line', (line) => {
  const row = JSON.parse(line);
  try {
    process.stdout.write(JSON.stringify({ file: row.file, ...collect(row.source, row.file) }) + '\n');
  } catch (error) {
    process.stdout.write(JSON.stringify({ file: row.file, error: String(error && error.message || error) }) + '\n');
  }
});

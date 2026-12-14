/**
 * Prints the spans a renamer must NOT touch in a TypeScript/JSX source.
 *
 * Three kinds of text look like code and are not: a string literal, the text
 * between two JSX tags, and a regular-expression literal. Each one cost this
 * repository a corruption. A sentence between a `<p>` and its closing tag
 * carries no quote, so a quote-aware scanner reads it as code; and a regex
 * literal holding an APOSTROPHE — this interface is written in French, so its
 * patterns are full of them — opens a string that never closes, after which
 * every literal in the file is read as code.
 *
 * No heuristic separates them reliably — prose between `}` and `{` also
 * describes `} export function Name(): Thing {`. The compiler's parser does,
 * and it is already a dependency of the maquette's design app.
 *
 * That dependency comes in two shapes, told apart by what the package offers.
 * Up to TypeScript 6 the parser is a function of the package itself. From
 * TypeScript 7 the package itself carries only its version: the parser is the
 * native compiler, reached through the API the package ships.
 *
 * Usage: node scripts/source-spans.mjs <file>
 * Output: one `kind start end` triple per line — `protected` or `comment`.
 */
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";

// Resolved from the maquette's manifest, so the names below go through the
// package's `exports`: TypeScript 7 declares no `main`, and a path to its
// folder resolves to nothing.
const require_ = createRequire(new URL("../webui/design/package.json", import.meta.url));
const ts = require_("typescript");

const file = process.argv[2];
const text = readFileSync(file, "utf8");
const jsx = /\.(tsx|jsx)$/.test(file);

// A template's fixed pieces are protected; its `${…}` interpolations are code
// and are where most of this engine's markup reads its state, so the head,
// middle and tail spans are emitted one by one rather than the whole literal.
const protectedKinds = ({ SyntaxKind }) => new Set([
  SyntaxKind.JsxText,
  SyntaxKind.StringLiteral,
  SyntaxKind.NoSubstitutionTemplateLiteral,
  SyntaxKind.TemplateHead,
  SyntaxKind.TemplateMiddle,
  SyntaxKind.TemplateTail,
  SyntaxKind.RegularExpressionLiteral,
]);

const out = [];

// Comments carry backticked mentions of identifiers, which DO move with a
// rename, so they are reported apart rather than protected outright.
//
// Neither reading below uses a scanner with no parser behind it: such a scanner
// cannot tell `/` dividing from `/` opening a pattern, and the one tried here
// silently stopped reporting comments a third of the way through the file —
// the very failure this tool exists to prevent.
function readWithCompilerApi() {
  const source = ts.createSourceFile(
    file, text, ts.ScriptTarget.Latest, true, jsx ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
  const kinds = protectedKinds(ts);
  const walk = (node) => {
    if (kinds.has(node.kind)) out.push(["protected", node.getStart(source), node.getEnd()]);
    ts.forEachChild(node, walk);
  };
  walk(source);

  // The walk goes down to TOKENS, and reads both trivia kinds: a comment on
  // its own line leads the token after it, while one sharing a line with the
  // code before it trails that token, and reading only the first kind left
  // exactly those uncaught.
  const seen = new Set();
  const comments = (node) => {
    for (const [get, at] of [[ts.getLeadingCommentRanges, node.getFullStart()],
                             [ts.getTrailingCommentRanges, node.getEnd()]]) {
      for (const range of get(text, at) ?? []) {
        const key = `${range.pos}:${range.end}`;
        if (!seen.has(key)) { seen.add(key); out.push(["comment", range.pos, range.end]); }
      }
    }
    for (const child of node.getChildren(source)) comments(child);
  };
  comments(source);
  for (const range of ts.getTrailingCommentRanges(text, source.getEnd()) ?? []) {
    out.push(["comment", range.pos, range.end]);
  }
}

async function readWithNativeApi() {
  const load = (entry) => import(pathToFileURL(require_.resolve(`typescript/unstable/${entry}`)).href);
  const [{ API }, { createVirtualFileSystem }, ast] = await Promise.all(["sync", "fs", "ast"].map(load));
  // The text is parsed alone, in a virtual file system: opening the real file
  // would load whichever project's tsconfig holds it.
  const name = `/virtual/source.${jsx ? "tsx" : "ts"}`;
  // This parser drops a byte order mark, which the caller keeps and counts: a
  // space holds its place, so no offset moves.
  const parsed = text.replace(/^\uFEFF/, " ");
  const api = new API({ cwd: "/virtual", fs: createVirtualFileSystem({ [name]: parsed }) });
  try {
    const snapshot = api.updateSnapshot({ openFiles: [name] });
    const source = snapshot.getDefaultProjectForFile(name).program.getSourceFile(name);
    // An offset is only worth something over the very text the caller holds.
    if (source.text !== parsed) throw new Error(`${file}: the parser read a text that is not the file's`);
    const kinds = protectedKinds(ast);
    const walk = (node) => {
      if (kinds.has(node.kind)) out.push(["protected", node.getStart(source), node.getEnd()]);
      node.forEachChild(walk);
    };
    walk(source);
  } finally {
    api.close();
  }

  // This tree lists no tokens to read trivia from. It does not need to: the
  // parser has named every string, template piece, pattern and JSX text, and
  // between those `//` and `/*` can only open a comment.
  const comment = /\/\/[^\r\n\u2028\u2029]*|\/\*[\s\S]*?(?:\*\/|$)/g;
  let from = 0;
  const gapEnds = [...out].sort((x, y) => x[1] - y[1]).concat([["end", text.length, text.length]]);
  for (const [, start, end] of gapEnds) {
    for (const match of text.slice(from, start).matchAll(comment)) {
      out.push(["comment", from + match.index, from + match.index + match[0].length]);
    }
    from = end;
  }
}

if (typeof ts.createSourceFile === "function") readWithCompilerApi();
else await readWithNativeApi();

for (const [k, a, b] of out.sort((x, y) => x[1] - y[1])) console.log(`${k} ${a} ${b}`);

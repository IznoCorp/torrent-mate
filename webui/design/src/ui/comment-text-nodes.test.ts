// A COMMENT WRITTEN BETWEEN TWO TAGS IS PRINTED ON THE PAGE. After `(<>`, `//` opens no comment: it is the text of the
// fragment, and four such lines stood on the sheet of every medium not followed (the reading of torrent-mate#1593).
//
// THE COMPILER'S OWN PARSER TELLS TEXT FROM COMMENT, over every component at once; it accepts the text, so a type check
// never says it. The repository runs no linter whose rule would (`react/jsx-no-comment-textnodes`).
import { describe, expect, it } from "vitest";
import { SyntaxKind, type Node } from "typescript/ast";
import { API } from "typescript/sync";

const SOURCES = import.meta.glob<string>("../**/*.tsx", { query: "?raw", import: "default", eager: true });
const COMMENT = /^\s*(\/\/|\/\*)/m;

/**
 * The texts between tags that are written as comments.
 *
 * @param sources The sources, by path.
 * @returns Each, named by its file.
 */
function printedComments(sources: Record<string, string>): string[] {
  const api = new API({ cwd: "/virtual" });
  const found: string[] = [];
  try {
    for (const [path, text] of Object.entries(sources)) {
      const { sourceFile: source } = api.createSourceFile(`/virtual/${path.replace(/^(\.\.?\/)+/, "")}`, text);
      const walk = (node: Node): void => {
        if (node.kind === SyntaxKind.JsxText) {
          const words = source.text.slice(node.pos, node.end);
          if (COMMENT.test(words)) found.push(`${path}: ${words.trim().slice(0, 60)}`);
        }
        node.forEachChild(walk);
      };
      walk(source);
    }
  } finally {
    api.close();
  }
  return found;
}

describe("a comment between two tags", () => {
  it("is found where the page would print it, and not where it is one", () => {
    const printed = "export const a = (<>\n  // seen by the reader\n  <b/></>);";
    const said = "export const a = (<>\n  {/* not seen */}\n  <b title=\"//\"/> https://x</>);";
    expect(printedComments({ "a.tsx": printed, "b.tsx": said })).toEqual(["a.tsx: // seen by the reader"]);
  });

  it("stands in no component", () => {
    expect(Object.keys(SOURCES).length).toBeGreaterThan(100);
    expect(printedComments(SOURCES)).toEqual([]);
  });
});

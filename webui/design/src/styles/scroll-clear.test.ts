// What Tab reaches stops above everything that stands at the foot of a page, whichever of it is there.
import { expect, it } from "vitest";
// @ts-expect-error -- this project types no Node module; vitest runs in Node, and a CSS import reads empty here.
import { readFileSync } from "node:fs";

const css: string = readFileSync(new URL("./base.css", import.meta.url), "utf8");

it.each(["--tm-bottom-bar-h", "--tm-strip-h", "--tm-save-bar-h", "--tm-notice-h"])("leaves the room of %s", (height) => {
  const room = /\.port \{\s*scroll-padding-bottom: calc\(([^;]*)\);/.exec(css)![1];
  expect(room).toContain(`var(${height}, 0px)`);
});

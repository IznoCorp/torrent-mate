// WHAT THE APP BUILD LEAVES OUT, AND THE CHECK THAT IT DID.
//
// `vite build --mode app` is the build that ships: it carries no mock layer. Every
// other build — `npm run build`, the design host's `--mode design-host`, the unit
// suite — keeps it. Vite's own default build mode is already named `production`,
// which is why the shipped build has a name of its own.
//
// Pure functions, read by two callers: `vite.config.mjs` (the module guard) and this
// file's own command line, which reads a built `dist/` and fails on any leak. The
// suite proves both.
import { readdirSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

// THE NEEDLE, a pattern only the mock layer writes. It has to miss the app's own
// code, or the check would refuse the app itself.
export const LEAKS = [{ needle: /no mock route/, what: "the mock layer's fetch seam" }];

// The source directory that may not reach an app chunk. Read on the module ids the
// bundler reports, so a module that leaks without carrying any needle is still refused.
const LEFT_OUT_MODULE = /\/src\/mocks\//;

/**
 * The leaks found in a set of built files.
 *
 * Args:
 *     files: `{ name, text }` for every file of the built bundle.
 *
 * Returns:
 *     One `{ file, needle, what }` per needle found in a file; empty when the
 *     bundle is clean.
 */
export function findLeaks(files) {
  const found = [];
  for (const { name, text } of files) {
    for (const { needle, what } of LEAKS) {
      if (needle.test(text)) found.push({ file: name, needle: needle.source, what });
    }
  }
  return found;
}

/**
 * Whether a module belongs to the mock layer.
 *
 * Args:
 *     id: A module id, as the bundler names it.
 *
 * Returns:
 *     True for a module under `src/mocks/`.
 */
export function isLeftOut(id) {
  return LEFT_OUT_MODULE.test(id);
}

/**
 * The left-out modules a chunk still renders.
 *
 * A chunk lists every module it met, dropped ones included, so a module counts
 * only when it renders at least one byte.
 *
 * Args:
 *     modules: A chunk's `modules` record, id to `{ renderedLength }`.
 *
 * Returns:
 *     The ids of the left-out modules that render code.
 */
export function leftOutModules(modules) {
  return Object.entries(modules)
    .filter(([id, { renderedLength }]) => renderedLength > 0 && isLeftOut(id))
    .map(([id]) => id);
}

/**
 * Text files under one directory, as the leak check reads them.
 *
 * Args:
 *     root: The directory the names are relative to.
 *     names: The files to read.
 *
 * Returns:
 *     `{ name, text }` per file.
 */
export function readSources(root, names) {
  return names.map((name) => ({ name, text: readFileSync(resolve(root, name), "utf8") }));
}

/**
 * Every text file of a built `dist/` worth reading: the document, the worker
 * and the bundles.
 *
 * Args:
 *     dist: The build's output directory.
 *
 * Returns:
 *     `{ name, text }` per file.
 */
export function readBuilt(dist) {
  const bundles = readdirSync(resolve(dist, "vite"))
    .filter((name) => name.endsWith(".js") || name.endsWith(".css"))
    .map((name) => `vite/${name}`);
  return readSources(dist, ["index.html", "sw.js", ...bundles]);
}

// THE COMMAND LINE: `node app-bundle.mjs [dist]`, exit 1 on any leak.
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const dist = resolve(process.argv[2] ?? "dist");
  const leaks = findLeaks(readBuilt(dist));
  if (leaks.length > 0) {
    for (const { file, needle, what } of leaks) {
      console.error(`app-bundle: ${file} carries ${what} (/${needle}/)`);
    }
    console.error(`app-bundle: ${leaks.length} leak(s) — build with \`npm run build:app\``);
    process.exit(1);
  }
  console.log(`app-bundle: ${dist} carries no mock`);
}

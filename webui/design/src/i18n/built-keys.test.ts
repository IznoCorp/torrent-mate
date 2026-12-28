// Every sentence whose key the code builds at run time is in the catalogue.
//
// A key written whole is found by a search; one built from a prefix and a word is not, so a sentence looked unused,
// was deleted, and « Relancer » showed `verbs.journey.requeueAsked` to the operator (2026-12-28).
//
// WHAT IT READS. The helpers a file defines over a prefix (`const say = (key) => i18next.t(`verbs.journey.${key}`)`),
// and every word they are called with: written whole, chosen between two, or made of a variable and an ending
// (`say(verb + "Held")`). For the last, the words sharing the ending are read off the catalogue, and each must have
// every ending its helper is called with. A word that is a variable alone is not read here.
import { describe, expect, it } from "vitest";
import catalogue from "./fr.json";

const SOURCES = import.meta.glob("../**/*.{ts,tsx}", { query: "?raw", import: "default", eager: true }) as Record<string, string>;

/** A helper over a prefix: its name, then its prefix. */
const HELPER = /const (\w+) = (?:useCallback\()?\((\w+)[^\n]*=>\s*(?:i18next\.)?t\(`([\w.]+)\.\$\{\2\}`/g;
/** What i18next appends to a key it counts with. */
const PLURALS = ["", "_zero", "_one", "_many", "_other"];

/** What stands at a dotted key: a sentence, a branch, or nothing. */
function at(key: string): unknown {
  return key.split(".").reduce<unknown>((branch, name) => (branch as Record<string, unknown> | undefined)?.[name], catalogue);
}

/** Whether a sentence stands at a key, counted or not. */
const written = (key: string): boolean => PLURALS.some((plural) => typeof at(key + plural) === "string");

/** The keys a source builds and the catalogue does not hold. */
function missingIn(source: string): string[] {
  const prefixes = new Map<string, string[]>();
  for (const [, name, , prefix] of source.matchAll(HELPER)) prefixes.set(name, [...(prefixes.get(name) ?? []), prefix]);
  return [...prefixes].flatMap(([name, over]) => {
    // TWO HELPERS OF ONE NAME in one file, each over its own prefix: a word is held where either holds it.
    const lacks = (word: string) => (over.some((prefix) => written(`${prefix}.${word}`)) ? [] : [`${over[0]}.${word}`]);
    const call = `\\b${name}\\(`;
    const whole = [...source.matchAll(new RegExp(`${call}"([\\w.]+)"`, "g"))].map(([, word]) => word);
    const chosen = [...source.matchAll(new RegExp(`${call}[^"()\`]*\\? "([\\w.]+)" : "([\\w.]+)"`, "g"))]
      .flatMap(([, one, other]) => [one, other]);
    const endings = [...new Set([...source.matchAll(new RegExp(`${call}[\\w.]+ \\+ "(\\w+)"`, "g"))].map(([, ending]) => ending))];
    const beginnings = new Set(over.flatMap((prefix) => Object.keys((at(prefix) as object | undefined) ?? {}))
      .flatMap((word) => endings.filter((ending) => word.endsWith(ending)).map((ending) => word.slice(0, -ending.length))));
    const composed = [...beginnings].flatMap((beginning) => endings.map((ending) => beginning + ending));
    return [...whole, ...chosen, ...composed].flatMap(lacks);
  });
}

describe("a sentence whose key is built at run time", () => {
  it("is in the catalogue, wherever a file builds one", () => {
    const missing = Object.entries(SOURCES).filter(([path]) => !path.includes(".test."))
      .flatMap(([path, source]) => missingIn(source).map((key) => `${path}: ${key}`));

    expect(missing).toEqual([]);
  });

  it.each([
    ["written whole", 'say("requeueHeld"); say("gone")', ["verbs.journey.gone"]],
    ["chosen between two", 'say(late ? "requeueHeld" : "gone")', ["verbs.journey.gone"]],
    ["made of a variable and an ending", 'say(verb + "Held"); say(verb + "Gone")', ["verbs.journey.requeueGone", "verbs.journey.yearGone", "verbs.journey.rescrapeGone"]],
  ])("is reported when it is not there: %s", (_how, calls, missing) => {
    const source = `const say = (key: string) => i18next.t(\`verbs.journey.\${key}\`);\n${calls}`;

    expect(missingIn(source)).toEqual(missing);
  });
});

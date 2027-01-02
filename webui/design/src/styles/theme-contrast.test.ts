// In the dark theme, the muted word reads at 4.5:1 on a tinted chip's ground.
//
// WHAT MAKES THIS NON-VACUOUS. The tokens are read from `theme.css` itself and mixed as the chip mixes them (a fifth
// of the tone over the card). A media sheet's fact value paints its chip's word muted, whatever the chip's tone: on
// the success and warning grounds it read 4.46 and 4.22.
import { describe, expect, it } from "vitest";
import { accountBody, sessionRow } from "../features/account/variants";
import { connectionNotice } from "../ui/variants/layout";
import { tilePoster, tileTitle } from "../ui/variants/tile";
// @ts-expect-error -- this project types no Node module; vitest runs in Node, and a CSS import reads empty here.
import { readFileSync } from "node:fs";

const css: string = readFileSync(new URL("./theme.css", import.meta.url), "utf8");
const dark = css.slice(0, css.indexOf(':root[data-theme="light"] {'));
const light = css.slice(css.indexOf(':root[data-theme="light"] {'));

/** A token of one theme, the dark one unless told, as linear sRGB. */
function token(name: string, theme: string = dark): number[] {
  const [L, C, H] = new RegExp(`--color-${name}: oklch\\(([\\d.]+) ([\\d.]+) ([\\d.]+)\\)`).exec(theme)!.slice(1).map(Number);
  const a = C * Math.cos((H * Math.PI) / 180);
  const b = C * Math.sin((H * Math.PI) / 180);
  const [l, m, s] = [L + 0.3963377774 * a + 0.2158037573 * b, L - 0.1055613458 * a - 0.0638541728 * b, L - 0.0894841775 * a - 1.291485548 * b].map((v) => v ** 3);
  return [
    4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
    -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.6996226760 * s,
  ].map((v) => Math.min(1, Math.max(0, v)));
}

const encoded = (v: number) => (v <= 0.0031308 ? 12.92 * v : 1.055 * v ** (1 / 2.4) - 0.055);
const linear = (v: number) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
const luminance = (rgb: number[]) => 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2];

describe("the dark theme's muted word on a chip", () => {
  it.each(["success", "warning", "danger", "info", "waiting", "upcoming"])("reads at 4.5:1 on the %s ground", (tone) => {
    // The browser mixes the two in their encoded values.
    const ground = token(tone).map((v, at) => linear(0.2 * encoded(v) + 0.8 * encoded(token("card")[at])));

    const contrast = (luminance(token("muted-foreground")) + 0.05) / (luminance(ground) + 0.05);

    expect(contrast).toBeGreaterThanOrEqual(4.5);
  });
});

describe("the light theme's words", () => {
  const contrast = (word: string, ground: string) =>
    (luminance(token(ground, light)) + 0.05) / (luminance(token(word, light)) + 0.05);

  it("reads the muted word at 4.5:1 on the muted ground, where a neutral chip writes it", () => {
    expect(contrast("muted-foreground", "muted")).toBeGreaterThanOrEqual(4.5);
  });

  it.each(["primary", "success", "warning", "danger", "info", "waiting", "upcoming"])(
    "reads the %s word at 4.5:1 on a card", (tone) => {
      expect(contrast(`${tone}-text`, "card")).toBeGreaterThanOrEqual(4.5);
    });
});

describe("the notice of a lost connection", () => {
  it.each([["dark", dark], ["light", light]])("reads at 4.5:1 on its tint in the %s theme", (_, theme) => {
    const ground = token("danger", theme).map((v, at) =>
      linear(0.12 * encoded(v) + 0.88 * encoded(token("background", theme)[at])));
    const [word, under] = [luminance(token("danger-text", theme)), luminance(ground)];
    expect((Math.max(word, under) + 0.05) / (Math.min(word, under) + 0.05)).toBeGreaterThanOrEqual(4.5);
    expect(connectionNotice({ condition: "lost" })).toMatch(/text-danger-text(?![\w-])/);
  });
});

const between = (word: number[], under: number[]) =>
  (Math.max(luminance(word), luminance(under)) + 0.05) / (Math.min(luminance(word), luminance(under)) + 0.05);
/** `part` of a tone over a ground, as the browser mixes them. */
const tint = (tone: number[], part: number, under: number[]) =>
  tone.map((v, at) => linear(part * encoded(v) + (1 - part) * encoded(under[at])));

describe.each([["dark", dark], ["light", light]])("in the %s theme", (_, theme) => {
  // A tone whose text is the mark itself is declared so, by reference.
  const word = (tone: string) => token(theme.includes(`--color-${tone}-text: var(`) ? tone : `${tone}-text`, theme);

  it.each(["success", "warning", "danger", "info", "waiting", "upcoming"])("the %s word reads at 4.5:1 on its own chip", (tone) => {
    expect(between(word(tone), tint(token(tone, theme), 0.2, token("card", theme)))).toBeGreaterThanOrEqual(4.5);
  });

  it("the title written where a poster is missing reads at 4.5:1 halfway up its ground", () => {
    expect(between(token("poster-word", theme), tint(token("primary", theme), 0.25, token("card", theme)))).toBeGreaterThanOrEqual(4.5);
  });
});

/* A DIMMED WORD IS A COLOUR NOBODY CHOSE: what is set back takes the muted word's tone, and a picture alone is dimmed. */
describe("what is set back", () => {
  it.each([
    ["a paused follow's title", tileTitle({ muted: true })],
    ["a paused follow's poster, where its title is written when it is missing", tilePoster({ muted: true })],
    ["a cut account", accountBody({ cut: true })],
    ["a session being ended", sessionRow({ state: "ending" })],
    ["a session whose end is kept", sessionRow({ state: "held" })],
  ])("never dims a word: %s", (_, classes) => {
    expect(classes.split(" ").filter((one) => one.includes("opacity-") && !one.startsWith("[&>img]:"))).toEqual([]);
  });

  it("writes a missing poster's title at 4.5:1 on the muted ground of a paused follow", () => {
    for (const theme of [dark, light])
      expect(between(token("poster-word", theme), token("muted", theme))).toBeGreaterThanOrEqual(4.5);
  });
});

/* A SIGNAL IS NOT AN INK. The mark's amber, green and orange are made for a dot or a fill: as words on white they read
 * 2.2 to 3.7. Words take the tone's own text token; an icon keeps the mark.
 */
describe("the variants", () => {
  const sources = import.meta.glob<string>(["../**/*.ts", "!../**/*.test.ts"], { query: "?raw", import: "default", eager: true });

  it("never write words in a mark's colour", () => {
    expect(Object.keys(sources).length).toBeGreaterThan(100);
    const found = Object.entries(sources).flatMap(([file, text]) =>
      (text.match(/(?<![\w-])(?:\[&[^\s"`]*\]:)?text-(?:primary|success|warning)(?![\w-])/g) ?? [])
        .filter((one) => !one.startsWith("[&_svg]")).map((one) => `${file}: ${one}`));
    expect(found).toEqual([]);
  });
});

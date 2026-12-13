// The frame's way out and back is static markup: no component redraws it, so it follows the
// language only by naming its words (`data-words`, read by `wordMarkup`).
import { describe, expect, it } from "vitest";
import documentSource from "../../index.html?raw";
import EN from "./en.json";
import FR from "./fr.json";

type Words = Record<string, unknown>;

const read = (words: Words, key: string): unknown =>
  key.split(".").reduce<unknown>((node, part) => (node as Words | undefined)?.[part], words);

describe("the frame switch", () => {
  it.each(["desktop-switch__leave", "desktop-switch__enter"])("words %s in both languages", (part) => {
    const span = new RegExp(`<span class="${part}"([^>]*)>([^<]*)</span>`).exec(documentSource);
    const key = /data-words="([^"]+)"/.exec(span?.[1] ?? "")?.[1] ?? "";
    expect(read(FR, key)).toBe(span?.[2]);
    expect(typeof read(EN, key)).toBe("string");
    expect(read(EN, key)).not.toBe(span?.[2]);
  });
});

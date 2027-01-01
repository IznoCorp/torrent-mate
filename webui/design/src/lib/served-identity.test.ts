// A document no server stamped: the menu says the version is not known, and names no host nobody is looking at.
import { describe, expect, it } from "vitest";
import i18next from "../i18n";
import { servedIdentityLines } from "./served-identity";

describe("the version block of a document nobody stamped", () => {
  it.each(["fr", "en"])("says so plainly, with no word about the design host (%s)", async (language) => {
    await i18next.changeLanguage(language);
    const lines = servedIdentityLines();
    await i18next.changeLanguage("fr");
    expect(lines.known).toBe(false);
    expect(`${lines.primary} ${lines.secondary}`).not.toMatch(/design|maquette/i);
    expect(lines.primary).toMatch(/version/i);
  });
});

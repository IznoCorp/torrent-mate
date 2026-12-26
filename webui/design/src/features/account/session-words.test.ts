// « Votre session » says where the session lives without contradicting itself.
//
// WHAT MAKES THIS NON-VACUOUS. Under « Où elle vit — sur le serveur » the page read « la session EST le cookie ;
// […] l'écran ne fait que refléter ce qui a déjà eu lieu » (preprod reading, 2026-12-26): the opposite of the line
// above it, and a developer's note. A v1 session is a row the server holds; the browser keeps a cookie naming it.
import { describe, expect, it } from "vitest";
import en from "../../i18n/en.json";
import fr from "../../i18n/fr.json";

describe("where the session lives", () => {
  it("is said on the server, and the cookie only names it", () => {
    expect(fr.screens.accountPage.whereValue).toBe("sur le serveur"); // french-ok: the value the page draws
    expect(fr.screens.accountPage.whereSub).not.toMatch(/EST le cookie|refléter/);
    expect(fr.screens.accountPage.whereSub).toMatch(/cookie qui la désigne/);
    expect(en.screens.accountPage.whereSub).not.toMatch(/IS the cookie|reflects/);
  });
});

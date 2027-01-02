// A command that rewrites texts says so: it is gated as a deleting one (its trial first), and never said to delete.
//
// WHAT MAKES THIS NON-VACUOUS. The same producer and the same confirmation are driven over a command that deletes,
// which keeps every one of its words.
import { describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import { producerFor } from "../../ui/panel/contract";
import type { DialogDescriptor } from "../../ui/dialog/contract";
import "./panel-action";
import { confirmRun } from "./panel-run-for-real";
import { deletingIn } from "./rewrites";

await i18next.changeLanguage("fr");

const opened = vi.hoisted(() => [] as unknown[]);
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  dialog: { open: (descriptor: unknown) => void opened.push(descriptor), close: () => undefined },
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({ forbidden: [], holds: () => true }),
}));
vi.mock("../../lib/store-access", () => ({ store: { read: () => ({ state: {} }) }, useUiState: () => ({}) }));

const command = (id: string) => ({ id, group: "fix" as const, risk: "destructive" as const, long: true, dryRun: true, unavailable: null });

/** Every word of one command's panel, and of the confirmation of its real run. */
function wordsOf(id: string): { panel: string; confirmation: string } {
  const panel = producerFor("action")!(id, { held: () => [command(id)] } as never)!;
  confirmRun("Titre", "10 h 00", id, () => undefined);
  const confirmation = opened.at(-1) as DialogDescriptor;
  return {
    panel: JSON.stringify([panel.puce, panel.blocs]),
    confirmation: JSON.stringify(confirmation.body),
  };
}

describe("a command that rewrites texts", () => {
  it.each(["fr", "en"])("says so in %s, on its panel and before its real run, and never that it deletes", async (language) => {
    await i18next.changeLanguage(language);
    const { panel, confirmation } = wordsOf("library-fix-nfo-language");
    expect(panel).toContain(i18next.t("panels.risks.rewrite"));
    expect(panel).toContain(i18next.t("panels.maintenance.rewriteEmphasis"));
    for (const words of [panel, confirmation]) {
      // THE LABEL AS A VALUE OF ITS OWN: the note says « deletes nothing », which is true.
      expect(words).not.toContain(JSON.stringify(i18next.t("panels.risks.destructive")));
      expect(words).not.toContain(i18next.t("panels.maintenance.destructiveEmphasis"));
      expect(words).not.toContain(i18next.t("panels.maintenance.destructiveNote"));
      expect(words).not.toContain(i18next.t("panels.maintenance.real.confirmWarning"));
    }
    expect(confirmation).toContain(i18next.t("panels.maintenance.real.confirmRewrite"));
    // THE TRIAL STAYS FORCED.
    expect(panel).toContain(i18next.t("panels.maintenance.dryRunFirst"));
    expect(panel).toContain("runForReal");
    await i18next.changeLanguage("fr");
  });

  it("leaves a deleting command its words", () => {
    const { panel, confirmation } = wordsOf("library-clean");
    expect(panel).toContain(i18next.t("panels.risks.destructive"));
    expect(panel).toContain(i18next.t("panels.maintenance.destructiveEmphasis"));
    expect(confirmation).toContain(i18next.t("panels.maintenance.real.confirmWarning"));
  });

  it("is not counted among those a topic says delete", () => {
    expect(deletingIn([command("library-clean"), command("library-fix-nfo-language")])).toBe(1);
  });
});

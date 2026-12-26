// A command that cannot run now says why, where its button is, and offers no run (K8-G4).
//
// THE COMMAND'S RAW ID IS NOT DRAWN ON ITS PANEL (row 762): its title and its description say what it is.
//
// WHAT MAKES THIS NON-VACUOUS. The producer is driven over the two codes the contract allows
// and over a command that can run: the sentence and the disabled button must appear for the
// first two and for neither of the third.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import { PanelContent } from "../../ui/panel";
import { producerFor } from "../../ui/panel/contract";
import "./panel-action";

await i18next.changeLanguage("fr");

const rights = vi.hoisted(() => ({ withheld: null as string | null }));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({ forbidden: [], holds: (right: string) => right !== rights.withheld }),
}));
vi.mock("../../lib/store-access", () => ({ store: { read: () => ({ state: {} }) }, useUiState: () => ({}) }));
vi.mock("../../lib/engine-drawing", () => ({ posterArtwork: () => null, useEngineDrawing: () => ({ icons: {} }) }));

type Block = { type: string; text?: unknown[]; actions?: ({ desactive?: boolean; target?: unknown } | null)[] };

/** The blocks of one command's panel. */
function blocksOf(unavailable: { code: string } | null): Block[] {
  const action = { id: "library-gc", group: "fix", risk: "write", long: true, dryRun: true, unavailable };
  const panel = producerFor("action")!("library-gc", { held: () => [action] } as never);
  return (panel!.blocs as (Block | null)[]).filter((block): block is Block => block !== null);
}

const noteOf = (blocks: Block[]) => blocks.filter((block) => block.type === "note").flatMap((block) => block.text ?? []);
const runOf = (blocks: Block[]) => blocks.find((block) => block.type === "actions")!.actions![0]!;

describe("a command that cannot run now", () => {
  it.each(["maintenance.duplicate", "instance.forbidden_write"])("%s: says why and disables the run", (code) => {
    const blocks = blocksOf({ code });
    expect(noteOf(blocks)).toContain(i18next.t(`screens.maintenance.unavailable.${code}`));
    // IT SAYS WHY IT CANNOT RUN NOW, never what a press answered: nothing was pressed.
    expect(noteOf(blocks)).not.toContain(i18next.t(`refusals.${code}`));
    expect(runOf(blocks).desactive).toBe(true);
    expect(runOf(blocks).target).toBeUndefined();
  });

  it("leaves a command that can run its button", () => {
    const blocks = blocksOf(null);
    expect(noteOf(blocks)).toEqual([]);
    expect(runOf(blocks).desactive).toBeUndefined();
    expect(runOf(blocks).target).toBeDefined();
  });
});

// An account that sees Maintenance and may run nothing was told that what the command did would show below, over an
// empty place, in a panel with no button.
describe("an account that may not run a command", () => {
  it("is offered neither a run nor the place of its outcome; one that may is offered both", () => {
    const types = () => blocksOf(null).map((block) => block.type);
    expect(types()).toEqual(expect.arrayContaining(["actions", "commandOutcome"]));
    rights.withheld = "pipeline.control";
    try {
      expect(types()).toEqual(["faits"]);
    } finally {
      rights.withheld = null;
    }
  });
});

describe("a command's id", () => {
  it("is not drawn under the panel's title, neither as an identifier nor as a subtitle", () => {
    const action = { id: "library-gc", group: "fix", risk: "write", long: true, dryRun: true, unavailable: null };
    const panel = producerFor("action")!("library-gc", { held: () => [action] } as never)!;
    expect(panel.identifier).toBeUndefined();
    expect(panel.subtitle).toBeUndefined();
    const html = renderToStaticMarkup(createElement(PanelContent, { descriptor: { ...panel, blocs: [] } }));
    expect(html).not.toContain("sheet/identifier");
    expect(html).not.toContain(">library-gc<");
    expect(html).toContain(i18next.t("screens.maintenance.actions.library-gc.title"));
  });
});

// E1 (dev audit 2): a writing command that offers a dry run could never run for real — the
// page's switch was true and written nowhere, and only the deleting commands got a real run.
describe("a writing command that offers a dry run", () => {
  /** The panel's run buttons, as `{ text, dryRun }`, over one command. */
  function buttonsOf(risk: string, dryRun: boolean) {
    const action = { id: "library-index", group: "index", risk, long: true, dryRun, unavailable: null };
    const panel = producerFor("action")!("library-index", { held: () => [action] } as never)!;
    const actions = (panel.blocs as (Block | null)[]).find((block) => block?.type === "actions")!.actions!;
    return actions.map((button) => ({
      text: (button as unknown as { text: string }).text,
      dryRun: (button!.target as Record<string, string>)["dry-run"],
    }));
  }

  it("offers the dry run and the real run, each asking what its label says", () => {
    expect(buttonsOf("write", true)).toEqual([
      { text: i18next.t("panels.maintenance.runDry"), dryRun: "true" },
      { text: i18next.t("panels.maintenance.run"), dryRun: "false" },
    ]);
  });

  it("offers the real run alone when the command has no dry run", () => {
    expect(buttonsOf("write", false)).toEqual([{ text: i18next.t("panels.maintenance.run"), dryRun: "false" }]);
  });

  it("keeps a deleting command's real run behind its trial", () => {
    expect(buttonsOf("destructive", true)).toEqual([{ text: i18next.t("panels.maintenance.runDry"), dryRun: "true" }]);
  });
});

// Preprod reading of 2026-12-26: « Essai à blanc : inactif » stood beside a « Lancer à blanc » button on every
// writing command — the word said whether the trial is forced, and read as « no trial here ».
describe("the « Essai à blanc » fact", () => {
  /** What the fact says for one command. */
  function trialOf(risk: string, dryRun: boolean): string | undefined {
    const action = { id: "library-index", group: "index", risk, long: true, dryRun, unavailable: null };
    const panel = producerFor("action")!("library-index", { held: () => [action] } as never)!;
    const facts = (panel.blocs as ({ type: string; lignes?: { c: string; v: string }[] } | null)[])
      .find((block) => block?.type === "faits")!.lignes!;
    return facts.find((line) => line.c === i18next.t("panels.maintenance.dryRun"))?.v;
  }

  it("says a trial is available on a writing command that offers one, never « inactif »", () => {
    expect(trialOf("write", true)).toBe("disponible"); // french-ok: the rendered word
    expect(trialOf("write", true)).not.toBe(i18next.t("states.inactive"));
  });

  it("says a deleting command's trial comes first, and a command with none has none", () => {
    expect(trialOf("destructive", true)).toBe("obligatoire d'abord"); // french-ok: the rendered words
    expect(trialOf("write", false)).toBe(i18next.t("panels.maintenance.dryRunImpossible"));
  });
});

// « Réparer les fichiers orphelins » was tagged « supprime » and locked behind a trial while the interface serves
// none of its purge options: from here it re-attaches rows and deletes nothing. Its description and « Relier les
// fichiers orphelins »'s were nearly the same sentence.
describe("the two commands that re-attach orphan files", () => {
  it("says what distinguishes each, and the repair says it deletes nothing", async () => {
    const { default: ACTIONS } = await import("../../mocks/seeds/maintenance-actions.json");
    const repair = i18next.t("screens.maintenance.actions.library-fix-orphan-files.description");
    const relink = i18next.t("screens.maintenance.actions.library-relink.description");
    expect(repair).toContain("Ne supprime rien"); // french-ok: the rendered words
    expect(relink).toContain("chemin"); // french-ok: the rendered word
    expect(repair).not.toContain("chemin"); // french-ok: the rendered word
    expect(ACTIONS.find((action) => action.id === "library-fix-orphan-files")!.risk).toBe("write");
  });
});

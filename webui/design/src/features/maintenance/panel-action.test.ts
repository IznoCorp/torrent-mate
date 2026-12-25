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

vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({ forbidden: [], holds: () => true }),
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

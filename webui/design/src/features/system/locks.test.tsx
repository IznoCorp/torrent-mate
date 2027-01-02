// The locks block says what it does not know: a count still running, and a read that failed.
//
// WHAT MAKES THIS NON-VACUOUS. The badge sends to Maintenance when the locks cannot be read, and counts nothing while
// the leftovers are counted: the block is where both are said. A failed read drew the skeleton of one still out.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { diskName } from "../../lib/reasons";
import { LocksBlock } from "./locks";

const reads = vi.hoisted(() => ({ value: {} as { data?: unknown; isError: boolean } }));
vi.mock("./locks-queries", () => ({ useLocks: () => reads.value }));

/** The block's text over an answer. */
function textOf(value: { data?: unknown; isError: boolean }): string {
  reads.value = value;
  return renderToStaticMarkup(createElement(LocksBlock)).replace(/<[^>]*>/g, " ").replace(/&#x27;/g, "'");
}

beforeEach(async () => { await i18next.changeLanguage("fr"); });

describe("the locks block", () => {
  it("says the leftovers are being counted, never that there are none", () => {
    const text = textOf({ isError: false, data: {
      pipelineLock: { held: false, stale: false }, sentinels: {}, sweep: { status: "pending", ageS: null, orphans: [] },
    } });
    expect(text).toContain(i18next.t("screens.system.orphansCounting"));
    expect(text).not.toContain(i18next.t("screens.system.orphansNone"));
  });

  it("says every deletion is refused and what is missing, and that they are possible otherwise", () => {
    const locks = { pipelineLock: { held: false, stale: false }, sentinels: {}, sweep: { status: "ready", ageS: 1, orphans: [] } };
    const away = textOf({ isError: false, data: {
      ...locks, deletionsHeld: { cause: "disk_away", disk: "disk_2", owed: null, present: null },
    } });
    expect(away).toContain(i18next.t("screens.system.deletionsHeld"));
    expect(away).toContain(i18next.t("screens.system.deletionsHeldBy.disk_away", { disk: diskName("disk_2") }));
    const short = textOf({ isError: false, data: {
      ...locks, deletionsHeld: { cause: "client_short", disk: null, owed: 9, present: 2 },
    } });
    expect(short).toContain(i18next.t("screens.system.deletionsHeldBy.client_short", { owed: 9, present: 2 }));
    expect(textOf({ isError: false, data: { ...locks, deletionsHeld: null } }))
      .toContain(i18next.t("screens.system.deletionsPossible"));
  });

  it("says a read that failed could not be read, never that it is still out", () => {
    const text = textOf({ isError: true });
    expect(text).toContain(i18next.t("screens.system.unavailableLine.locks"));
    expect(text).not.toContain(i18next.t("surfaces.reading"));
  });
});

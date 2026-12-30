// The locks block says what it does not know: a count still running, and a read that failed.
//
// WHAT MAKES THIS NON-VACUOUS. The badge sends to Maintenance when the locks cannot be read, and counts nothing while
// the leftovers are counted: the block is where both are said. A failed read drew the skeleton of one still out.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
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

  it("says a read that failed could not be read, never that it is still out", () => {
    const text = textOf({ isError: true });
    expect(text).toContain(i18next.t("screens.system.unavailableLine.locks"));
    expect(text).not.toContain(i18next.t("surfaces.reading"));
  });
});

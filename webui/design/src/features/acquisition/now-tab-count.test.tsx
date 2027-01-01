// « En cours » counts the rows it draws, for the account that reads it.
//
// A member's badge said 1 or 2 where their list showed 3: the badge counted the account's own cards alone, and the list
// drew every card the account is served. One queue, two counts.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

const card = (title: string, requester: string | null) => ({
  title, kind: "movie", ids: {}, requesters: requester === null ? [] : [{ id: requester, name: requester }],
  ladder: [{ rung: "downloaded", state: "now" }],
});
const QUEUE = { takeable: [], blocked: [], arrivals: [], inFlight: [card("A", "member"), card("B", "admin"), card("C", null)] };

vi.mock("../../lib/queue", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/queue")>()),
  useAcquisitionQueue: () => ({ data: QUEUE }),
}));
vi.mock("./queries", () => ({ useTriggerOff: () => null }));
vi.mock("../../lib/store-access", () => ({ useUiState: () => ({ scen: "", acqTab: "now" }) }));
vi.mock("../../lib/engine-drawing", () => ({ useEngineDrawing: () => ({ icons: new Proxy({}, { get: () => "" }) }) }));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({
    known: true, id: "member", forbidden: [], holds: (right: string) => right !== "acquisition.pilot.any",
    holdsAny: () => true,
  }),
}));

const { AcquisitionTabs } = await import("./acquisition-tabs");

describe("the count of « En cours »", () => {
  it("is the number of cards its list draws for the account", async () => {
    await i18next.changeLanguage("fr");
    const html = renderToStaticMarkup(createElement(AcquisitionTabs));
    const now = html.slice(html.indexOf(i18next.t("screens.acquisition.tabNow")));

    expect(now.match(/data-part="segment\/count"[^>]*>(\d+)/)?.[1]).toBe("3");
  });
});

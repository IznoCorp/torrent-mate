// « ⋮ » is drawn for who has something behind it.
//
// A member opened it on « indisponible » and nothing else: neither the check's button nor its schedule was theirs.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it, vi } from "vitest";

const held = vi.hoisted(() => ({ rights: [] as string[] }));

vi.mock("../../lib/queue", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/queue")>()),
  useAcquisitionQueue: () => ({ data: undefined }),
}));
vi.mock("./queries", () => ({ useTriggerOff: () => null }));
vi.mock("../../lib/store-access", () => ({ useUiState: () => ({ scen: "", acqTab: "now" }) }));
vi.mock("../../lib/engine-drawing", () => ({ useEngineDrawing: () => ({ icons: new Proxy({}, { get: () => "" }) }) }));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({
    known: true, id: "member", forbidden: [], holds: (right: string) => held.rights.includes(right),
    holdsAny: (rights: string[]) => rights.some((right) => held.rights.includes(right)),
  }),
}));

const { AcquisitionTabs } = await import("./acquisition-tabs");

it.each([
  ["a member, who may neither check nor see the schedule", ["acquisition.request", "acquisition.follow"], false],
  ["who may check", ["pipeline.control"], true],
  ["who sees the schedule", ["system.view"], true],
])("%s", (_who, rights, drawn) => {
  held.rights = rights;
  expect(renderToStaticMarkup(createElement(AcquisitionTabs)).includes("data-more")).toBe(drawn);
});

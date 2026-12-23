// Système's « Tunnels en parallèle » row offers its setting's panel only where that panel can save.
//
// On an environment whose `local.json5` holds `pipeline.tunnels.max_parallel`, « Régler » opened a panel
// saying « Ce réglage se modifie à la main » — a control leading to nothing it could do (the rehearsal's
// screen reading, finding 6). A control is absent or it acts: the row then says the file, and is no door.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { Levers } from "./levers";

const KEY = "pipeline.tunnels.max_parallel";
const LOCKS = {
  pipelineLock: { held: false, ageS: null, stale: false, pid: null, holder: null, command: null, runUid: null },
  sentinels: { pause: false, pauseAgeS: null },
  sweep: { status: "ready", orphans: [] },
};
const PIPELINE = { state: "idle", watcherEnabled: true, watcherDown: false, watcherConfigured: true };

const served = vi.hoisted(() => ({ file: "pipeline" }));
vi.mock("@tanstack/react-query", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@tanstack/react-query")>()),
  useQuery: (options: { queryKey: readonly unknown[] }) => {
    const address = options.queryKey[0];
    const data = address === "/api/v1/maintenance/locks" ? LOCKS
      : address === "/api/v1/pipeline/status" ? PIPELINE
      : address === "/api/v1/config/schema"
        ? [{ id: "service", fileNames: ["pipeline"], files: [], settings: [{ file: served.file, key: KEY, type: "number", raw: 2 }] }]
        : undefined;
    return { data, isError: false, isPending: false, isFetching: false, error: null, refetch: vi.fn() };
  },
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ holds: () => true }),
}));
vi.mock("../../lib/store-access", () => ({ useUiState: () => ({ phase: "ready", scen: "" }), useStoreContent: () => 0 }));
vi.mock("./watch", () => ({ WatchBlock: () => null }));

/** The levers drawn over a bound the given file holds. */
async function levers(file: string): Promise<string> {
  served.file = file;
  await i18next.changeLanguage("fr");
  return renderToStaticMarkup(createElement(Levers));
}

describe("the bound on parallel tunnels, by the file that holds it", () => {
  it("is a door onto its setting's panel where a save writes that file", async () => {
    const html = await levers("pipeline");
    expect(html).toContain(`data-bound="pipeline:${KEY}"`);
    expect(html).toContain(i18next.t("screens.system.boundEdit"));
  });

  it("is no door where the local override holds it, and names the file", async () => {
    const html = await levers("local");
    expect(html).not.toContain("data-bound=");
    expect(html).not.toContain(`>${i18next.t("screens.system.boundEdit")}<`);
    expect(html).toContain(i18next.t("screens.system.boundByHand", { file: "local.json5" }));
    // The value is still said.
    expect(html).toContain('data-part="levers/bound-value"');
  });
});

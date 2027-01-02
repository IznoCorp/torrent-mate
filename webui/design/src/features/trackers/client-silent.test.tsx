// A client that does not answer gives an empty list, which is no list.
//
// WHAT MAKES THIS NON-VACUOUS. Read as one, it said « 0 » on the pill, a torrent gone from qBittorrent that may well be
// there, « no cross-seed running » over the ones running, and a removal asked then did nothing and said nothing.
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { producerFor, type PanelCache } from "../../ui/panel/contract";

const SILENT = { clientAvailable: false, clientOff: false, downloads: [], crossSeedQuota: {} };
const OWED = {
  infoHash: "aa", sourceTracker: "c411", title: "An Invented Film", addedAt: 1790812800, satisfiedAt: null, satisfiedBy: null,
  breachedAt: null, releasedAt: null, releasedBy: null, crossSeedOf: null, minimumRatio: 1, requiredRatio: 1,
  minimumSeedTimeSeconds: 3600, observedRatio: null, accumulatedSeedTimeSeconds: null, deadline: null, hitAndRunCount: null,
  dispatchedPath: null, breachCause: null, metEarlierAt: null, seedRule: "time_or_ratio", ruleShown: "same",
};
const held = vi.hoisted(() => ({ downloads: {} as unknown, owed: undefined as unknown, fresh: undefined as unknown, toasts: [] as string[], opened: [] as unknown[] }));

vi.mock("../../lib/store-access", () => ({ useUiState: () => ({}), store: { read: () => ({ state: {} }) } }));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  toast: { show: ({ message, standing }: { message: string; standing?: boolean }) => void (standing || held.toasts.push(message)) },
  dialog: { open: (one: unknown) => void held.opened.push(one), isOpen: () => false },
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  sharedQueryClient: {
    ensureQueryData: async ({ queryKey }: { queryKey: string[] }) =>
      queryKey[0].endsWith("/downloads") ? held.downloads : { items: [OWED] },
    fetchQuery: async () => {
      if (held.fresh === undefined) throw new TypeError("Failed to fetch");
      return held.fresh;
    },
  },
}));
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()), useDownloads: () => ({ data: held.downloads }),
}));

import { openSwitchConfirm } from "./cross-seed-verbs";
import "./panel-selector";
import "./panel-torrent";
import { openRemoveConfirm } from "./remove-verb";
import { TrackerSelector } from "./tracker-selector";

const cache = {
  held: (key: readonly unknown[]) => {
    const address = String(key[0]);
    if (address.endsWith("/downloads")) return held.downloads;
    if (address.endsWith("/obligations")) return held.owed;
    return address.endsWith("/trackers") ? [{ name: "c411", disabled: null }] : undefined;
  },
} as unknown as PanelCache;
const panel = (id: string, subject = "") => JSON.stringify(producerFor(id)?.(subject, cache));

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  Object.assign(held, { downloads: SILENT, fresh: SILENT, owed: { items: [OWED] }, toasts: [], opened: [] });
});

describe("a client that does not answer", () => {
  it("counts nothing on the pill nor in the choices, which still stand", () => {
    expect(renderToStaticMarkup(<TrackerSelector />)).not.toMatch(/>0</);
    expect(panel("trackers-selector")).toContain("C411");
    for (const id of ["trackers-selector", "obligation-selector"]) {
      expect(panel(id)).not.toContain("0 torrent");
      expect(panel(id)).toContain(i18next.t("screens.torrents.clientUnavailable"));
    }
  });

  it("does not say gone a torrent nobody could look for, and keeps what it owes", () => {
    const said = panel("torrent", "aa:c411");
    expect(said).not.toContain(i18next.t("screens.torrents.panel.gone"));
    expect(said).toContain(i18next.t("screens.torrents.clientUnavailable"));
    expect(said).toContain("An Invented Film");
    expect(panel("torrent", "bb:c411")).toContain(i18next.t("screens.torrents.clientUnavailableBody"));
  });

  it("waits for the obligation that carries the torrent's title, on its way still", () => {
    held.owed = undefined;
    expect(producerFor("torrent")?.("aa:c411", cache)).toBeNull();
  });

  it("lets the act go on when the client is back and the screen not told yet", async () => {
    held.fresh = { ...SILENT, clientAvailable: true };
    openSwitchConfirm("c411");
    await vi.waitFor(() => expect(held.opened).toHaveLength(1));
    expect(held.toasts).toEqual([]);
  });

  it("refuses it too when nothing could be asked afresh", async () => {
    held.fresh = undefined;
    openSwitchConfirm("c411");
    await vi.waitFor(() => expect(held.toasts).toEqual([i18next.t("screens.torrents.clientUnavailableAct")]));
  });

  it.each([
    ["a removal", () => openRemoveConfirm("aa", "c411")],
    ["a tracker's cross-seed switched off", () => openSwitchConfirm("c411")],
  ])("refuses %s with its reason, and opens no confirmation over what nobody knows", async (_act, ask) => {
    ask();
    await vi.waitFor(() => expect(held.toasts).toEqual([i18next.t("screens.torrents.clientUnavailableAct")]));
    expect(held.opened).toEqual([]);
  });
});

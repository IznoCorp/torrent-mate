// « Ouvrir le plafond de taille » lands on Réglages with that setting's panel open (played on dev, 2026-12-26).
//
// WHAT MAKES THIS NON-VACUOUS. The door carries the setting's key alone; the file it is written in is the catalogue's
// to say. One served in another file than the default is opened there, and one not served is said.
import { beforeEach, expect, it, vi } from "vitest";

const seen = vi.hoisted(() => ({ verbs: {} as Record<string, (value: string, element: HTMLElement) => unknown>, produced: [] as unknown[][], said: [] as string[], followed: [] as unknown[][], land: (_page: string, _dial?: string) => undefined as void }));
vi.mock("../../lib/shell-doors", () => ({
  fillLandingDoor: (land: typeof seen.land) => void (seen.land = land),
  followLink: (...link: unknown[]) => void seen.followed.push(link),
  panel: { produce: (...asked: unknown[]) => void seen.produced.push(asked) },
  toast: { show: ({ message }: { message: string }) => void seen.said.push(message) },
}));
vi.mock("../../lib/query-client", () => ({
  quietWhenCancelled: () => undefined,
  sharedQueryClient: { ensureQueryData: async () => [
    { id: "acquisition", settings: [{ file: "local", key: "acquire.max_release_size_gb", type: "number", raw: 15 }] },
  ] },
}));
vi.mock("../../lib/verbs", () => ({ registerVerb: (name: string, act: (typeof seen.verbs)[string]) => void (seen.verbs[name] = act) }));
vi.mock("./queries", () => ({ settingsQuery: { queryKey: ["settings"] } }));

import i18next from "../../i18n";
import "./landing";

beforeEach(() => {
  seen.produced = [];
  seen.said = [];
  seen.followed = [];
});

it("goes to the page with the key, by the verb", () => {
  seen.verbs["open-setting"]("acquire.max_release_size_gb", {} as HTMLElement);
  expect(seen.followed).toEqual([["cfg", "acquire.max_release_size_gb"]]);
});

it("opens the setting in the file that holds it, once landed", async () => {
  seen.land("cfg", "acquire.max_release_size_gb");
  await vi.waitFor(() => expect(seen.produced).toEqual([["setting", "local:acquire.max_release_size_gb"]]));
});

it("says so when this instance serves no such setting, and leaves the other pages' landings alone", async () => {
  seen.land("acq", "acquire.max_release_size_gb");
  seen.land("cfg", "acquire.unknown");
  await vi.waitFor(() => expect(seen.said).toEqual([i18next.t("screens.settings.settingNotServed")]));
  expect(seen.produced).toEqual([]);
});

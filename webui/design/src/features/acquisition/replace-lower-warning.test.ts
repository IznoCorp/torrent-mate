// « Remplacer » says a lower version may come where the film's own profile puts something else first.
//
// WHAT MAKES THIS NON-VACUOUS. The confirmation said « seule une version que votre classement note au-dessus » while a
// film told « 720p d'abord » had its 2160p replaced by a 720p; then it said so of a profile it had not read. What it
// showed is what it sends: the server lets a lower version pass under that preference, and no other.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { DialogDescriptor } from "../../ui/dialog/contract";
import type { SearchResult } from "./types";

const opened: DialogDescriptor[] = [];
const sent: unknown[][] = [];
vi.mock("../../lib/query-client", () => ({
  HELD: Symbol.for("test-held"),
  read: async () => [],
  send: async (...request: unknown[]) => void sent.push(request),
  sharedQueryClient: { invalidateQueries: async () => undefined },
}));
vi.mock("../../lib/store-access", () => ({ store: { touch: () => undefined } }));
vi.mock("../../lib/shell-doors", () => ({
  dialog: { open: (descriptor: DialogDescriptor) => opened.push(descriptor), close: () => undefined },
  toast: undefined, panel: undefined, icons: {},
}));

const { askBeforeReplace, replacementAsked } = await import("./replace-film");
const COPY = { quality: "2160p", folders: ["movies/Dune"], replacing: false, seedDuty: "none", seedOwedUntil: null, diskReadable: true };

/** A profile that changes the override alone. */
const over = (override: Record<string, unknown>) => ({ profile: { floor: null, subtitlesAccepted: false, override } });

/** The held film, as the search answers it. */
const film = (copy: Record<string, unknown>) =>
  ({ title: "Dune", kind: "movie", ids: { tmdb: 438631 }, owned: true, ownedCopy: { ...COPY, confirmable: false, ...copy } }) as unknown as SearchResult;

/** The confirmation's text. */
function asked(copy: Record<string, unknown>): string {
  opened.length = 0;
  askBeforeReplace(film(copy));
  return JSON.stringify(opened[0].body);
}

const say = (key: string, options = {}) => i18next.t(`verbs.replacement.${key}`, options) as string;

beforeEach(async () => {
  sent.length = 0;
  await i18next.changeLanguage("fr");
});

describe("the replacement of a film whose profile puts something first", () => {
  it("warns with the version held, before the tap, and promises nothing better", () => {
    const lower = asked(over({ prefers: { resolution: "720p" } }));
    expect(lower).toContain(say("mayLower.text", { held: "2160p" }));
    expect(lower).not.toContain(say("onlyBetter"));
    const plain = asked(over({}));
    expect(plain).not.toContain(say("mayLower.heading"));
    expect(plain).toContain(say("onlyBetter"));
  });

  it.each([[{ profile: null }], [{}], [{ profile: null, quality: null }]])("says the profile was not read, and does not claim a better version alone (%o)", (copy) => {
    const unread = asked(copy);
    expect(unread).toContain(say("profileUnread.text"));
    expect(unread).not.toContain(say("onlyBetter"));
  });

  it("shows the whole profile it confirms, sends that one, and nothing where nothing was read", async () => {
    const whole = { floor: "1080p", subtitlesAccepted: true, override: { sources: ["BluRay"], prefers: { codec: "x265" } } };
    for (const profile of [whole, over({}).profile, null]) {
      const body = asked({ profile });
      expect(body.includes(`"${say("profile")}"`)).toBe(profile === whole);
      if (profile === whole) expect(body).toContain("1080p ou mieux · VOSTFR acceptée · BluRay seulement · x265 d'abord"); // french-ok: the profile's words
      await (opened[0].actions?.[0] as { run: () => Promise<void> }).run();
    }
    expect(sent.map(([, , body]) => (body as { confirmed?: unknown }).confirmed)).toEqual([whole, over({}).profile, undefined]);
  });

  it("is offered again once its profile is no longer the one confirmed", () => {
    expect(replacementAsked(film({ replacing: true }))).toBe(true);
    expect(replacementAsked(film({ replacing: true, confirmable: true }))).toBe(false);
  });
});

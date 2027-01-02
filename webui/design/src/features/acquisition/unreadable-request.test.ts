// A request whose stored criteria cannot be read says it on its card and offers the one act that repairs it.
//
// WHAT MAKES THIS NON-VACUOUS. Before, such a request went back to the queue with a log line alone: its card said
// nothing and offered « Résoudre » over no folder. The sentences are written out, never read back from fr.json. // french-ok: the words on screen, quoted
import { beforeAll, describe, expect, it } from "vitest";
import i18next from "../../i18n";
import type { QueueCard } from "../../lib/engine-queue";
import { rightsOf } from "../../lib/rights";
import { mediumCardMarkup, type MediumCard } from "./card-markup";
import { followReasons } from "./follow-caption";
import { todoActs } from "./todo-acts";
import type { Follow } from "./types";

const SAID = "Réglages illisibles : rien n'est cherché. « Redemander » les remet à neuf.";
const plain = (html: string): string => html.replace(/<[^>]*>/g, " ").replace(/&#x27;/g, "'").replace(/\u00a0/g, " ").replace(/[ \n]+/g, " ");

const card = {
  title: "Glass Harbour", kind: "movie", ids: { tmdb: 9001 }, poster: null, journeyId: null, mediaId: null,
  acquisitionId: "7", requesters: [{ id: "me", name: "Me", via: "follow" }], criteriaUnreadable: true,
  ladder: [{ rung: "requested", state: "done", at: 1 }, { rung: "searched", state: "waiting", at: null }],
} as unknown as QueueCard;

const account = (kind: "admin" | "ordinary") => ({
  id: "me", name: "Me", email: "me@example.invalid", avatar: "", signInKind: "plex", language: "fr", forbiddenWrites: [],
  role: { id: "r", name: "r", kind, rights: [], bypassesRights: kind === "admin" },
}) as never;

const rights = rightsOf(account("admin"));

beforeAll(async () => {
  await i18next.changeLanguage("fr");
});

describe("a request whose criteria cannot be read", () => {
  it("says it on its card, in plain words", () => {
    expect(plain(mediumCardMarkup(card as unknown as MediumCard))).toContain(SAID);
  });

  it("does not say it is being searched", () => {
    expect(plain(mediumCardMarkup(card as unknown as MediumCard))).toContain("à redemander");
    expect(plain(mediumCardMarkup(card as unknown as MediumCard))).not.toContain("recherche sur les trackers");
  });

  it("offers to ask again, on its follow's key, and no identity to pick", () => {
    const [act, ...others] = todoActs(card, rights);

    expect(others).toEqual([]);
    expect(act.label).toBe("Redemander");
    expect(act.attributes).toMatchObject({ "data-search-again": "Glass Harbour", "data-follow-key": "tmdb:9001" });
  });

  it("offers nothing to who may not search", () => {
    expect(todoActs(card, rightsOf(account("ordinary")))).toEqual([]);
  });

  it("is said by its follow's row alone, with no next search", () => {
    const follow = { title: "Glass Harbour", kind: "movie", status: "pending", criteriaUnreadable: true } as unknown as Follow;

    expect(followReasons(follow, "2027-01-03T10:00:00Z").map(plain)).toEqual([SAID]);
  });
});

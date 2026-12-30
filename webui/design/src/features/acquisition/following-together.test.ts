// One follow, several followers: a title another account follows is followed too, from every place that offers a follow.
//
// WHAT MAKES THIS NON-VACUOUS. The account is an Admin who reads everybody's follows and follows nothing of Laura's; the
// same follow is then read as Laura, who shares it with him. The panel, the search result and the suggestion were
// drawn « already followed » for him, and he was offered a pause of his own on a follow that was not his.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { Schemas } from "../../lib/contract-schemas";
import { rightsOf, type Right } from "../../lib/rights";
import type { Follow, SearchResult } from "./types";

const state = vi.hoisted(() => ({ rights: undefined as unknown, follows: [] as unknown[] }));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()), heldRights: () => state.rights,
}));
vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }), panel: undefined, toast: undefined, bridge: {}, redraw: () => undefined,
}));

const { offeredPauses, pauseAct } = await import("./follow-pause");
const { actOffered } = await import("./act-rights");
const { isFollowed, othersFollow, resultCard } = await import("./result-card");
const { followedByOthersOnly } = await import("./followed-already");
const { joinAct, joinNote } = await import("./join-follow");
const { pauseComesTo, pauseOffer } = await import("./acquisition-settings");
const { ownPauseWords } = await import("../../lib/co-followers");

const IZNO = { id: "account-admin", name: "Camille" };
const LAURA = { id: "account-member", name: "Laura" };
const MEMBER: Right[] = ["acquisition.request", "acquisition.follow", "acquisition.pilot.own", "acquisition.pause.own"];

/** The rights of an account: the Admin's, or a member's. */
const as = (who: { id: string; name: string }, rights: Right[] | null) => rightsOf({
  ...who, email: "a@example.invalid", avatar: "", signInKind: "plex", language: "fr", forbiddenWrites: [],
  role: { id: "r", name: "r", kind: rights === null ? "admin" : "ordinary", rights: rights ?? [] },
} as Schemas["Account"]);

/** The follow, held by these accounts, kept going by those. */
const heldBy = (requesters: typeof LAURA[], keptGoingBy: typeof LAURA[] = [], more: Partial<Follow> = {}) => ({
  title: "The Invented Kitchen", kind: "show", status: "to_grab", ids: { tvdb: 9001 }, requesters,
  ...(keptGoingBy.length === 0 ? {} : { keptGoingBy }), ownPaused: false, paused: false, ...more,
}) as Follow;

const RESULT = { title: "The Invented Kitchen", kind: "show", year: 2022, overview: "", owned: false, followed: false,
  ids: { tvdb: 9001 }, poster: null } as unknown as SearchResult;
const say = (key: string, values?: Record<string, unknown>) => i18next.t(key, values ?? {});

describe("a title others follow and the account does not", () => {
  beforeEach(() => { state.rights = as(IZNO, null); });

  it.each([["the Admin", IZNO, null], ["a member who sees the others'", { id: "account-tom", name: "Tom" }, [...MEMBER, "acquisition.see.others"]]] as const)(
    "is said followed by them, and followed too from the search's answer, to %s", (_who, me, rights) => {
    state.rights = as(me, rights as Right[] | null);
    const follows = [heldBy([LAURA], [LAURA])];
    expect(isFollowed(RESULT, follows)).toBe(false);
    expect(othersFollow(RESULT, follows)).toBe("Laura");
    // IN THE LIST TO BROWSE AS IN AN IDENTIFIER'S ANSWER.
    for (const withAct of [false, true]) {
      const card = resultCard(RESULT, "0", follows, withAct);
      expect(card).toContain(say("screens.add.followedBy", { names: "Laura" }));
      expect(card).toContain(say("panels.follow.followToo"));
    }
  });

  it("carries the medium's own identity and kind in the act", () => {
    expect(joinAct(heldBy([LAURA]))?.target).toEqual({
      follow: "The Invented Kitchen", fkind: "show", "follow-ids": JSON.stringify({ tvdb: 9001 }),
    });
  });

  it("says that a follow its followers paused wakes, and that another one is not asked again", () => {
    expect(joinNote(heldBy([LAURA]), "Laura")).toContain(say("panels.follow.joinNote"));
    expect(joinNote(heldBy([LAURA], [], { status: "disabled" }), "Laura")).toContain(say("panels.follow.joinWakes"));
  });

  it("offers no pause of one's own and nothing to leave: the pause for everybody alone, so named", () => {
    const follow = heldBy([LAURA], [LAURA]);
    expect(offeredPauses(follow, as(IZNO, null)).map((act) => act.text)).toEqual([say("panels.follow.pauseSeriesForAll")]);
    expect(actOffered("remove", follow, as(IZNO, null))).toBe(false);
  });
});

describe("a follow the account shares", () => {
  it.each([["the Admin", IZNO, null, LAURA], ["the member", LAURA, MEMBER, IZNO]] as const)(
    "is %s's own, whoever joined whose", (_who, me, rights, other) => {
      state.rights = as(me, rights as Right[] | null);
      for (const order of [[me, other], [other, me]]) {
        const follows = [heldBy([...order], [other])];
        expect(isFollowed(RESULT, follows)).toBe(true);
        expect(followedByOthersOnly(follows, RESULT)).toBeNull();
        expect(resultCard(RESULT, "0", follows, true)).toContain(say("screens.add.alreadyFollowedWith", { names: other.name }));
      }
    });

  it("is paused for oneself first, saying that the other still follows; for all second, to who pilots everything", () => {
    const follow = heldBy([LAURA, IZNO], [LAURA]);
    const acts = offeredPauses(follow, as(IZNO, null));
    expect(acts.map((act) => act.text)).toEqual([say("panels.follow.pauseOwn"), say("panels.follow.pauseSeriesForAll")]);
    expect(acts[0].detail).toBe(say("panels.follow.goesOnShow", { count: 1, names: "Laura" }));
    expect(offeredPauses(heldBy([LAURA, IZNO], [IZNO]), as(LAURA, MEMBER)).map((act) => act.text)).toEqual([say("panels.follow.pauseOwn")]);
  });

  it("tells the last one to pause that the searches stop", () => {
    const [own] = offeredPauses(heldBy([LAURA, IZNO]), as(LAURA, MEMBER));
    expect(own.detail).toBe(say("panels.follow.lastToPause"));
    expect(pauseComesTo(heldBy([LAURA, IZNO], [IZNO], { kind: "movie" }))).toBe(say("panels.follow.goesOnFilm", { count: 1, names: "Camille" }));
  });

  it("is left by whoever follows it", () => {
    expect(actOffered("remove", heldBy([LAURA, IZNO]), as(LAURA, MEMBER))).toBe(true);
    expect(actOffered("remove", heldBy([LAURA, IZNO]), as(IZNO, null))).toBe(true);
  });
});

describe("a follow the account paused for itself", () => {
  const TOM = { id: "account-tom", name: "Tom" };

  it("says so and who it goes on for, and resumes", () => {
    const { act, note } = pauseOffer(heldBy([LAURA, IZNO, TOM], [IZNO, TOM], { ownPaused: true }), as(LAURA, MEMBER));
    expect(note).toBe(`${say("panels.follow.pausedOwn")} ${say("panels.follow.goesOnShow", { count: 2, names: "Camille et Tom" })}`);
    expect(act.text).toBe(say("panels.follow.resumeOwn"));
  });

  it("says nothing of it to the others, nor once everybody paused it", () => {
    expect(ownPauseWords(heldBy([LAURA, IZNO], [IZNO]), as(IZNO, null))).toBeNull();
    expect(ownPauseWords(heldBy([LAURA, IZNO], [], { ownPaused: true, paused: true, status: "disabled" }), as(LAURA, MEMBER))).toBeNull();
  });
});

describe("a follow of the account alone", () => {
  it("keeps its one pause, which names nobody else", () => {
    const rights = as(LAURA, MEMBER);
    expect(offeredPauses(heldBy([LAURA]), rights).map((act) => act.text)).toEqual([say("panels.follow.pauseSeries")]);
    expect(pauseAct(heldBy([LAURA]), "tvdb:9001", false, rights).detail).toBeUndefined();
  });
});

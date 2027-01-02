// The profile of a title not followed yet: its page, its choices, and the one act that adds it with them.
//
// WHAT MAKES THIS NON-VACUOUS. The act is the follows' own verb: what this page must get right is what it writes beside
// it, and that it is spent while the add is out. A page that sent the profile apart would let the title be searched
// first under the one it was meant to change.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { addKept, addLeft } from "../../lib/adds-out";
import { forgetDrafts, keepDraft } from "../../lib/screen-draft";
import { profileWords } from "../../lib/profile-override";
import type { ProfileDraft } from "./profile-choices";

// What the server says of an add that would join what stands: nothing stands unless a test says so.
const held = vi.hoisted(() => ({ rights: true, joined: { joins: false } as Record<string, unknown> | undefined }));
const GENERAL = {
  minResolution: "1080p", audio: ["VF"], sources: ["BluRay", "WEB-DL", "WEBRip", "HDTV", "DVDRip"], codecs: ["x265", "x264"],
  preferredSource: "ranking", preferredCodec: "x265",
};
vi.mock("../../lib/own-quality", () => ({
  useJoinedProfile: () => ({ data: held.joined, isError: false }),
  useGeneralProfile: () => ({ data: GENERAL, isError: false }),
}));
vi.mock("../../lib/engine-drawing", () => ({ useEngineDrawing: () => ({ icons: {} }) }));
vi.mock("../../ui/icon", () => ({ Icon: () => null }));
vi.mock("../../lib/store-access", () => ({ useStoreContent: () => 0 }));
vi.mock("../../lib/shell-doors", () => ({ bridge: { back: vi.fn() } }));
vi.mock("../../lib/account", () => ({ useRights: () => ({ forbidden: [], holds: () => held.rights }) }));

const { AddProfile, chosenProfile } = await import("./profile-add");
const FILM = { key: "tmdb:438631", title: "Dune", kind: "movie" as const };
const NAMED = { title: "Dune", kind: "movie", ids: { tmdb: "438631" } };

/** The page over what was ticked. */
function page(draft: ProfileDraft = {}, listed = false): string {
  keepDraft("/quality/tmdb:438631", draft);
  return renderToStaticMarkup(createElement(AddProfile, { medium: FILM, listed })).replace(/&#x27;/g, "'");
}

/** The act's own button. */
const act = (html: string) => /<button[^>]*data-follow="Dune"[^>]*>/.exec(html)?.[0] ?? "";

beforeEach(async () => {
  held.rights = true;
  held.joined = { joins: false };
  forgetDrafts();
  await i18next.changeLanguage("fr");
});

describe("a title added with a profile of its own", () => {
  it("sends what was changed with the add, and nothing where nothing was", () => {
    expect(chosenProfile({})).toBeUndefined();
    expect(chosenProfile({ floor: null, exception: false, override: {} })).toBeUndefined();
    expect(chosenProfile({ floor: "1080p", exception: true, override: { codecs: ["x265"] } })).toEqual({
      floor: "1080p", subtitlesAccepted: true, override: { codecs: ["x265"] },
    });
  });

  it("says before the add that it searches, and downloads what suits", () => {
    const html = page();
    expect(html).toContain(i18next.t("screens.profile.addStartsSearch"));
    expect(html.indexOf('data-part="profile/searches"')).toBeLessThan(html.indexOf("data-follow="));
    expect(page({}, true)).not.toContain('data-part="profile/searches"');
  });

  it("carries the title's identity and its choices on one act", () => {
    const plain = act(page());
    expect(plain).toContain('data-fkind="movie"');
    expect(plain).toContain("data-follow-ids=\"{&quot;tmdb&quot;:&quot;438631&quot;}\"");
    expect(plain).not.toContain("data-follow-profile");
    expect(act(page({ override: { sources: ["BluRay"] } })))
      .toContain("data-follow-profile=\"{&quot;override&quot;:{&quot;sources&quot;:[&quot;BluRay&quot;]}}\"");
  });

  it("says which profile applies and what the title changes in it", () => {
    expect(page()).toContain('data-part="profile/changes">rien<'); // french-ok: screens.profile.changesNothing
    const changed = page({ floor: "1080p", override: { sources: ["BluRay"] } });
    expect(changed).toContain('data-part="profile/changes">1080p ou mieux · BluRay seulement<'); // french-ok: screens.profile.only
  });

  it.each([
    ["out", () => addLeft(NAMED), "adding"],
    ["kept for the network", () => addKept(NAMED), "addKept"],
  ])("is spent while the add is %s, and says so", (_named, start, words) => {
    const settled = start();
    const html = page({ floor: "1080p" });
    settled();
    expect(act(html)).toContain(' disabled=""');
    expect(html).toContain(i18next.t(`screens.add.verb.${words}`));
    expect(act(page({ floor: "1080p" }))).not.toContain(' disabled=""');
  });

  it("is spent once the follows hold it", () => {
    expect(act(page({}, true))).toContain(' disabled=""');
  });

  it("offers no choice to a role that may not make one", () => {
    held.rights = false;
    const html = page();
    expect(act(html)).toBe("");
    expect(html).not.toContain("data-qkeep");
    expect(html).toContain(i18next.t("screens.profile.addNotOwn"));
  });

  it("offers first only what the floor and the choices keep", () => {
    const html = page({ floor: "1080p", override: { sources: ["BluRay", "HDTV"] } });
    const first = [...html.matchAll(/data-qfirst="([^"]*)"/g)].map((match) => match[1]);
    expect(first.filter((one) => one.startsWith("resolution"))).toEqual(["resolution:", "resolution:1080p", "resolution:2160p"]);
    expect(first.filter((one) => one.startsWith("source"))).toEqual(["source:", "source:BluRay", "source:HDTV"]);
    // NOTHING TICKED IS THE GENERAL PROFILE'S: its codecs alone may come first.
    expect(first.filter((one) => one.startsWith("codec"))).toEqual(["codec:", "codec:x265", "codec:x264"]);
  });
});

describe("an add that joins what stands", () => {
  const JOINED = { joins: true, subtitlesAccepted: true, override: { sources: ["BluRay"] } };

  it("chooses the resolution alone, the rest shown as in force and read only", () => {
    held.joined = JOINED;
    const html = page();

    expect(html).toContain("data-qres");
    expect(html).not.toContain("data-qkeep");
    expect(html).not.toContain("data-qexception");
    expect(html).toContain(i18next.t("screens.profile.joinedChoices"));
    expect(html).toContain("BluRay seulement"); // french-ok: screens.profile.only
    expect(html).toContain(profileWords({ floor: null, subtitlesAccepted: true, override: { sources: ["BluRay"] } }, i18next.t));
  });

  it("sends the floor alone, whatever an earlier draft held", () => {
    held.joined = JOINED;
    expect(act(page({ floor: "1080p", exception: false, override: { codecs: ["x265"] } })))
      .toContain('data-follow-profile="{&quot;floor&quot;:&quot;1080p&quot;}"');
  });

  it("offers no choice before the server said what stands", () => {
    held.joined = undefined;
    const html = page();
    expect(html).not.toContain("data-qres");
    expect(act(html)).toBe("");
  });
});

// The charter of `docs/reference/interface-behaviours.md`: a page is made of the parts every page shares.
//
// WHY A TEST: new pages were drawn with their own tabs, chips, selects and posters, twice in one week, and the
// operator had to take each back (2027-01-01: « on a interdiction de réinventer des nouveaux comportements en
// doublon »). A file that draws one of these parts by itself is refused here, with the name of the part to use.
//
// ADDING A FILE TO A LIST BELOW IS A DECISION OF THE DRAWING, never a way to make this pass: it needs the operator's
// word, quoted beside it. A file that no longer draws the part is taken out of the list.
import { describe, expect, it } from "vitest";

const SOURCES = import.meta.glob<string>(["./*/**/*.ts", "./*/**/*.tsx", "!./**/*.test.ts", "!./**/*.test.tsx"], {
  query: "?raw", import: "default", eager: true,
});

type Part = { draws: RegExp; use: string; holders: readonly string[] };

const PARTS: Record<string, Part> = {
  "a row of chips that filters": {
    draws: /\bfilterPill\(/, use: "one filter pill opening the bottom panel: `ui/pill-select.tsx`",
    holders: ["explore/parts.tsx", "explore/person-screen.tsx", "explore/studio-screen.tsx"],
  },
  "tabs": {
    draws: /<Tabs\b/, use: "a list of films AND shows, its kind in the filter panel; tabs are an entry's own sections",
    holders: [
      "acquisition/acquisition-tabs.tsx", "explore/parts.tsx", "library/library-head.tsx", "playback/page.tsx", "trackers/page.tsx",
    ],
  },
  "a button that stays pressed": {
    draws: /aria-pressed/, use: "the filter pill, or the display switch of the shared list zone",
    holders: [
      "account/language-section.tsx", "acquisition/acquisition-zone.tsx", "acquisition/add-screen.tsx",
      "acquisition/by-identifier.tsx", "acquisition/discover-tab.tsx", "explore/parts.tsx", "explore/person-screen.tsx",
      "explore/studio-screen.tsx", "library/library-head.tsx", "library/library-rows.ts", "library/library-table.tsx",
      "library/verbs.ts", "trackers/panel-ledger.tsx", "trackers/ratio-mode.tsx",
    ],
  },
  "a native select": {
    draws: /<select\b/, use: "`ui/pill-select.tsx` over a list; a native select is a form's field",
    holders: [
      "account/account-create-screen.tsx", "explore/studio-screen.tsx", "follow-rules/rule-create-screen.tsx",
      "follow-rules/rule-screen.tsx", "maintenance/off-catalogue-form.tsx", "settings/panel-field.tsx", "settings/schedule-field.tsx",
    ],
  },
  "a search field": {
    draws: /type="search"/, use: "the shared list zone (`filterZone`, `searchField`)",
    holders: [
      "acquisition/acquisition-zone.tsx", "acquisition/add-screen.tsx", "library/library-head.tsx",
      "maintenance/off-catalogue-form.tsx", "playback/history-tab.tsx", "settings/page.tsx",
    ],
  },
  "a poster": {
    draws: /<PosterArtwork\b/, use: "the list's tile or card (`ui/tile.ts`, `ui/card-markup.ts`, `ui/marked-poster.tsx`)",
    holders: [
      "acquisition/resolution-cards.tsx", "explore/parts.tsx", "explore/title-list.tsx", "follow-rules/match-card.tsx",
      "media/media-hero.tsx", "playback/parts.tsx",
    ],
  },
  "a gallery of its own columns": {
    draws: /grid-cols-\[repeat\((?:auto|\d)/, use: "`posterGrid` of `ui/variants/tile.ts`", holders: [],
  },
};

const drawing = (part: Part): string[] =>
  Object.entries(SOURCES).filter(([, source]) => part.draws.test(source)).map(([path]) => path.slice("./".length)).sort();

describe("a page reuses the parts every page shares", () => {
  it.each(Object.entries(PARTS))("%s is drawn by nobody else", (name, part) => {
    const added = drawing(part).filter((file) => !part.holders.includes(file));
    expect(added, `${name}: use ${part.use} (docs/reference/interface-behaviours.md)`).toEqual([]);
  });

  it.each(Object.entries(PARTS))("%s: the list names no file that stopped drawing it", (_name, part) => {
    const drawn = drawing(part);
    expect(part.holders.filter((file) => !drawn.includes(file))).toEqual([]);
  });
});

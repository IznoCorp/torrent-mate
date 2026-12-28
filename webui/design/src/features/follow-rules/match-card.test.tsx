// A title's card says why the rule did not ask for it by itself.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it } from "vitest";

import i18next from "../../i18n";
import { MatchCard } from "./match-card";

const MATCH = {
  id: "show:tmdb:1", title: "A Show", kind: "show", year: 2027, releaseDate: null, poster: null, ids: { tmdb: 1 }, episodes: 8,
  state: "proposed", automatic: false, waiting: false, seasonsBeyond: null, autoFailure: null, estimatedBytes: null,
} as const;
const drawn = (more: object): string =>
  renderToStaticMarkup(createElement(MatchCard, { match: { ...MATCH, ...more } as never, ruleId: 7 })).replaceAll("&#x27;", "'");

beforeEach(async () => { await i18next.changeLanguage("fr"); });

describe("a title a rule could not ask for by itself", () => {
  it.each(["no_tvdb_id", "ids_unread", "seasons_unread", "request_failed", "not_allowed"] as const)("says « %s » in words", (autoFailure) => {
    const words = i18next.t(`screens.rules.autoFailure.${autoFailure}`);
    expect(words).not.toContain("autoFailure");
    expect(drawn({ autoFailure })).toContain(words);
    expect(drawn({})).not.toContain(words);
  });
});

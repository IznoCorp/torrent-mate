// Découvrir's header message — what it says, and the panel that says it whole.
//
// « n séries et m films à découvrir » (the operator's Q8): both figures are the
// deck's totals by kind, which the server serves with its first page (row 939:
// counting the page read « 0 série et 20 films » over hundreds of each), less
// what this reading rejected; no totals, no number.
// The header draws it beside the view switch, wrapping where the room is short;
// a tap opens this panel, which says what the sentence cannot: where these titles come from and how one leaves.
import i18next from "i18next";
import type { Schemas } from "../../lib/contract-schemas";
import { store } from "../../lib/store-access";
import { registerProducer, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
import { discoverKindInForce, discoverKindWord, isListApart, type DiscoverKind, type ListApart } from "./discover-kind";
import { rebuiltWords, suggestionsQuery } from "./queries";

// THE KIND A FILM IS SERVED AS; every other kind is a series.
const FILM: Schemas["Suggestion"]["kind"] = "movie";

// WHY A TITLE OF A LIST APART IS SHOWN: what tells that list from the suggestions.
const LIST_OF: Partial<Record<Schemas["SuggestionReason"]["code"], ListApart>> = { on_plex_watchlist: "plex", new_season: "seasons" };

/**
 * What there is to discover, by choice of the filter: the deck's totals less what this reading rejected.
 *
 * @param read The suggestions read, its first page's totals kept, or undefined while none has landed.
 * @param rejected The positions rejected in this reading, each taken off its own kind.
 * @returns The figures, or undefined when no totals came.
 */
export function discoverCounts(
  read: Schemas["SuggestionPage"] | undefined, rejected: ReadonlySet<number>,
): Record<DiscoverKind, number> | undefined {
  if (!read?.totals) return undefined;
  // A LIST APART IS READ ALONE, and counts whole: the cards of one reading are all of it, or none.
  const code = read.suggestions.find((one) => one.why)?.why.code;
  const apart = code === undefined ? undefined : LIST_OF[code];
  const left = (list: ListApart) => Math.max(0, read.totals![list] - (apart === list ? rejected.size : 0));
  const lists = { plex: left("plex"), seasons: left("seasons") };
  if (apart) return { all: read.totals.movies + read.totals.shows, movie: read.totals.movies, show: read.totals.shows, ...lists };
  // A CARD THAT ALREADY STANDS (held, followed) IS IN NO TOTAL: rejected, it takes nothing off them.
  const gone = read.suggestions.filter((one, position) => rejected.has(position) && !one.standing);
  const filmsGone = gone.filter((suggestion) => suggestion.kind === FILM).length;
  const movie = Math.max(0, read.totals.movies - filmsGone);
  const show = Math.max(0, read.totals.shows - (gone.length - filmsGone));
  return { all: movie + show, movie, show, ...lists };
}

/**
 * The header's sentence, from the deck's totals: what the filter shows.
 *
 * @param read The suggestions read, its first page's totals kept, or undefined while none has landed.
 * @param rejected The positions rejected in this reading, each taken off its own kind.
 * @param kind The filter's choice.
 * @returns « n séries et m films à découvrir », or one figure when one kind is shown; the bare title when no totals
 *   came; undefined while nothing is read.
 */
export function headerSentence(
  read: Schemas["SuggestionPage"] | undefined, rejected: ReadonlySet<number>, kind: DiscoverKind = "all",
): string | undefined {
  if (read === undefined) return undefined;
  const say = (key: string, values: Record<string, unknown> = {}) => i18next.t(`screens.acquisition.${key}`, values);
  const counts = discoverCounts(read, rejected);
  if (counts === undefined) return say("headerTitle");
  if (isListApart(kind)) return say(kind === "plex" ? "headerPlexList" : "headerNewSeasons", { count: counts[kind] });
  const films = say("headerFilms", { count: counts.movie });
  const series = say("headerSeries", { count: counts.show });
  if (kind !== "all") return say("headerOnly", { figure: kind === "movie" ? films : series });
  return say("headerCount", { series, films });
}

/**
 * Builds the header's panel.
 *
 * @param _subject Unused: the panel has one subject, Découvrir's reserve.
 * @param cache What the query cache holds.
 * @returns The descriptor, or null while nothing is read.
 */
function headerPanel(_subject: string, cache: PanelCache): PanelDescriptor | null {
  const read = cache.held<Schemas["SuggestionPage"]>(suggestionsQuery.queryKey);
  const state = store.read().state;
  const sentence = headerSentence(read, state.sugGone as Set<number>, discoverKindInForce(state));
  if (sentence === undefined) return null;
  const source = read?.source;
  const from = source == null
    ? i18next.t("discover.about.from")
    : i18next.t("discover.about.fromSource", { provider: i18next.t(`settings.labels.${source}`, { defaultValue: source }) });
  const rebuilt = rebuiltWords(read);
  const kind = discoverKindInForce(state);
  if (isListApart(kind)) {
    return {
      title: i18next.t(discoverKindWord(kind)),
      blocs: [
        { type: "note", text: sentence },
        { type: "note", text: i18next.t(kind === "plex" ? "discover.about.watchlist" : "discover.about.seasons") },
      ],
    };
  }
  return {
    title: i18next.t("screens.acquisition.headerTitle"),
    blocs: [
      { type: "note", text: sentence },
      { type: "note", text: rebuilt === undefined ? from : `${from} ${rebuilt}` },
      { type: "note", text: i18next.t("discover.about.leaves") },
    ],
  };
}

registerProducer("discover-header", { produce: headerPanel, needs: () => [suggestionsQuery], followsEvents: true });

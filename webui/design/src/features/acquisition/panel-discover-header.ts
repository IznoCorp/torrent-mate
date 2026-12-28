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
import { scheduleInWords } from "../../lib/setting-words";
import { store } from "../../lib/store-access";
import { registerProducer, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
import { suggestionsQuery } from "./queries";

// THE KIND A FILM IS SERVED AS; every other kind is a series.
const FILM: Schemas["Suggestion"]["kind"] = "movie";

/**
 * The header's sentence, from the deck's totals.
 *
 * @param read The suggestions read, its first page's totals kept, or undefined while none has landed.
 * @param rejected The positions rejected in this reading, each taken off its own kind.
 * @returns « n séries et m films à découvrir »; the bare title when no totals came; undefined while nothing is read.
 */
export function headerSentence(read: Schemas["SuggestionPage"] | undefined, rejected: ReadonlySet<number>): string | undefined {
  if (read === undefined) return undefined;
  const say = (key: string, values: Record<string, unknown> = {}) => i18next.t(`screens.acquisition.${key}`, values);
  if (!read.totals) return say("headerTitle");
  const gone = read.suggestions.filter((_, position) => rejected.has(position));
  const filmsGone = gone.filter((suggestion) => suggestion.kind === FILM).length;
  return say("headerCount", {
    series: say("headerSeries", { count: Math.max(0, read.totals.shows - (gone.length - filmsGone)) }),
    films: say("headerFilms", { count: Math.max(0, read.totals.movies - filmsGone) }),
  });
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
  const sentence = headerSentence(read, store.read().state.sugGone as Set<number>);
  if (sentence === undefined) return null;
  const source = read?.source;
  const from = source == null
    ? i18next.t("discover.about.from")
    : i18next.t("discover.about.fromSource", { provider: i18next.t(`settings.labels.${source}`, { defaultValue: source }) });
  // HOW OFTEN IT IS REBUILT IS THE SCHEDULE'S TO SAY, as Système says it: a fixed « chaque semaine » stood over a
  // daily job. A read that does not tell it says nothing of it.
  const schedule = read?.refresh;
  const rebuilt = schedule == null ? undefined
    : schedule.cron === null ? i18next.t("discover.about.notRebuilt")
      : i18next.t("discover.about.rebuilt", { schedule: scheduleInWords(schedule.cron) });
  return {
    title: i18next.t("screens.acquisition.headerTitle"),
    blocs: [
      { type: "note", text: sentence },
      { type: "note", text: rebuilt === undefined ? from : `${from} ${rebuilt}` },
      { type: "note", text: i18next.t("discover.about.leaves") },
    ],
  };
}

registerProducer("discover-header", { produce: headerPanel, needs: () => [suggestionsQuery] });

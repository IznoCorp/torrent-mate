// The tracker selector's panel — the choices a tap on the pill raises.
//
// « Tous les trackers » first, then every tracker of the roster in its
// configuration order, each with the number of entries it runs. A choice closes
// the panel and filters; it pushes nothing, the filter being a setting of the page.
//
// NO ADDRESS: a choice among the page's own dials, like the library's sort.
import i18next from "i18next";
import type { Schemas } from "../../lib/contract-schemas";
import { read } from "../../lib/query-client";
import { store } from "../../lib/store-access";
import { CHOICES_STAND, registerProducer, type Choice, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
import { choicesDescriptor } from "../../ui/pill-select";
import { type Tracker } from "./queries";
import { listedEntries } from "../../lib/client-answer";
import { trackerName } from "../../lib/tracker-name";
import { sizeOf } from "../../lib/byte-size";
import { OBLIGATION_FILTERS, roomOf, torrentFilters, torrentsInView, weightOf } from "./torrents-in-view";
import { DOWNLOADS_KEY, TRACKERS_KEY } from "../../lib/query-keys";

/**
 * Why the choices carry no figure.
 *
 * @param off Whether the client is switched off rather than silent.
 * @returns The sentence.
 */
const silence = (off: boolean): string => i18next.t(`screens.torrents.${off ? "clientOff" : "clientUnavailable"}`);

/**
 * Builds the selector's descriptor.
 *
 * @param _subject Unused: the panel has one subject, the page's filter.
 * @param cache What the query cache holds.
 * @returns The descriptor, or null while the roster or the entries have not landed.
 */
function selectorPanel(_subject: string, cache: PanelCache): PanelDescriptor | null {
  const trackers = cache.held<Tracker[]>(TRACKERS_KEY);
  const answer = cache.held<Schemas["Downloads"]>(DOWNLOADS_KEY);
  if (trackers === undefined || answer === undefined) return null;
  // THE CLIENT SILENT, a choice stands with no figure: nobody knows it.
  const downloads = listedEntries(answer);
  const say = (key: string, values: Record<string, string | number> = {}) =>
    i18next.t(`screens.torrents.${key}`, values);
  // EACH CHOICE COUNTS WHAT THE LIST WOULD SHOW ONCE CHOSEN: the obligation in force stays.
  const { tracker: current, obligation } = torrentFilters(store.read().state);
  const kept = (tracker: string) => downloads && torrentsInView(downloads, { tracker, obligation }).length;
  const choice = (name: string, label: string, count: number | undefined, off: string | null = null): Choice => ({
    text: label,
    // A TRACKER SWITCHED OFF SAYS SO beside its name, in the roster's own words.
    hint: count === undefined ? off ?? undefined
      : off === null
      ? say("selectorCount", { count })
      : say("selectorCountOff", { count: say("selectorCount", { count }), state: off }),
    checked: current === name,
    target: { "trackers-choose": name },
  });
  // THE HEAD SAYS WHAT THE COUNTS ARE, and it keeps the first choice clear of
  // the band a finger drags the panel by.
  return choicesDescriptor(say("selectorTitle"), downloads === undefined ? silence(answer.clientOff) : say("selectorMeta"), [
    choice("", say("selectorAll"), kept("")),
    ...trackers.map((tracker) =>
      choice(tracker.name, trackerName(tracker.name), kept(tracker.name), offWord(tracker))),
  ]);
}

/**
 * What the roster says of a tracker switched off: off by you, off for lack of a client, or off and why.
 *
 * THE THREE CAUSES THE TRACKER'S OWN PANEL SAYS (`trackers-tab.tsx`): read as « failure or not », a
 * tracker no client serves said « Désactivé par vous » here against « Désactivé : aucun client » there.
 *
 * @param tracker The tracker, as its own answer carries it.
 * @returns The words, or null while it is on.
 */
export function offWord(tracker: Tracker): string | null {
  const off = tracker.disabled;
  if (off === null) return null;
  if (off.by === "noClient") return i18next.t("screens.trackers.legendNoClient");
  if (off.by !== "failure") return i18next.t("screens.trackers.legendOperator");
  return i18next.t("screens.trackers.panel.stateWithReason", {
    state: i18next.t("screens.trackers.disabledByOperator"),
    reason: i18next.t(`screens.trackers.failureReasons.${off.reason ?? "other"}`),
  });
}

/**
 * Builds the obligation selector's descriptor: each choice with its torrents and what they weigh, on the tracker in force:
 * for those whose obligation is over, the room they give back.
 *
 * @param _subject Unused: the panel has one subject, the page's filter.
 * @param cache What the query cache holds.
 * @returns The descriptor, or null while the entries have not landed.
 */
function obligationPanel(_subject: string, cache: PanelCache): PanelDescriptor | null {
  const answer = cache.held<Schemas["Downloads"]>(DOWNLOADS_KEY);
  if (answer === undefined) return null;
  const downloads = listedEntries(answer);
  const { tracker, obligation: current } = torrentFilters(store.read().state);
  return choicesDescriptor(
    i18next.t("screens.torrents.obligationFilter.title"),
    downloads === undefined ? silence(answer.clientOff) : i18next.t("screens.torrents.obligationFilter.meta"),
    OBLIGATION_FILTERS.map((obligation) => {
      const text = i18next.t(`screens.torrents.obligationFilter.${obligation || "all"}`);
      const chosen = { checked: current === obligation, target: { "obligation-choose": obligation } };
      if (downloads === undefined) return { text, ...chosen };
      const kept = torrentsInView(downloads, { tracker, obligation });
      const { bytes, owedElsewhere } = obligation === "done"
        ? roomOf(kept, downloads) : { bytes: weightOf(kept), owedElsewhere: 0 };
      return {
        text,
        hint: [i18next.t("screens.torrents.selectorCount", { count: kept.length }),
          ...(bytes === 0 ? [] : [sizeOf(bytes)]),
          // A SIZE LEFT OUT IS SAID WHY.
          ...(owedElsewhere === 0 ? []
            : [i18next.t("screens.torrents.obligationFilter.owedElsewhere", { count: owedElsewhere })])].join(" · "),
        ...chosen,
      };
    }),
  );
}

registerProducer("obligation-selector", {
  followsEvents: false, because: CHOICES_STAND,
  produce: obligationPanel,
  needs: () => [
    { queryKey: DOWNLOADS_KEY, queryFn: async () => read<Schemas["Downloads"]>(DOWNLOADS_KEY[0]), right: "trackers.view" },
  ],
});

registerProducer("trackers-selector", {
  followsEvents: false, because: CHOICES_STAND,
  produce: selectorPanel,
  needs: () => [
    { queryKey: TRACKERS_KEY, queryFn: async () => read<Tracker[]>(TRACKERS_KEY[0]), right: "trackers.view" },
    { queryKey: DOWNLOADS_KEY, queryFn: async () => read<Schemas["Downloads"]>(DOWNLOADS_KEY[0]), right: "trackers.view" },
  ],
});

// « Découvrir »'s filter pill: the panel it raises, and the choice made there.
//
// THE ONE PILL OF EVERY LIST (`ui/pill-select`), as « Suivis » and the
// Médiathèque draw theirs: the panel offers the choices with their counts, and
// the choice is remembered on this device.
import i18next from "i18next";
import { panel, redraw } from "../../lib/shell-doors";
import { store } from "../../lib/store-access";
import { registerVerb } from "../../lib/verbs";
import { CHOICES_STAND, registerProducer } from "../../ui/panel/contract";
import { choicesDescriptor, closeThenApply } from "../../ui/pill-select";
import type { Schemas } from "../../lib/contract-schemas";
import { restartFeed } from "./discover-feed";
import { DISCOVER_KIND_MEMORY, DISCOVER_KINDS, discoverKindInForce, discoverKindWord, isListApart, type DiscoverKind } from "./discover-kind";
import { discoverCounts } from "./panel-discover-header";
import { restartReserve, suggestionsQuery } from "./queries";

registerProducer("discover-filter", {
  followsEvents: false, because: CHOICES_STAND,
  produce: (_subject, cache) => {
    const read = cache.held<Schemas["SuggestionPage"]>(suggestionsQuery.queryKey);
    const counts = discoverCounts(read, store.read().state.sugGone as Set<number>);
    const current = discoverKindInForce(store.read().state);
    return choicesDescriptor(
      i18next.t("screens.acquisition.discoverFilterTitle"),
      i18next.t("screens.acquisition.discoverFilterMeta"),
      // A LIST APART IS OFFERED WHERE IT HOLDS A TITLE, and to who stands on it: the way back stays in sight.
      DISCOVER_KINDS.filter((kind) => !isListApart(kind) || current === kind || (counts?.[kind] ?? 0) > 0).map((kind) => ({
        text: i18next.t(discoverKindWord(kind)),
        ...(counts === undefined ? {} : { hint: i18next.t("screens.acquisition.discoverFilterCount", { count: counts[kind] }) }),
        checked: current === kind,
        target: { "discover-kind": kind },
      })),
    );
  },
  needs: () => [suggestionsQuery],
});

registerVerb("discover-filter-pill", () => panel.produce("discover-filter"));

/**
 * Applies a choice: kept in the store and in the device's memory, the deck read
 * again from its head. The positions passed and rejected were places in the
 * list being left, so they are forgotten with it; the server leaves the
 * rejected titles out of the new one.
 *
 * @param kind The choice.
 */
function apply(kind: DiscoverKind): void {
  DISCOVER_KIND_MEMORY.remember(kind);
  restartFeed();
  store.write({ sugKind: kind, sugGone: new Set(), sugOrder: null });
  void restartReserve();
  const port = document.getElementById("port");
  if (port !== null) port.scrollTop = 0;
  redraw();
}

registerVerb("discover-kind", (kind) => closeThenApply(() => apply(kind as DiscoverKind)));

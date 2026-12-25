// The named states of a recommendation source that refuses our key, or does not answer (row 916).
//
// Trakt refused the key at every call of the suggestions refresh: Découvrir showed an empty deck, Système nothing,
// Réglages a key « définie ». Each screen now reads the outcome the server serves and says it.
//
// A DERIVATION, SHOWN AS ONE: the layer's Trakt answered, so each outcome is posed (`poseSourceOutcome`) and the
// backend serves it from what the refresh stored.
import { suggestionsQuery } from "../../features/acquisition/queries";
import { SETTINGS_STATE } from "../../features/settings/state";
import { recommendationSourcesQuery } from "../../lib/recommendation-sources";
import { applyState, type NamedState } from "../drive";
import { resetSettings } from "../settings-reset";
import type { RecommendationSource } from "../../lib/recommendation-sources";

/**
 * Poses Trakt's last outcome and drops what was read of it and of the deck.
 *
 * @param outcome How the last refresh's ask ended.
 * @param emptyDeck Whether the deck holds no card, rather than an older deck.
 */
function pose(outcome: RecommendationSource["outcome"], emptyDeck = true): void {
  window.__mocks?.reset();
  window.__mocks?.poseSourceOutcome(outcome, emptyDeck);
  window.__queries?.removeQueries({ queryKey: suggestionsQuery.queryKey });
  window.__queries?.removeQueries({ queryKey: recommendationSourcesQuery.queryKey });
}

export function sourceRefusedStates(): NamedState[] {
  return [
    ["discover-source-refused",
      "Découvrir — Trakt refuse notre clé, aucune carte : le deck le dit, jamais « aucune suggestion pour le moment »",
      () => {
        pose("refused");
        applyState({ page: "discover", phase: "ready" });
      }],
    ["discover-source-refused-old-deck",
      "Découvrir — Trakt refuse notre clé au-dessus d'un ancien deck : la note est au-dessus de la première carte",
      () => {
        pose("refused", false);
        applyState({ page: "discover", phase: "ready" });
      }],
    ["discover-source-unreachable",
      "Découvrir — Trakt n'a pas répondu, aucune carte : le deck dit qu'il n'a pas répondu",
      () => {
        pose("unreachable");
        applyState({ page: "discover", phase: "ready" });
      }],
    ["system-source-refused",
      "Système — Trakt (suggestions) refuse notre clé, sous les dépendances",
      () => {
        pose("refused");
        applyState({ page: "sys", phase: "ready", fault: false });
      }],
    ["settings-secret-refused",
      "Réglages — secrets et accès : la clé de Trakt est « refusée », pas « définie »",
      () => {
        pose("refused");
        resetSettings();
        SETTINGS_STATE.topic = "secrets";
        applyState({ page: "cfg", phase: "ready" });
      }],
    ["settings-provider-refused",
      "Réglages — l'interrupteur de Trakt dit que Trakt refuse cette clé, avec l'heure du dernier essai",
      () => {
        pose("refused");
        resetSettings();
        SETTINGS_STATE.q = "trakt";
        applyState({ page: "cfg", phase: "ready" });
      }],
  ];
}

// « OU AJOUTER PAR IDENTIFIANT » — the « + » screen's fold: an identifier typed, the media it names, one chosen.
//
// WHAT AN IDENTIFIER NAMES IS SHOWN BEFORE ANYTHING IS DONE. TMDB counts its films and its series apart, so one number
// can name both: typed for a film, it followed the series that came first, at the tap, under a message nobody had time
// to doubt. The search and the choice are two gestures now, for every source, even where a single medium answers: its
// poster, its title and its year are read, then it is added.
//
// A CARD IS THE SEARCH'S OWN (`resultCard`): the same panel, which leads with the act, the same words, the same refusals.
import { useState, type ReactElement } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Disclosure } from "../../ui/disclosure";
import { Markup } from "../../ui/markup";
import { SkeletonLine, SurfaceError } from "../../ui/state-surfaces";
import { actionButton, searchField, searchInput, viewSwitch, viewSwitchButton } from "../../ui/variants";
import { useUiState, writeUiState } from "../../lib/store-access";
import { askedIdWritten, byIdKey, useAskedById, type AskedId } from "./by-id-search";
import { ID_EXAMPLES, validId, type IdProvider } from "./id-examples";
import { positionById } from "./result-at";
import { resultCard } from "./result-card";
import type { Follow } from "./types";
import {
  byIdentifier,
  byIdentifierBody,
  byIdentifierFound,
  byIdentifierPlace,
  identifierHint,
  providerSwitchPlace,
  refusalReason,
} from "./variants";

const SOURCES: readonly IdProvider[] = ["TMDB", "TVDB", "IMDB"];

/**
 * The fold.
 *
 * @param props.identify Whether the screen identifies a folder rather than follows a medium.
 * @param props.follows The follows held, undefined while they are unread: a medium already followed is said so.
 * @param props.asked The identifier the address names, null before one is asked.
 * @param props.onAsk Writes the identifier asked on the address.
 * @returns The fold, closed until opened, and open where an identifier is already asked: a Retour from a candidate's
 *   sheet finds the field, the cards and the choice as they were left.
 */
export function ByIdentifier({ identify, follows, asked, onAsk }: {
  identify: boolean;
  follows: readonly Follow[] | undefined;
  asked: AskedId | null;
  onAsk: (written: string) => void;
}): ReactElement {
  const { t } = useTranslation();
  const queries = useQueryClient();
  const state = useUiState();
  // WHAT THE SCREEN OPENED ON: the finger holds the source, the field and the fold from then on.
  const [arrived] = useState(asked);
  const [source, setSource] = useState<IdProvider>(arrived?.provider ?? (state.idProv as IdProvider | undefined) ?? "TMDB");
  const [typed, setTyped] = useState(arrived?.id ?? "");
  const answer = useAskedById(asked);
  // AN IMDB IDENTIFIER IS « tt » AND DIGITS, a TMDB or TVDB one digits only.
  const refused = typed.trim() !== "" && !validId(source, typed);
  const ready = typed.trim() !== "" && !refused;

  // THE ANSWER IS THE FIELD'S ONLY WHILE THE FIELD STILL HOLDS WHAT WAS ASKED: typed over, it is nobody's.
  const answered = asked !== null && asked.provider === source && asked.id === typed.trim();
  const asking = answered && answer.isPending;
  const failed = answered && answer.isError;
  const landed = answered && answer.isSuccess;
  const named = landed ? answer.data : [];

  /** Asks the source for the media the identifier typed names; asked again, it is read again. */
  function ask(): void {
    const next = { provider: source, id: typed.trim() };
    void queries.resetQueries({ queryKey: byIdKey(next), exact: true });
    if (!answered) onAsk(askedIdWritten(next));
  }

  return (
    <div className={byIdentifierPlace()}>
      <div className={byIdentifier()} data-part="add/by-id">
        <Disclosure summary={t(identify ? "screens.add.byIdIdentify" : "screens.add.byIdAdd")} open={arrived !== null}>
          <div className={byIdentifierBody()}>
            <div className={`${viewSwitch()} ${providerSwitchPlace()}`} data-part="view/switch">
              {SOURCES.map((one) => (
                <button
                  key={one}
                  className={viewSwitchButton({ size: "text" })}
                  aria-pressed={source === one}
                  data-active={source === one}
                  onClick={() => {
                    setSource(one);
                    writeUiState({ idProv: one });
                  }}
                >
                  {one}
                </button>
              ))}
            </div>
            <div className={searchField()}>
              <input
                className={searchInput()}
                id="byidv"
                data-unsent={typed.trim() === "" || answered ? undefined : ""}
                // An identifier is typed as written (B-690).
                autoCapitalize="off"
                autoCorrect="off"
                // AN EXAMPLE THAT WORKS, in the source's own format (B-691): « 1234 »
                // served for TMDB and TVDB alike and named no medium at all.
                placeholder={t("screens.add.idExample", { id: ID_EXAMPLES[source] })}
                aria-label={t("screens.add.idAria", { prov: source })}
                value={typed}
                onChange={(event) => setTyped(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && ready && !asking) ask();
                }}
              />
            </div>
            {/* NO REFUSAL BEFORE A CHARACTER IS TYPED, and none in a developer's words. */}
            {refused ? (
              <p className={refusalReason()} data-part="add/id-refused">
                {t(source === "IMDB" ? "screens.add.idRefusedImdb" : "screens.add.idRefusedNumber", {
                  typed: typed.trim(),
                  prov: source,
                })}
              </p>
            ) : landed && named.length === 0 ? (
              <p className={refusalReason()} data-part="add/id-missing">
                {t("screens.add.idMissing", { typed: typed.trim(), prov: source })}
              </p>
            ) : !ready ? (
              // WHY « CHERCHER » WAITS, said rather than left to a greyed button.
              <p className={identifierHint()} data-part="add/id-waiting">
                {t("screens.add.idWaiting", { prov: source })}
              </p>
            ) : source === "TVDB" && !answered ? (
              <p className={identifierHint()}>{t("screens.add.tvdbHint")}</p>
            ) : null}
            <button
              className={actionButton({ kind: "submit" })}
              data-part="add/id-submit"
              disabled={!ready || asking}
              aria-busy={asking || undefined}
              onClick={ask}
            >
              {t("screens.add.search")}
            </button>
            {asking ? (
              <p data-part="add/id-asking" aria-busy="true"><SkeletonLine width="half" /></p>
            ) : failed ? (
              <SurfaceError subject={t("screens.add.searchSubject")} failure={answer.error} onRetry={ask} />
            ) : named.length > 0 ? (
              <>
                <p className={identifierHint()} data-part="add/id-choice">
                  {t(identify ? "screens.add.idChoiceIdentify" : "screens.add.idChoice", {
                    count: named.length, typed: typed.trim(), prov: source,
                  })}
                </p>
                <Markup
                  className={byIdentifierFound()}
                  data-part="add/id-found"
                  html={named.map((one, index) => resultCard(one, positionById(index), follows)).join("")}
                />
              </>
            ) : null}
          </div>
        </Disclosure>
      </div>
    </div>
  );
}

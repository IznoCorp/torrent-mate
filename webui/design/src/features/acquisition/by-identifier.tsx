// « OU AJOUTER PAR IDENTIFIANT » — the « + » screen's fold: an identifier typed, the media it names, one chosen.
//
// WHAT AN IDENTIFIER NAMES IS SHOWN BEFORE ANYTHING IS DONE. TMDB counts its films and its series apart, so one number
// can name both: typed for a film, it followed the series that came first, at the tap, under a message nobody had time
// to doubt. The search and the choice are two gestures now, for every source, even where a single medium answers: its
// poster, its title and its year are read, then it is added.
//
// A CARD IS THE SEARCH'S OWN (`resultCard`), with its act on it: the same panel, the same words, the same refusals.
import { useRef, useState, type ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { Disclosure } from "../../ui/disclosure";
import { Markup } from "../../ui/markup";
import { SkeletonLine, SurfaceError } from "../../ui/state-surfaces";
import { actionButton, searchField, searchInput, viewSwitch, viewSwitchButton } from "../../ui/variants";
import { useUiState, writeUiState } from "../../lib/store-access";
import { setFoundById } from "./add-visit";
import { askById } from "./add-verbs";
import { ID_EXAMPLES, validId, type IdProvider } from "./id-examples";
import { positionById } from "./result-at";
import { resultCard } from "./result-card";
import type { Follow, SearchResult } from "./types";
import {
  byIdentifier,
  byIdentifierBody,
  byIdentifierFound,
  byIdentifierPlace,
  identifierHint,
  providerSwitchPlace,
  refusalReason,
} from "./variants";

/** What the last identifier asked came to: still out, the media it names, or a read that failed. */
type Answer =
  | { kind: "asking" }
  | { kind: "named"; results: readonly SearchResult[] }
  | { kind: "failed"; failure: unknown };

const SOURCES: readonly IdProvider[] = ["TMDB", "TVDB", "IMDB"];

/**
 * The fold.
 *
 * @param props.identify Whether the screen identifies a folder rather than follows a medium.
 * @param props.follows The follows held, undefined while they are unread: a medium already followed is said so.
 * @returns The fold, closed until opened.
 */
export function ByIdentifier({ identify, follows }: { identify: boolean; follows: readonly Follow[] | undefined }): ReactElement {
  const { t } = useTranslation();
  const state = useUiState();
  const source = (state.idProv as IdProvider | undefined) ?? "TMDB";
  const [typed, setTyped] = useState("");
  const [answer, setAnswer] = useState<Answer | null>(null);
  // WHICH QUESTION IS THE LAST ONE: the answer to an identifier typed over since is nobody's.
  const asked = useRef(0);
  // AN IMDB IDENTIFIER IS « tt » AND DIGITS, a TMDB or TVDB one digits only.
  const refused = typed.trim() !== "" && !validId(source, typed);
  const ready = typed.trim() !== "" && !refused;

  /** Forgets the last answer: the field or the source has moved on. */
  function forget(): void {
    asked.current += 1;
    setFoundById([]);
    setAnswer(null);
  }

  /** Asks the source for the media the identifier typed names. */
  async function ask(): Promise<void> {
    forget();
    const question = asked.current;
    setAnswer({ kind: "asking" });
    try {
      const results = await askById(source, typed);
      if (question !== asked.current) return;
      setFoundById(results);
      setAnswer({ kind: "named", results });
    } catch (failure) {
      if (question === asked.current) setAnswer({ kind: "failed", failure });
    }
  }

  const named = answer?.kind === "named" ? answer.results : [];
  return (
    <div className={byIdentifierPlace()}>
      <div className={byIdentifier()} data-part="add/by-id">
        <Disclosure summary={t(identify ? "screens.add.byIdIdentify" : "screens.add.byIdAdd")}>
          <div className={byIdentifierBody()}>
            <div className={`${viewSwitch()} ${providerSwitchPlace()}`} data-part="view/switch">
              {SOURCES.map((one) => (
                <button
                  key={one}
                  className={viewSwitchButton({ size: "text" })}
                  aria-pressed={source === one}
                  data-active={source === one}
                  onClick={() => {
                    forget();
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
                // An identifier is typed as written (B-690).
                autoCapitalize="off"
                autoCorrect="off"
                // AN EXAMPLE THAT WORKS, in the source's own format (B-691): « 1234 »
                // served for TMDB and TVDB alike and named no medium at all.
                placeholder={t("screens.add.idExample", { id: ID_EXAMPLES[source] })}
                aria-label={t("screens.add.idAria", { prov: source })}
                value={typed}
                onChange={(event) => {
                  forget();
                  setTyped(event.target.value);
                }}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && ready && answer?.kind !== "asking") void ask();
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
            ) : answer?.kind === "named" && named.length === 0 ? (
              <p className={refusalReason()} data-part="add/id-missing">
                {t("screens.add.idMissing", { typed: typed.trim(), prov: source })}
              </p>
            ) : !ready ? (
              // WHY « CHERCHER » WAITS, said rather than left to a greyed button.
              <p className={identifierHint()} data-part="add/id-waiting">
                {t("screens.add.idWaiting", { prov: source })}
              </p>
            ) : source === "TVDB" && answer === null ? (
              <p className={identifierHint()}>{t("screens.add.tvdbHint")}</p>
            ) : null}
            <button
              className={actionButton({ kind: "submit" })}
              data-part="add/id-submit"
              disabled={!ready || answer?.kind === "asking"}
              aria-busy={answer?.kind === "asking" || undefined}
              onClick={() => void ask()}
            >
              {t("screens.add.search")}
            </button>
            {answer?.kind === "asking" ? (
              <p data-part="add/id-asking" aria-busy="true"><SkeletonLine width="half" /></p>
            ) : answer?.kind === "failed" ? (
              <SurfaceError subject={t("screens.add.searchSubject")} failure={answer.failure} onRetry={() => void ask()} />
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
                  html={named.map((one, index) => resultCard(one, positionById(index), follows, true)).join("")}
                />
              </>
            ) : null}
          </div>
        </Disclosure>
      </div>
    </div>
  );
}

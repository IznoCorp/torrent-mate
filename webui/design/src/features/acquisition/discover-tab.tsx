// « Découvrir » — the third tab of Acquisition.
// WHAT THIS TAB DRAWS AND NEVER FILLS: `#sugitems`, `#sugload` and the
// deck's `.deckbody`. The suggestion machinery stays the fragment's, and that
// is a measured decision rather than an unfinished one — `advanceDeck` mutates
// the deck's own DOM in place (it inserts a card at the back, decrements every
// `data-depth`, writes an inline transform on the outgoing one and removes it
// 440 ms later), and its own comment says why: a replaced node cannot animate.
// React owning that markup would restore the string it last rendered on the
// next repaint and undo the gesture four rules measure. So the containers are
// React's and their CONTENT is the fragment's: React manages zero children
// there, so neither world removes the other's nodes.
import { useEngineDrawing } from "../../lib/engine-drawing";
import { useEffect } from "react";
import { useTranslation } from "react-i18next";
import type { ReactElement } from "react";
import { Skeletons, SurfaceError } from "../../ui/state-surfaces";
import { Icon } from "../../ui/icon";
import { useQuery } from "@tanstack/react-query";
import { useStoreContent, useUiState } from "../../lib/store-access";
import { body, filterZone, liveDot, liveStrip, loadFooter, pillBar, pillScroll, section as sectionClass, viewSwitch, viewSwitchButton, viewSwitchWrap, cardColumns } from "../../ui/variants";
import { Markup } from "../../ui/markup";
// THE FEED IS THIS FEATURE'S — imported directly rather than read off
// the engine's reference, which is what a surface does once its content has
// stopped being the engine's.
import { fillSug, refreshDeck, sugFoot } from "./discover-feed";
import { deckBody, deckSourceRow, discoverOthers } from "./variants";
import { discoverCounts, headerSentence } from "./panel-discover-header";
import { discoverKindInForce, discoverKindWord, isListApart } from "./discover-kind";
import { PillSelect } from "../../ui/pill-select";
import { suggestionsQuery } from "./queries";
import { DeckSource } from "./deck-source";
import { SourceNote } from "./source-note";
import { useRecommendationSources } from "../../lib/recommendation-sources";

// « Découvrir » — what one might want, which is the only surface here that
// asks nothing of the operator: the bar's badge never counts it.
//
// THE CONTAINERS ARE DRAWN HERE AND FILLED BY THE FRAGMENT. `#sugitems`,
// `#sugload` and the deck's `.deckbody` keep their content from `fillSug` /
// `sugFoot` / `refreshDeck`, because the deck's gesture mutates its own DOM in
// place and a replaced node cannot animate. React renders zero children into
// them, so neither world removes the other's nodes.
export function DiscoverTab(): ReactElement {
  const state = useUiState();
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  // A REJECTION IS A STORE BUMP: the header's count follows it.
  useStoreContent((content) => content.version);
  const read = useQuery(suggestionsQuery);
  // REFUSED AND HOLDING NOTHING: a refused REFETCH keeps the cache's data, which stays drawn.
  const refused = read.isError && read.data === undefined;
  // NOTHING ANSWERED YET IS NOT AN EMPTY DECK: the loading face, in every mode, never a blank body.
  const loading = !refused && (state.phase === "loading" || read.data === undefined || state.sugTurning === true);
  // THE SOURCE THE DECK CAME FROM IS NAMED OVER IT, in both modes (row 924): the server says which one fed it.
  // « D'AUTRES SUGGESTIONS » STANDS ON THAT LINE, in the three modes: a deck with a card has one.
  // A LIST APART (the reader's Plex list, the new seasons): no source proposed it, and there are no others to ask for.
  const kind = discoverKindInForce(state);
  const deckSource = isListApart(kind) ? null : (
    <div className={deckSourceRow()}>
      <DeckSource source={refused ? null : read.data?.source} />
      {!refused && read.data?.source && read.data.suggestions.length > 0 ? (
        <button className={discoverOthers()} data-part="discover/others" data-discover-others=""
          disabled={state.sugTurning === true}>
          {t("discover.others")}
        </button>
      ) : null}
    </div>
  );
  // THE SOURCE'S LAST OUTCOME IS SAID ABOVE THE DECK, in every mode (row 916): `./source-note`. The feed's empty mark
  // and foot under it are drawn again when it lands (`installSuggestionsLookup`).
  const { data: sources = [] } = useRecommendationSources();
  // AN EMPTY DECK IS ONE THE READ ANSWERED WITH NO CARD: before the read lands, nothing is known to be empty.
  // THE NOTE NAMES THE DECK'S FEEDER, the source the server serves, never a source that merely answered (row 924).
  // NOR OVER A LIST APART, which no source feeds: empty, it says nothing of the deck.
  const sourceNote = isListApart(kind) ? null : (
    <SourceNote sources={sources} deckEmpty={read.data?.suggestions?.length === 0} source={read.data?.source} />
  );

  // THE FRAGMENT FILLS WHAT THIS DRAWS, and it has to be asked AFTER the
  // drawing: `render()` calls the same verbs, but it calls them before React
  // has put the containers in the document, so they find nothing. The deck at
  // rest is filled the same way — its markup was part of the page's own HTML
  // in the legacy, and it is written into the body here.
  useEffect(() => {
    const deckBody = document.querySelector("#deckpile");
    // A REFUSED READ HOLDING NOTHING writes no pile either: the body keeps the error surface React drew.
    if (state.sugMode === "deck" && state.phase === "ready" && !refused && !loading && deckBody) {
      // ONLY IF THE PILE IS NOT ALREADY THERE. Rewriting it on every commit
      // destroys the gesture in flight: « Passer » writes the order to the
      // store, which re-renders this component, whose effect would then replace
      // the very nodes `advanceDeck` is animating — and a replaced node cannot
      // animate, which is the whole reason this machinery stayed imperative.
      // Rebuilding a spent pile is `refreshDeck`'s business, and it does it.
      if (!deckBody.querySelector(".deck")) refreshDeck();
      return;
    }
    // AND WHAT THE LEGACY CLEARED BY REWRITING. The deck at rest is written
    // into the body by the line above, and React does not know that node: it
    // was not rendered, so a re-render leaves it in place — the pile stayed at
    // the top of the page under every other state, measured. The legacy got
    // this for free by rewriting `#view` wholesale; here it is said out loud.
    //
    // A SPENT PILE IS NOT A PILE, AND THE FIRST VERSION OF THIS SWEEP ONLY
    // KNEW ABOUT PILES. `refreshDeck` draws one of two shapes — the pile, or
    // the end mark offering to load more — and only the first wears `.deck`.
    // So a deck spent before the mode changed left its end mark standing, and
    // React appended its own children after the node it did not know about:
    // the load-more action stayed at the top and the whole feed was drawn
    // BELOW it. Measured, on the list mode: the action at y=286, `#sugitems`
    // at y=626.
    //
    // ANCHORED ON `data-part`, NEVER ON A STYLE CLASS. A class token in a
    // selection dies the day the class is removed, and nothing can then say
    // whether the anchor or the styling was at fault — the rule that reads
    // this behaviour is held to a hard zero on exactly that, and the code it
    // reads has no reason to be held to less.
    //
    // THE EMPTY STATE IS EXACT HERE, and that is worth a sentence because the
    // part is shared. Nothing in this surface's React tree renders an empty
    // note as a direct child of the body — its children are the notes, the
    // live strip, the skeleton or the error, and the two containers — so the
    // only one that can be a direct child of THIS body is the fragment's.
    for (const stale of document.querySelectorAll(
      '[data-part="surface/body"] > [data-part="deck"], '
        + '[data-part="surface/body"] > [data-part="empty-state"]',
    )) {
      stale.remove();
    }
    if (document.querySelector("#sugitems")) {
      fillSug();
      sugFoot();
    }
  });
  const modes = [
    ["list", icons.list, t("screens.acquisition.modeList")],
    ["poster", icons.grid, t("screens.acquisition.modePosters")],
    ["deck", icons.cards, t("screens.acquisition.modeDeck")],
  ] as const;

  const selector = (
    <div className={filterZone()}>
      <div className={pillBar()}>
        {/* THE HEADER'S MESSAGE, in the row's free place beside the view switch —
            wrapping where the room is short, never cut; a tap opens it in a
            panel. It comes down into the body if the place is ever taken. */}
        {/* THE FILTER BEFORE THE MESSAGE, in the row the view switch already takes: it costs the card no height. */}
        <PillSelect
          label={t(discoverKindWord(kind))}
          count={discoverCounts(read.data, state.sugGone as Set<number>)?.[kind]}
          pressed={kind !== "all"}
          attributes={{ "data-discover-filter-pill": "" }}
        />
        <div className={pillScroll({ train: false })} data-part="pill/list">
          <button className={liveStrip({ inline: true })} data-part="discover/header" data-discover-header="">
            <span className={liveDot()}></span>
            <span data-part="discover/header-text">
              {state.phase === "error" || refused
                ? t("screens.acquisition.headerUnavailable")
                : state.phase === "loading" || read.data === undefined
                  ? t("screens.acquisition.headerLoading")
                  : headerSentence(read.data, state.sugGone as Set<number>, kind)}
            </span>
          </button>
        </div>
        <div className={viewSwitchWrap()}>
          <div className={viewSwitch()} data-part="view/switch">
            {modes.map(([id, paths, label]) => (
              <button
                className={viewSwitchButton()}
                key={id}
                aria-pressed={state.sugMode === id}
                data-active={state.sugMode === id}
                data-sugmode={id}
                aria-label={label}
              >
                <Icon paths={paths} />
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );

  // The deck at rest is the whole body: no notes, no containers, just the pile
  // the fragment fills. A REFUSED READ HOLDING NOTHING is not a pile: it takes
  // the general body, whose error surface says why and offers the retry.
  if (state.sugMode === "deck" && state.phase === "ready" && !refused && !loading) {
    return (
      <>
        {selector}
        {sourceNote}
        {deckSource}
        {/* A NODE OF ITS OWN (`key`), never the general body's: the fragment rewrites this one whole, and what React
            drew in the other — the loading face, the error — must never be under its hand, nor its pile under React's. */}
        <div key="pile" id="deckpile" className={`${body()} ${deckBody()}`} data-part="surface/body"></div>
      </>
    );
  }

  return (
    <>
      {selector}
      {sourceNote}
      {deckSource}
      <div
        key="feed"
        className={`${body()}${state.sugMode === "deck" ? ` ${deckBody()}` : ""}`}
        data-part="surface/body"
      >
        {state.tmdb ? null : (
          // A NOTICE, NOT A FAILURE: the warning tone, and no alert — only a
          // failure interrupts a listener.
          <div data-part="discover/notice"><SurfaceError tone="warning" part="notice">
            <b>{t("screens.acquisition.tmdbDisconnected")}</b>
            {t("screens.acquisition.tmdbBefore")}
            <b>{t("screens.acquisition.tmdbNotes")}</b>
            {t("screens.acquisition.tmdbMiddle")}
            <br />
            <br />
            {t("screens.acquisition.tmdbAfterBreaks")}
            <b>{t("screens.acquisition.tmdbSimilar")}</b>
            {t("screens.acquisition.tmdbEnd")}
            <button data-tmdb="1">
              {t("screens.acquisition.connectTmdb")}
            </button>
          </SurfaceError></div>
        )}
        {/* A REFUSED READ IS SAID WHATEVER THE PHASE: nothing served sets "error", and the loading face
            would otherwise stand over a server that answered. */}
        {state.phase === "error" || refused ? (
          <SurfaceError subject={t("screens.acquisition.errorSuggestions")} failure={read.error ?? undefined} />
        ) : loading ? (
          <div className={`${sectionClass()} ${cardColumns()}`} data-part="section"><Skeletons count={4} shape="card" /></div>
        ) : null}
        {/* FILLED BY THE FRAGMENT, never by React — see this file's header. */}
        <div id="sugitems" hidden={state.phase !== "ready" || loading}></div>
        <div
          id="sugload"
          className={loadFooter()}
          hidden={state.phase !== "ready" || loading || state.sugMode === "deck"}></div>
      </div>
    </>
  );
}

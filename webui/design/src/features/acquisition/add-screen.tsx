// design/src/features/acquisition/add-screen.tsx
// The second pilot: legacy `openAddScreen(query, mode)` (`refonte.html@60530dbd8`) reborn
// as a real route (`/add`) and a final component. Markup is TRANSPLANTED,
// not translated — every tag and class below is one `refonte.html@60530dbd8`'s BLOCK 2
// CSS already targets (`.screen`, `.addform`, `.addrow`, `.reslist`, `.byid`,
// `.addfoot`…), so the same stylesheet applies unchanged.
//
// A full SCREEN, not a bottom sheet: the keyboard eats half the phone. A
// VERTICAL result list, never a horizontal rail — a rail shows three
// posters and hides the year, the type and the synopsis, which is exactly
// what separates two homonyms. The "already known" state lives on a CHIP,
// and so does "done".
//
// One search, TWO verbs. The same screen serves two intentions that nothing
// must confuse:
//   - "follow" mode (from the FAB) — the intent is to WATCH a medium: the
//     button says "Suivre" / "Ajouter", and an already-owned medium goes
//     through the replacement confirmation.
//   - "identify" mode (from a resolution) — the intent is to add NOTHING:
//     it is to TELL the pipeline which medium a stuck folder is, so it
//     resumes its scrape. The button says "Associer", and an already-owned
//     medium is normal — it is the expected case.
// Sending the second into the first is a mistake of intent: it offers to
// add a follow where the operator wanted to unblock a folder. The verb
// follows the MODE the screen was opened with, carried in the URL.
//
// The FIRST router-owned search params: `q` and `mode` live in the address
// alone — the router is the single source of truth for as long as it reads
// `/add`. Typing rewrites the address IN PLACE (`go(..., replace: true)`,
// same discipline `go()`'s own doc comment states) so keystrokes never stack
// history — R76's own rule, exercised here for the first time by a CONTROLLED
// input rather than a one-shot navigation.
import { useEngineDrawing } from "../../lib/engine-drawing";
import { useSearch } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";
// Circular with shell.tsx (it imports AddScreen from this file) and safe
// today for two reasons: `go` is a hoisted function declaration there, so
// its binding is live before either module's body runs, and this module has
// no top-level side effect that could observe shell.tsx mid-evaluation.
import { Icon } from "../../ui/icon";
import { go } from "../../lib/navigate";
import { useEffect, useState } from "react";
import { store, useStoreContent, useUiState, writeUiState } from "../../lib/store-access";
import { gathered, kindAsked, SEARCH_PAGE, useProviderSearch } from "./search-queries";
import { actionButton, backAction, emptyNote, resultCount, screen, screenBar, scrollport, searchField, searchInput, section, viewSwitch, viewSwitchButton } from "../../ui/variants";
import { unreadOf } from "../../lib/unread";
import { SkeletonLine, SurfaceError, SurfaceUnread } from "../../ui/state-surfaces";
import { PageMissed } from "../../ui/page-missed";
import { AddFooter } from "./add-footer";
import { SearchDegraded } from "./search-degraded";
import {
  addForm,
  addRow,
  emptyNotePlace,
  identifyFolder,
  identifyNotice,
  resultList,
  suggestionChip,
  suggestions,
  addViewport,
} from "../../features/acquisition/variants";
import { Markup } from "../../ui/markup";
import { bridge, panel, redraw, replaceAddress } from "../../lib/shell-doors";
import { addressSeam } from "../../lib/addresses";
import { entriesAbovePage } from "../../lib/navigation-entry";
import { baseTitle, folderTitle } from "../../lib/titles";
import { askedIdRead, BY_PARAMETER } from "./by-id-search";
import { ByIdentifier } from "./by-identifier";
import { resultCard } from "./result-card";
import { useFollows } from "./queries";
import { currentWorld, useAcquisitionQueue } from "../../lib/queue";
import { addedCount, beginVisit, setVisitMode } from "./add-visit";
import { hearQuery, openTypedQuery, pausedSearch, typeInto } from "./typed-query";

type Mode = "follow" | "identify";

export function AddScreen() {
  const { q, mode: rawMode, by } = useSearch({ from: "/add" });
  const mode: Mode = rawMode === "identify" ? "identify" : "follow";
  const identify = mode === "identify";
  const query = q ?? "";
  const hasQuery = query !== "";
  // WHAT THE FIELD HOLDS IS THIS COMPONENT'S, written in the keystroke's own
  // event (B-690). The address is written too, but the router answers a task
  // later, and a controlled `<input>` whose state did not move in its event is
  // put BACK by React to the value it rendered: every keystroke rewrote the
  // field to the text before it, then to the new one. On an iPhone the first
  // letter came back to an empty field and iOS re-armed its capital — « star »
  // came out « STar ». Held here, the field never differs from what was typed,
  // so React writes nothing into it. An address that changes from ELSEWHERE (a
  // suggestion, a driven state) still reaches it: the text follows the query
  // whenever the query moves to a value this field did not write. The answers
  // to what the field wrote itself are ignored (`typed-query.ts`): on a slow
  // device the answer to « st » arrives while the field holds « sta », and
  // following it dropped the « a ».
  const [field, setField] = useState(() => openTypedQuery(query));
  const heardField = hearQuery(field, query);
  if (heardField !== field) setField(heardField);
  const typed = heardField.typed;
  // THE SEARCH LEAVES WHEN THE TYPING PAUSES, or at once on a validation: what is owed is
  // dropped with the screen, so a search never lands on a page that has left.
  const [paused] = useState(() => pausedSearch());
  useEffect(() => () => paused.drop(), [paused]);

  // A FRESH VISIT PER OPENING, begun before the first row is drawn (B-340). What
  // it adds is recorded by the add verbs, which announce it with `store.touch()`
  // — a version bump this component subscribes to, since no `state` reference
  // changes with it.
  useState(beginVisit);
  setVisitMode(mode);
  useStoreContent((c) => c.version);
  const state = useUiState();
  const addKind = (state.addKind as string) ?? "Tout";
  // `recent`, the store's own key (`app/arrival.ts`): read as `recents` after
  // the English rename, it was always absent, and the empty screen lost the
  // searches its note says sit above it (B-314).
  const recents = (state.recent as string[]) ?? [];
  const resolveTarget = state.resolveTarget as string | null;

  const { icons } = useEngineDrawing();
  const { t } = useTranslation();
  // A MEDIUM ALREADY FOLLOWED IS SAID ON ITS CARD, by the follows held.
  const followsRead = useFollows();
  const follows = followsRead.data;
  // AND ONE ALREADY ASKED FOR, by the queue (`requested-already.ts` reads it): held here, and drawn again when it moves.
  const queueRead = useAcquisitionQueue(currentWorld());
  // EITHER UNREAD, a card says neither: it would pass for a medium nobody follows nor asked for.
  const heldUnread = unreadOf(followsRead, queueRead);

  // Always invoked from INSIDE this screen — search() runs only while
  // AddScreen is mounted, which means the address already reads `/add`.
  // Routing it through `window.__screens.add()` (a PUSH, meant for arriving
  // here fresh from elsewhere — the FAB, a resolution's manual search)
  // stacked a second `/add` entry per search, so `go()` replaces instead.
  function search(value: string): void {
    go({
      to: "/add",
      search: {
        q: value || undefined,
        mode: identify ? "identify" : undefined,
        // READ NOW, not at the keystroke: an identifier asked during the typing's pause stays asked.
        by: new URLSearchParams(window.location.search).get(BY_PARAMETER) ?? undefined,
      },
      replace: true,
    });
  }

  // THE IDENTIFIER ASKED IS KEPT BY THE ADDRESS, beside the title's search, and on the same entry.
  function askIdentifier(written: string): void {
    go({
      to: "/add",
      search: { q: q || undefined, mode: identify ? "identify" : undefined, by: written },
      replace: true,
    });
  }

  // « Voir mes suivis » CLOSES the screen (§ 16 rule 1) and sets the tab as a
  // setting: the entries above the page — this screen and a result's panel —
  // are given back in ONE traversal, and the page's own entry then takes the
  // tab, replaced. Stacking a second Acquisition over the screen left a Retour
  // that only undid the tab (the navigation lot, L4).
  function toFollows(): void {
    const entries = entriesAbovePage(addressSeam.homePage, String(store.read().state.page));
    panel.close(true);
    writeUiState({ acqTab: "follows" });
    redraw();
    window.addEventListener("popstate", () => replaceAddress?.(), { once: true });
    bridge.rewind(entries);
  }


  // FROM THE CACHE (invariant 4). Nothing is drawn before it answers.
  // THE ROUTER'S OWN `q`: typing updates the address through `go()`, so any
  // other copy would answer for what the screen was opened with.
  // THE KIND IS THE SERVER'S FILTER: the switch asks for films or for shows, and the total and
  // the pages are that kind's. The positions a row's panel names are positions in this list,
  // the one `searchResults()` reads back for the act.
  const searchRead = useProviderSearch(q ?? "", kindAsked(addKind));
  const SEARCH = searchRead.data === undefined ? undefined : gathered(searchRead.data.pages);
  // A NEXT PAGE THAT FAILED LEAVES THE RESULTS READ: only a search that answered nothing is drawn as one.
  const searchFailed = searchRead.isError && searchRead.data === undefined;
  const filtered = (SEARCH?.results ?? []).map((r, i) => ({ r, i }));
  const total = SEARCH?.total ?? 0;
  const rows = filtered.map(({ r, i }) => resultCard(r, String(i), follows)).join("");

  return (
    <section
      className={screen({ open: true })}
      data-part="screen"
      data-open=""
      data-key={`add:${mode}`}
      aria-label={t("screens.add.landmark")}
    >
      <div className={screenBar()} data-part="screen/bar">
        <button className={backAction()} data-part="screen/back" onClick={() => bridge.back()}>
          <Icon paths={icons.left} />
          {t("screens.add.back")}
        </button>
        {identify ? (
          <span className={identifyFolder()}>{t("screens.add.identifyFolder")}</span>
        ) : null}
      </div>
      <div className={`${scrollport()} ${addViewport()}`} data-part="viewport">
        {identify ? (
          <div className={identifyNotice()} data-part="add/notice">
            <SurfaceError tone="info" part="notice">
              <b>
                {t("screens.add.identifyTitle", {
                  // french-ok: the INTERPOLATION placeholder, named by
                  // `identifyTitle` in fr.json — renaming this half alone
                  // leaves « Identifier « {{titre}} » » on screen.
                  titre: baseTitle(folderTitle(resolveTarget ?? "")),
                })}
              </b>
              {t("screens.add.identifyBody")}
            </SurfaceError>
          </div>
        ) : null}
        {/* A MESSAGE STAYS BELOW THE FORM (`app/layer-presence.ts`): « ajouté à votre liste » covered the field. */}
        <div className={addForm()} data-message-below="">
          <div className={searchField()}>
            <Icon paths={icons.search} />
            <input
              className={searchInput()}
              type="search"
              // A TITLE STARTS WITH A CAPITAL (B-694): the keyboard's first capital, `sentences`, and
              // no correction — a title is a proper noun, often foreign, that autocorrect would mangle (B-690).
              autoCapitalize="sentences"
              autoCorrect="off"
              id="addq"
              value={typed}
              placeholder={t("screens.add.searchPlaceholder")}
              aria-label={t("screens.add.searchAria")}
              onChange={(event) => {
                const value = event.target.value;
                setField((now) => typeInto(now, value));
                paused.type(value, search);
              }}
              onKeyDown={(event) => {
                if (event.key === "Enter") paused.submit(typed, search);
              }}
            />
          </div>
          <div className={addRow()}>
            <div className={viewSwitch()} data-part="view/switch">
              {/* NOT interface copy: these three are the VALUES of
                  `state.addKind`, written to the legacy store, compared
                  against below (`addKind === "Tout"`, `=== "Films"`) and
                  initialised by the legacy engine itself. The datum is its own
                  label here, so it stays in the code with the rest of the data
                  contract — translating the render would only add a mapping
                  between a value and itself. */}
              {(
                [
                  // The VALUES of `state.addKind` — written to the legacy store,
                  // compared against below, initialised by the engine itself.
                  // The datum is not its own label any more: the label is read
                  // from the resource beside it, so the value can stay data.
                  ["Tout", "kindAll"],
                  // french-ok: a state VALUE, not the label beside it
                  ["Séries", "kindSeries"],
                  ["Films", "kindFilms"],
                ] as const
              ).map(([value, key]) => (
                <button
                  key={value}
                  className={viewSwitchButton({ size: "text" })}
                  aria-pressed={addKind === value}
                  data-active={addKind === value}
                  onClick={() => writeUiState({ addKind: value })}
                >
                  {t(`screens.add.${key}`)}
                </button>
              ))}
            </div>
            <button className={actionButton({ kind: "submit" })} onClick={() => paused.submit(typed, search)}>
              {t("screens.add.search")}
            </button>
          </div>
        </div>
        {/* A LOT ONE PROVIDER DID NOT CONTRIBUTE TO SAYS SO ([947]), over its results and over « aucun
            résultat » alike: a series only the silent provider holds is not one that does not exist. */}
        {hasQuery && !searchFailed ? <SearchDegraded degraded={SEARCH?.degraded} /> : null}
        {hasQuery && searchFailed ? (
          // A SEARCH THAT FAILED IS NOT A SEARCH THAT FOUND NOTHING: it says why and asks again.
          // IN THE PLACE EVERY OTHER ANSWER OF THIS SCREEN STANDS IN: on its own it touched both edges and the buttons.
          <div className={emptyNotePlace()}>
            <SurfaceError
              subject={t("screens.add.searchSubject")}
              failure={searchRead.error}
              onRetry={() => void searchRead.refetch()}
            />
          </div>
        ) : hasQuery && SEARCH === undefined ? (
          // STILL OUT: a count of zero here would be an answer nobody gave.
          <p className={resultCount()} data-part="result/count" aria-busy="true">
            <SkeletonLine width="half" />
          </p>
        ) : hasQuery && filtered.length === 0 ? (
          // NOTHING FOUND IS SAID, with the way on — « 0 résultat affiché sur 0 trouvé » over
          // an empty list said it in figures and offered nothing.
          <div className={emptyNotePlace()}>
            <div className={emptyNote()} data-part="empty-state" data-empty="search">
              <b>{t("screens.add.noResultTitle", { query })}</b>
              {t(addKind === "Tout" ? "screens.add.noResultBody" : "screens.add.noResultBodyKind")}
            </div>
          </div>
        ) : hasQuery ? (
          <>
            <p className={resultCount()} data-part="result/count">
              <b>{filtered.length}</b>{" "}
              {filtered.length > 1
                ? t("screens.add.resultPlural")
                : t("screens.add.result")}{" "}
              {filtered.length > 1
                ? t("screens.add.shownPlural")
                : t("screens.add.shown")}{" "}
              {t("screens.add.outOf")} <b>{total}</b>{" "}
              {total > 1
                ? t("screens.add.foundPlural")
                : t("screens.add.found")}
              {addKind !== "Tout"
                // THE WORD THE SWITCH SHOWS, never the value it keeps: that one is French in every language.
                ? ` ${t("screens.add.filteredOn", {
                    kind: t(kindAsked(addKind) === "movie" ? "screens.add.kindFilms" : "screens.add.kindSeries"),
                  })}`
                : ""}
              {" — "}
              {t("screens.add.mostRelevant")}
            </p>
            {heldUnread === null ? null : (
              <div className={emptyNotePlace()}>
                <SurfaceUnread subject={t("screens.add.heldSubject")} unread={heldUnread} />
              </div>
            )}
            <Markup
              className={`${resultList()} ${section()}`}
              data-part="result/list"
              html={rows}
            />
            {/* THE OTHERS ARE ONE TAP AWAY: the next page of the same search, added under this one. */}
            {searchRead.hasNextPage ? (
              <div className={emptyNotePlace()}>
                {searchRead.isError ? (
                  <PageMissed retry={t("screens.library.retry")} onRetry={() => void searchRead.fetchNextPage()}>
                    <b>{t("screens.library.farLoadError")}</b>
                  </PageMissed>
                ) : (
                <button
                  className={actionButton({ kind: "panelAction" })}
                  data-part="result/more"
                  data-read-on=""
                  disabled={searchRead.isFetchingNextPage}
                  onClick={() => void searchRead.fetchNextPage()}
                >
                  {t("screens.add.showMore", { count: Math.min(total - filtered.length, SEARCH_PAGE) })}
                </button>
                )}
              </div>
            ) : null}
          </>
        ) : (
          <>
            {/* THE RECENT SEARCHES, WHEN THERE ARE ANY: with none, no empty row is drawn and the note
                points to none (row 762). */}
            {recents.length > 0 ? (
              <div className={suggestions()}>
                {recents.map((recent) => (
                  <button
                    key={recent}
                    className={suggestionChip()}
                    // THROUGH THE HELD SEARCH: a tap within the pause of a keystroke drops the search
                    // the typing still owes, which would otherwise land after it and undo the tap.
                    onClick={() => paused.submit(recent, search)}
                  >
                    {recent}
                  </button>
                ))}
              </div>
            ) : null}
            <div className={emptyNotePlace()}>
              <div className={emptyNote()} data-part="empty-state">
                <b>{t("screens.add.emptyTitle")}</b>
                {t(recents.length > 0 ? "screens.add.emptyBody" : "screens.add.emptyBodyNoRecent")}
              </div>
            </div>
          </>
        )}
        <ByIdentifier identify={identify} follows={follows} asked={askedIdRead(by)} onAsk={askIdentifier} />
        <AddFooter count={addedCount()} icons={icons} toFollows={toFollows} />
      </div>
    </section>
  );
}

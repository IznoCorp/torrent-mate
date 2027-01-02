// The library's list: the listing page by page, the windowed rows, the
// sentinel that asks for the next page, and the footer that says whether
// there is more. The rows are `library-rows.ts`'s markup: they carry the
// `data-*` the document-level delegation reads, attribute for attribute.
import { useEngineDrawing } from "../../lib/engine-drawing";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ReactElement } from "react";
import { VirtualRows, type RowJump } from "../../ui/virtual-rows";
import { ScrollIndexed } from "../../ui/scroll-index";
import { useRowInView } from "../../ui/row-in-view";
import { Skeletons, SurfaceError } from "../../ui/state-surfaces";
import { LIBRARY_WINDOW } from "./types";
import { reach, ROWS_PER_PAGE, useFarRows, useLibraryIndex, useReached } from "./listing-reach";
import { useLibraryCategories, useLibraryListing } from "./queries";
import { isWholeLibrary, rowsIn } from "./category-filter";
import { listingOrder } from "./sorting";
import { useStoreContent, useUiState } from "../../lib/store-access";
import { EmptyLibrary } from "./library-empty";
import { readsTheMocksSample } from "../../lib/mock-sample";
import { endMark, farLoadError, loadError, loadErrorAction, loadFooter, posterGrid, section, skeleton, cardColumns, tableAwaited } from "../../ui/variants";
import { libraryRowMarkup, libraryTileMarkup } from "./library-rows";
import { useDesktop } from "../../lib/desktop";
import { LibraryTable, libraryTableRowMarkup, tableRowPlaceholder, TABLE_WINDOW } from "./library-table";
import { publishListing } from "./listing-order";
import { UnidentifiedFolders } from "./unidentified-folders";

/**
 * The place of a row still being read, as high as the row the window expects.
 *
 * @param grid Whether the gallery is drawn.
 * @returns Its markup.
 */
function rowPlaceholder(grid: boolean): string {
  return `<div class="${skeleton({ shape: grid ? "awaitedTile" : "awaitedCard" })}" data-skeleton="" aria-hidden="true"></div>`;
}

/**
 * The places of rows still being read, in the table.
 *
 * @param props.count How many.
 * @returns The places.
 */
function AwaitedRows({ count }: { count: number }): ReactElement {
  return <>{Array.from({ length: count }, (_, rank) => <div key={rank} className={tableAwaited()} data-skeleton="" />)}</>;
}

// The list, its footer, and the sentinel that loads the next page. The FOOTER
// is the sentinel — the legacy's own arrangement, kept: an observer watching a
// separate marker would fire at a different moment and change when the next
// page arrives.
export function LibraryList(): ReactElement {
  const state = useUiState();
  // The store's own draw counter, which every write bumps — including the
  // in-place world mutations a delegated action makes. Subscribed to so a
  // mutation made in place re-renders this list; NOT read into the draw's key.
  useStoreContent((content) => content.version);
  const { t } = useTranslation();
  const reference = useEngineDrawing();
  const footRef = useRef<HTMLDivElement | null>(null);
  const grid = state.libMode === "grid";
  // THE LIST IS A TABLE ON A DESKTOP, and the phone's cards below it.
  const table = useDesktop() && !grid;
  // FROM THE CACHE, PAGE BY PAGE (invariant 4). Four keys leave the interface's
  // own store with this: `libCount` was a page cursor, `libLoading` and
  // `libErr` were query state, and `libFailedOnce` remembered whether the
  // simulated failure had fired. Every one of them is the query's, and the
  // query is where they live now.
  //
  // THE ORDER IS PART OF THE QUESTION. The filtering and the sort used to be
  // done here over the whole set; a page index only means something once the
  // server orders what it pages.
  // « RÉCENTS » FILTERS THE ROWS IT HOLDS, never the read: its pills count
  // the rows it draws, and a read filtered by the engine would leave the other
  // pills nothing to count — so the lens reads the listing whole, the head
  // counts that one read, and the pill keeps its share here.
  const recent = state.libLens === "rec";
  const { data: CATS = [] } = useLibraryCategories();
  const order = listingOrder(state);
  const listing = useLibraryListing(
    String(state.q ?? ""),
    recent ? "" : String(state.libCat ?? ""),
    order.sort,
    order.reversed,
  );
  const read = (listing.data?.pages ?? []).flatMap((page) => page.items);
  const rows = recent ? rowsIn(read, CATS.find((entry) => entry.id === state.libCat)) : read;

  // THE SCROLL INDEX, AND THE ROWS IT REACHES (`listing-reach.ts`). Its question names the category on
  // « Récents » too, where the listing is read whole and narrowed here: the server narrows it the same way
  // in the same order, so a rank in its answer is a rank in the rows drawn.
  const question = { query: String(state.q ?? ""), category: String(state.libCat ?? ""), sort: order.sort, reversed: order.reversed };
  const inView = useRowInView();
  const { index, total, awaited } = useLibraryIndex(question, listing.data?.pages[0]?.matching);
  const reached = useReached(question) && total > rows.length;
  const far = useFarRows(question, reached, inView, rows.length, total);
  const [jump, setJump] = useState<RowJump | null>(null);
  const goTo = (row: number) => {
    // A SCREEN OF ROWS FURTHER THAN WHAT IS HELD, and the list is drawn at its whole length.
    if (row + ROWS_PER_PAGE > rows.length && rows.length < total) reach(question);
    setJump((last) => ({ row, turn: (last?.turn ?? 0) + 1 }));
  };

  // A SELECTION BELONGS TO THE LISTING IT WAS TAKEN IN, and it is dropped WHERE
  // THE QUESTION IS WRITTEN — beside each control that changes it — rather than
  // here, by watching the question for movement.
  //
  // WHY THE WATCHER WAS WRONG, and it is a distinction no observer can make: a
  // driven state applies a lens and THEN seeds a selection, two writes in a
  // sequence, which from here is indistinguishable from a reader changing the
  // lens with rows ticked. Two writes in a row, the lens moved from « rec » to « cat » and
  // the seeded ticks were wiped before anything drew them. The control that changes the
  // question is the one place that knows the reader asked.
  // THE KEY IS THE DRAWING, AND THE ROWS ARE THE WINDOW'S OWN BUSINESS.
  //
  // It named the store's `version` — every action and every cache landing — so
  // every bump emptied the window and rebuilt every row, and a tap between
  // `pointerdown` and `click` on a row landed on a node no longer in the tree.
  // Its first replacement named the first page's IDENTITY, and that was wrong
  // in the other direction, measured: the cache's structural sharing returns an
  // unchanged page as the same object, so deleting a row on any page but the
  // first left the key still, the window untouched, and the deleted row on
  // screen until the network answered — for good on a held mutation.
  //
  // What the key answers now is only « is this a different DRAWING »: a tile is
  // not a card, and a list in selection mode is not the same list. Whether the
  // ROWS changed is asked per row, against the markup each was built from, by
  // `ui/virtual-rows.tsx` — the exact question, where the answer lives.
  // THE TABLE HAS NO SELECTION DRAWING: its ticks are always there.
  const drawKey = table ? "table" : `${grid ? "grid" : "list"}:${state.selMode ? "select" : "browse"}`;
  // WHAT THE END MARK SAYS is what the source HOLDS, never what the library
  // claims and never the size of a filtered answer.
  const loaded = listing.data?.pages[0]?.loaded ?? 0;
  const count = reached ? total : rows.length;
  // WHAT A RANGE OF TICKS IS READ FROM, as it is drawn now.
  useEffect(() => publishListing({ count, rowAt: (rank) => rows[rank] ?? far.rowAt(rank) }));
  const complete = reached || !listing.hasNextPage && !listing.isFetchingNextPage;

  // The selection bar is the FRAGMENT's node, repainted after this component
  // draws — exactly where `fillLib` repainted it.
  // `fillLib` reached this line only after populating the ROWS: it returned
  // before it on the skeleton, on the error surface and on an empty list. So
  // repainting on every draw would destroy and rebuild a node the legacy left
  // alone — and that node lives in `#device`, beside the settings save bar.
  // THE LIST'S OWN READ SAYS WHETHER IT IS OUT OR FAILED (row 651). The store's phase is a dial,
  // held at « ready » on every served build: read alone, a first read still out
  // or refused fell to the empty library under a count of nothing. The dial still rules when turned;
  // at rest the query does. A LATER page that fails keeps the rows held: its own foot says so.
  const phase =
    state.phase !== "ready"
      ? state.phase
      : listing.isPending === true
        ? "loading"
        : listing.isError && listing.data === undefined
          ? "error"
          : "ready";
  const drawsRows = phase === "ready" && rows.length > 0;

  // ONE PAGE MORE, asked for by the sentinel coming into view. The cache owns
  // the whole of it now: whether one is in flight, whether the last one failed,
  // and how many have landed. What is left here is the ASKING.
  //
  // WHAT WENT WITH IT, and it is the point. The 620 ms delay and
  // the « fail once past three pages » were the interface simulating a server
  // it did not have; the delay is the scenario's `setDefaultLatency` and the
  // failure is its `afterCalls`. An interface that decides when its own reads
  // fail is an interface that cannot be shown a real failure.
  const loadMore = () => {
    if (listing.isFetchingNextPage || listing.isError || !listing.hasNextPage) return;
    void listing.fetchNextPage();
  };

  useEffect(() => {
    const foot = footRef.current;
    // THE PORT THIS FOOTER IS ACTUALLY IN, never the first one in the document.
    // `document.querySelector("#port")` answers with whichever port comes first,
    // and with a media sheet open OVER the library that is the SHEET's — so the
    // footer counted as « in view » in a container it does not live in, and the
    // sentinel asked for page after page nobody had scrolled to. The engine
    // never showed it: its loader waited 620 ms per page and the measurement
    // happened before the first one landed. Wiring the list to a cache that
    // answers at once turned a masked defect into 46 402 px of list.
    const port = foot?.closest(".port") ?? null;
    // AND NOT WHILE THE LIST IS NOT ON SCREEN. A surface showing a skeleton or
    // an error is not showing its rows, so nothing has been scrolled past and
    // nothing should be asked for — and the footer sits high in a short
    // container, which is precisely where an observer fires. The engine never
    // showed this either: its loader waited 620 ms per page and re-checked the
    // store's version on landing, so a state measured before the first timer
    // landed looked still. Answering at once made the difference visible.
    if (!foot || !port || complete || listing.isError || !drawsRows) return undefined;
    // NOT WHILE A PAGE IS IN FLIGHT: `loadMoreLib` disconnected the observer
    // for the duration of its own load and reconnected after. The guard in
    // `loadMore` already refuses a second one, but an observer that keeps
    // firing while a page is in flight is a difference in what the page DOES.
    if (listing.isFetchingNextPage) return undefined;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) loadMore();
      },
      { root: port, rootMargin: "220px" },
    );
    observer.observe(foot);
    return () => observer.disconnect();
  });

  // THE LIBRARY'S TWO SHAPES: posters, or cards in columns — the window measures the columns it is given.
  const listClass = grid ? posterGrid() : table ? "" : `${section()} ${cardColumns()}`;
  const framed = (rowsDrawn: ReactElement): ReactElement =>
    table ? <LibraryTable total={total} ordered={!recent}>{rowsDrawn}</LibraryTable> : rowsDrawn;
  let items: ReactElement;
  if (phase === "loading") {
    items = framed(
      <div id="libitems" className={listClass} data-part={grid ? "grid" : "section"}>
        {table ? <AwaitedRows count={9} /> : <Skeletons count={grid ? 9 : 5} shape={grid ? "tile" : "card"} />}
      </div>,
    );
  } else if (phase === "error") {
    // THE ENGINE'S LAST COMPONENT READER, and it is gone. This branch used to
    // ask the engine (`engine/legacy.js@c0a5062ac`) for a string and hand it to
    // `dangerouslySetInnerHTML`, so the markup, the French and the retry all lived
    // in the dying half. The engine kept `surfErr` for the surfaces IT still drew (D5 — its share
    // dies with the surface that stops needing it), and the retry is real:
    // B-031's inert `<button data-phase="ready">` set a store field and re-asked
    // nothing.
    items = (
      <div
        id="libitems"
        className={listClass} data-part={grid ? "grid" : "section"}
      >
        {/* WHY, in the reader's words: an unreadable library (503
            `library.unavailable`) is said as such, not as a timeout. */}
        <SurfaceError subject={t("screens.library.errorSubject")} failure={listing.error ?? undefined} />
      </div>
    );
  } else if (rows.length === 0) {
    items = (
      <div id="libitems" className={listClass} data-part={grid ? "grid" : "section"}>
        <EmptyLibrary />
      </div>
    );
  } else {
    // KEYED BY THE DRAW — see `drawKey` above for what a draw IS. `fillLib`
    // rewrote this container on every `render()`; a key that moved with the
    // store's version reproduced that, and reproduced the tap it loses.
    // WINDOWED (P24) — `ui/virtual-rows.tsx` carries the whole reasoning.
    // THE TABLE'S HEADER STANDS INSIDE THE INDEX'S BOX: the rail takes its room from the header as from the rows.
    items = (
      <ScrollIndexed index={index} total={total} inView={inView} onGo={goTo} awaited={awaited}>
        {framed(
          <VirtualRows
            inView={inView}
            jump={jump}
            drawKey={drawKey}
            question={JSON.stringify(question)}
            count={count}
            {...(grid ? LIBRARY_WINDOW.gallery : table ? TABLE_WINDOW : LIBRARY_WINDOW.list)}
            role={table ? "rowgroup" : undefined}
            scrollElement={() => document.querySelector("#port")}
            className={listClass}
            part={grid ? "grid" : "section"}
            renderRow={(rank) => {
              const row = rows[rank] ?? far.rowAt(rank);
              // A ROW STILL READ KEEPS THE PLACE OF ONE: the list has its whole length before its rows.
              if (row === undefined) return table ? tableRowPlaceholder() : rowPlaceholder(grid);
              if (table) return libraryTableRowMarkup(reference, row, rank);
              return grid
                ? libraryTileMarkup(reference, row, rank)
                : libraryRowMarkup(reference, row, rank, t("screens.library.swipeRemove"));
            }}
          />,
        )}
        {reached && far.failed ? (
          <div className={farLoadError()} data-part="load-error">
            <b>{t("screens.library.farLoadError")}</b>
            <button className={loadErrorAction()} onClick={far.retry}>{t("screens.library.retry")}</button>
          </div>
        ) : null}
      </ScrollIndexed>
    );
  }

  // THE FOOTER FOLLOWS THE COUNT, NEVER THE PHASE. `libFoot()` ran on every
  // draw — over the skeleton, over the error surface, over an empty search —
  // and answered on one question only: is there more to load? A first version
  // here gated it on `phase === "prete"` and on having rows, which silently
  // dropped the end mark under a search that matched nothing and the sentinel
  // under the error surface. Measured against the legacy's own drawing.
  // WHAT STANDS AT THE FOOT WHILE THE NEXT PAGE IS OUT.
  const awaitedFoot = grid ? (
    <div className={posterGrid()} data-part="grid">
      <Skeletons count={3} shape="tile" />
    </div>
  ) : table ? (
    <AwaitedRows count={2} />
  ) : (
    <div className={`${section()} ${cardColumns()}`} data-part="section">
      {Array.from({ length: 2 }, (_, index) => (
        <div key={index} className={skeleton({ shape: "row" })} data-skeleton="" />
      ))}
    </div>
  );
  let foot: ReactElement | null = null;
  {
    if (complete) {
      // THE SENTENCE IS THE SAMPLE'S: a server's list ends where the library does.
      foot = !readsTheMocksSample() ? null : (
        <p className={endMark()}>
          {t("screens.library.endMark", { count: loaded })}
        </p>
      );
    } else if (listing.isError) {
      // IN THE ROOM OF THE PLACEHOLDERS, unseen under it: shorter than them, it would pull the rows read down at the foot.
      foot = (
        <div className="grid *:[grid-area:1/1]">
          <div className="invisible" aria-hidden="true">{awaitedFoot}</div>
          <div className={`${loadError()} self-start`} data-part="load-error">
            <b>{t("screens.library.loadErrorLead")}</b>
            {t("screens.library.loadErrorRest", { count })}
            {/* THE ONLY CONTROL ON A MIGRATED PAGE THAT IS NOT DELEGATED. Every
                other one emits a `data-*` the legacy's document-level handler
                reads; this one is React's own — and it works from inside the
                portal because React attaches its listeners to each portal
                CONTAINER as well as to the root. It was inert all the same until
                R79 measured it alone, for a different reason: the load it starts
                read this render's snapshot, where the error it had just cleared
                was still set. */}
            <button
              className={loadErrorAction()}
              id="libretry"
              onClick={() => void listing.fetchNextPage()}
            >
              {t("screens.library.retry")}
            </button>
          </div>
        </div>
      );
    } else {
      foot = awaitedFoot;
    }
  }

  // THE FOLDERS NO ID NAMES, ABOVE THE LISTING that cannot hold them: served beside every page,
  // read off the first. Under the listing they sat past `#libload`, the sentinel that loads the
  // next page each time it nears the screen — reached after the whole library, so in practice
  // never. Over the whole library only: a search, a category and « Récents » each narrow the
  // identified rows, and none of them is a question about these folders.
  const whole = !recent && isWholeLibrary(state);

  return (
    <>
      {whole ? <UnidentifiedFolders folders={listing.data?.pages[0]?.unidentified ?? []} /> : null}
      {items}
      <div id="libload" className={loadFooter()} ref={footRef}>
        {foot}
      </div>
    </>
  );
}

// THE ARRIVAL — what happens once, when the document opens on an address.
//
// The shell creates the store and the bridge FIRST and only then calls this, so
// no write ever needs recording and replaying. It adopts the opening state,
// registers the ladder's handler, reads the address it arrived at, writes the
// entries a Back will walk, lets the startup screen come off, and reopens a
// panel the address names — in that order, and every step says why it cannot
// move.
import type { Store } from "./store";
import { addressOf, addressSeam, isScreenPath } from "../lib/addresses";
import { entryIndex, navigationState, TRAIL_KEY, type TrailStop } from "../lib/navigation-entry";
import { panelFitsBeside } from "../lib/beside";
import { docked } from "../lib/docked-list";
import { store } from "../lib/store-access";
import { bridge, redraw, resetLandingDial } from "../lib/shell-doors";
import { reopenAddressedPanel } from "./addressed-panels";
import { entry, loadingDone } from "./entry";
import { onEngineBack } from "./layers";
import { takenOverReload } from "./kept-over-reload";
import { walk } from "./page-switch";
import { NAVIGATION } from "./navigation";
import { OPENING_DIALS } from "./opening-dials";
import { rememberedSort } from "../features/library/sorting";

/* The interface's opening state, before the address has said anything. */
const INITIAL_STATE = {
  ...OPENING_DIALS,
  /* The real world, in every build. tm-design used to open dense (B-572), a mock
     world over the real server that nothing there can switch off again (row 601,
     D-11). */
  scen: "real",
  /* The pipeline's state, as the pilot's bar shows it — idle, running, or a run
     asked for while one is running, which DOIT-4 requires be QUEUED visibly
     rather than refused. */
  /* Maintenance: which rubric is open. */
  maintTopic: null,
  /* Système: which section is open; its index where none is. */
  sysSection: "",
  /* Réglages: which rubric is open; their list where none is. */
  cfgTopic: "",
  /* Shows the SIMULATED fault on Système. Everything on this machine is green,
     and a screen that can only be green cannot be judged. */
  fault: false,
  relatedTitle: null,
  /* The backend defaults: permissive everywhere EXCEPT exclude_3d. */
  profile: {
    min_resolution: "1080p",
    required_audio: ["VF"],
    require_known_resolution: false,
    exclude_3d: true,
  },
  addKind: "Tout",
  idProv: "TMDB",
  resolveTarget: null,
  phase: "ready",
  tmdb: true,
  q: "",
  filter: "",
  /* NO SEARCH HE DID NOT MAKE: the list starts empty, and nothing records one yet. A seeded list
     drew three searches on the add screen as his own (the rehearsal's screen reading, row 762). */
  recent: [],
  followMode: "list",
  /* « Suivis »' filter (`pill`) and sort (`followSort`) are NOT opened here:
     unset, the device's memory of them is in force (maquette-blocked § 1.9). */
  notes: false,
  selMode: false,
  selected: new Map(),
  sugCount: 30,
  sugGone: new Set(),
  sugMode: "list",
  sugOrder: null,
  sugLoading: false,
};

/**
 * Boots the interface onto the address the document opened at.
 *
 * Args:
 *     store: The interface's store, already created by the shell.
 */
export function installArrival(store: Store): void {
  // THE SORT IS THE DEVICE'S: read when the document opens, never at module evaluation, so it is the choice
  // kept at this opening.
  store.adoptState({ ...INITIAL_STATE, ...rememberedSort(), ...takenOverReload() });
  // THE BOOT IS AN ARRIVAL TOO: every page resets its dials the way a landing
  // from elsewhere does — the feature decides what they open on, so a page
  // reached later from the bar opens where its feature says — and an address
  // that names them overrides it below.
  for (const row of NAVIGATION) resetLandingDial(row.id);

  /* The bridge announces a back the way `popstate` did. Registered HERE: the
     real bridge exists from the shell's boot on, and nothing upstream queues
     it. */
  bridge.onBack((entryState, direction, left) => {
    // FIRST: after the ladder, the row of the page left was written on the entry landed on.
    docked?.landed();
    onEngineBack(entryState, direction, left);
  });

  /* The opening state comes from the ADDRESS, before the first paint: a reload
     that lands on the opening page rather than where one was is the defect
     DOIT-10 names, and it is fixed here rather than corrected after a frame the
     operator would see. The page travels in the PATH, so this reads both
     halves. */
  /* Read ONCE, and kept: the writes below settle the address, so by the time
     the panel is asked for at the end of this boot `location.search` no longer
     carries what was typed. */
  const arrivalSearch = location.search;
  const arrival = addressSeam.parse(location.pathname, arrivalSearch);
  const state = store.read().state;
  // AN ADDRESS THAT NAMES A SORT NAMES THE WHOLE OF IT: the half it leaves out is its opening, never the device's.
  const sortNamed = arrival.dials.sortKey !== undefined || arrival.dials.sortReversed !== undefined;
  Object.assign(state, { page: arrival.page }, sortNamed ? { sortKey: "recent", sortReversed: false } : {}, arrival.dials);
  /* The address as asked, PANEL PARAMETER EXCEPTED — and it is taken off for
     exactly the reason the arrival address below takes it off: a panel the
     interface declined is not part of the address one is left on. This field
     is what every later write of this state COMPOSES, so a parameter left in it
     comes back into the bar on the first Back. Read off what the model parsed
     rather than off `location` a second time: two readings of one address are
     two answers waiting to differ. */
  if (arrival.notFound) {
    const queryAt = arrival.notFound.indexOf("?");
    state.notFound =
      queryAt < 0
        ? arrival.notFound
        : arrival.notFound.slice(0, queryAt) +
          addressSeam.withoutPanel(arrival.notFound.slice(queryAt));
  }
  /* Kept from BEFORE the first render, because rendering an unknown id moves the
     state onto the not-found surface — and rewriting the address to match would
     make a mistyped link quietly become a different one. A browser answering 404
     leaves the address alone; so does this.

     THE BARE ROOT IS THE ONE EXCEPTION, and it is a settlement rather than a
     correction: `/` is where a bookmark, a bare link and an installed app's
     scope all land, and it names no page. It settles onto the home page's own
     address, in a REPLACE, so the first Back still reaches the guard entry.

     THE PANEL PARAMETER IS THE ONE THING TAKEN OFF, whether the panel reopens
     or not. A panel that reopens pushes its OWN entry carrying its own address
     on top of this one; a panel that does NOT reopen was declined. Either way
     this entry is the page. */
  /* AND A PAGE'S BARE ADDRESS SETTLES THE SAME WAY: a page named with no dial
     opens on the dials its landing chose — the tab opened last, say — and the
     address says the view it opened, or a copied link would open another. A
     REPLACE, for the same reason as the root's. */
  // AND A DIAL'S VALUE THE PAGE DOES NOT OFFER IS TAKEN OFF: the page opens on
  // that dial's own opening, and an address still naming the value would say a
  // view nobody is looking at.
  const typedSearch = addressSeam.withoutPanel(arrivalSearch);
  const settled = addressSeam.compose(store.read().state);
  const plain = !arrival.notFound && typedSearch === "" && settled.split("?")[0] === location.pathname;
  // AND THE DEVICE'S SORT IS SAID where the address named another dial and not it: a Back onto the entry reads it there.
  const settledQuery = new URLSearchParams(settled.split("?")[1] ?? "");
  const sortUnsaid = !sortNamed && !arrival.screen && !arrival.notFound && !arrival.signIn
    && (settledQuery.has("sort") || settledQuery.has("reversed"));
  const arrivalAddress =
    location.pathname === "/" || plain || arrival.ignored || sortUnsaid
      ? settled
      : location.pathname + typedSearch;
  /* TWO WAYS AN ADDRESSED PANEL IS DROPPED BEFORE ANYTHING CAN DECLINE IT: an
     EMPTY value names no panel at all, and a panel asked for over the SIGN-IN
     screen is never read — the gate covers everything. A parameter that
     disappears without a word is one nobody can account for from the outside.

     ENGLISH, and not in the i18n resources, like every other console message: a
     developer reads it, never a reader of the interface. */
  if (!arrival.panel && new URLSearchParams(arrivalSearch).has(addressSeam.panelParameter)) {
    console.warn(
      arrival.signIn
        ? "the sign-in screen covers everything, so the addressed panel is dropped:"
        : "the addressed panel carries no value, so nothing is opened:",
      location.pathname + arrivalSearch,
    );
  }
  redraw();
  /* A cold `/login` raises the gate over a frame that is already drawn, which is
     the whole reason its address resolves to a page underneath rather than to
     nothing. Driven, so the raise does not rewrite the address it was just read
     from. */
  if (arrival.signIn) {
    walk.driven = true;
    entry?.showSignIn(false, walk.driven);
    walk.driven = false;
  }
  /* A START ON AN ENTRY THAT ALREADY CARRIES ITS TRAIL IS NO ARRIVAL — a
     reload, a restored tab. The history under it is the one the reader walked,
     guard and floor included, and the trail survives the reload because the
     history does (DESIGN § 3). Writing the guard over it and pushing a floor
     and a page on top rewrote it as a cold arrival: Retour then skipped the
     pages walked and armed the guard above the floor (§ 16 rule 3). So nothing
     is written here: the floor flags are read off the trail, and a panel the
     entry stands for is put back ON it, as a Back onto it does. A cold arrival
     — no trail — goes on below exactly as before. */
  const heldTrail = (history.state as Record<string, unknown> | null)?.[TRAIL_KEY];
  if (!arrival.notFound && !arrival.signIn && Array.isArray(heldTrail) && heldTrail.length > 0) {
    const floor = heldTrail[0] as TrailStop;
    walk.homeFloorExists = floor.page === addressSeam.homePage;
    /* The guard is the document's first entry and a served arrival's floor
       stands right on it; a floor further up was laid by a switch, over an
       address nobody serves. */
    walk.arrivalWithoutFloor = floor.at > 1;
    /* ONE WRITE IS OWED ALL THE SAME: a dial's value the page does not offer. The page opened on that
       dial's own opening here as on a cold arrival, and the address kept naming a view nobody is looking
       at until the next write (`/media?cat=westerns` reloaded). It is taken off ON this entry, whose own
       state goes back as it stands — trail, floor and layer record untouched — and the panel parameter
       is kept: the entry may be the panel's own. */
    if (arrival.ignored) {
      try {
        bridge.replace(history.state, addressOf(arrival.page, store.read().state, arrival.panel));
      } catch (error) {
        console.error("boot: taking an unknown dial value off the address failed", error);
      }
    }
    loadingDone?.();
    reopenPanelWhenReady(arrivalSearch, true);
    return;
  }
  /* The address is put back on the entry one arrives on, so a back from
     anywhere reaches the page the link named rather than a bare document.

     EVERY WRITE BELOW RAISES THE FLAG LIKE EVERY OTHER WRITER. There are four on
     an ordinary page arrival — the arrival address, the exit guard, the floor
     beneath the arrival and the arrival entry — and the count is the ARRIVAL's:
     the home page needs no floor and a screen address puts its parent down too.
     A refusal here leaves a drawn interface on an address nobody wrote, and the
     last of them is the entry the panel's own layer is stacked on: lose it and
     the first Back spends the guard instead. */
  try {
    bridge.replace(navigationState(), arrivalAddress);
  } catch (error) {
    console.error("boot: writing the arrival address failed", error);
  }
  /* The interface exists from here on, so the startup screen has nothing left
     to cover — but it comes off when the wait it covers RESOLVES, which is the
     only rule that serves both a prototype with nothing to fetch and an app
     with a real one. */
  loadingDone?.();
  /* The guard is the FIRST entry, and the opening page sits on top of it: nothing
     can be inserted below the entry a document opens on, so the guard has to BE
     that entry. */
  try {
    bridge.replace({ tm: "garde", [TRAIL_KEY]: [] }); // french-ok: the exit guard's entry marker, matched by the ladder
  } catch (error) {
    console.error("boot: writing the exit guard failed", error);
  }
  /* AND THE STACK UNDER IT IS SYNTHESISED FROM THE HIERARCHY. A link opened from
     a message, a bookmark or a restored tab has no stack to unwind, so what a
     Back finds under the arrival is built here — the page the arrival BELONGS
     TO, never the home page by default. The home page is the FLOOR every other
     page stands on, which is what makes one Back from any page land there and
     the exit guard reachable from one place only.

     The entries go on in hierarchy order and the arrival's own goes on LAST,
     because the router renders by URL. An address nobody serves gets no floor,
     and neither does the sign-in screen: it covers everything, so its own
     address is already the home page's entry. */
  const homePage = addressSeam.homePage;
  const beneath: string[] = [];
  if (!arrival.notFound && (arrival.screen || arrival.page !== homePage)) {
    beneath.push(homePage);
    if (arrival.screen && arrival.page !== homePage) beneath.push(arrival.page);
  }
  /* AND AN ARRIVAL WITH NO FLOOR UNDER IT IS RECORDED AS SUCH, because a Back can
     then go under the one a later switch lays. */
  if (arrival.notFound) walk.arrivalWithoutFloor = true;
  /* EACH ENTRY CARRIES ITS TRAIL — the pages beneath it with their indexes —
     so the first switch made from the arrival knows where its floor lies. A
     screen stands on its page's trail; an address nobody serves has none. */
  const trail: TrailStop[] = [];
  const nextIndex = () => entryIndex(history.state) + 1;
  for (const under of beneath) {
    trail.push({ page: under, at: nextIndex() });
    try {
      bridge.record(
        Object.assign(navigationState(), { page: under, [TRAIL_KEY]: [...trail] }),
        addressSeam.compose(Object.assign({}, store.read().state, { page: under })),
      );
      /* AND THE FLOOR FLAG FOLLOWS THE WRITE, not the plan: a push that was
         refused lays nothing. */
      if (under === homePage) walk.homeFloorExists = true;
    } catch (error) {
      console.error("boot: recording the entry beneath the arrival failed", error);
    }
  }
  /* Pushed with the address one ARRIVED at rather than with the one the state
     now implies: rendering an unknown id moves the state onto the not-found
     surface, and deriving the address from it would rewrite a mistyped link. */
  if (!arrival.notFound && !arrival.screen) trail.push({ page: arrival.page, at: nextIndex() });
  try {
    bridge.record(
      arrival.notFound ? navigationState() : { ...navigationState(), [TRAIL_KEY]: [...trail] },
      arrivalAddress,
    );
    /* ARRIVING ON THE HOME PAGE, the entry just written IS the floor. */
    if (arrival.page === homePage) walk.homeFloorExists = true;
  } catch (error) {
    console.error("boot: recording the arrival entry failed", error);
  }
  /* AND THE PANEL LAST OF ALL, so its layer entry sits on top of the arrival
     entry exactly as one opened from inside the application does. It PUSHES
     that entry, which is what tells the reader apart from the Forward the same
     function serves.

     AND IT WAITS FOR WHAT IT VALIDATES AGAINST: every entry of the addressed
     table answers from the query cache, and on a COLD LOAD none of it has landed
     when this runs. A bounded wait over frames is the shape the scroll
     restoration and the listing's paging door already use. */
  reopenPanelWhenReady(arrivalSearch, false);
}

/**
 * Reopens the panel an address names, waiting over frames for its subject.
 *
 * BESIDE ITS LIST (choice 2B) the address is the list's: it shows the row once it is read, or gives the address back.
 *
 * Args:
 *     search: The query the document opened on.
 *     onCurrentEntry: Whether the panel goes on the entry one stands on (a
 *         restored layer entry) rather than pushing its own (a cold arrival).
 */
export function reopenPanelWhenReady(search: string, onCurrentEntry: boolean): void {
  let framesLeft = 60;
  const asked = addressSeam.parse(location.pathname, search).panel;
  // THE LIST IS ASKED ONCE THE PAGE IS DRAWN, and only where it may stand beside the panel.
  let listMayStand = Boolean(asked) && panelFitsBeside() && !isScreenPath(location.pathname);
  const reopenWhenTheSubjectIsThere = () => {
    if (listMayStand && asked) {
      if (docked?.claim(asked) === true) return;
      // THE ACCOUNT IS READ FIRST (`page-host.tsx`), for as long as it takes: that is not the page yet.
      const view = document.getElementById("view");
      const opening = view?.querySelector('[data-part="page/opening"][aria-busy]') != null;
      if (opening || (framesLeft > 1 && !view?.childElementCount)) {
        if (!opening) framesLeft -= 1;
        requestAnimationFrame(reopenWhenTheSubjectIsThere);
        return;
      }
      listMayStand = false;
    }
    /* THE PAGE'S OWN ENTRY NAMING A DETAIL was left by one that stood beside its list, in a window wide enough: over
       the page it is a layer, and gets a layer's entry. */
    const own = onCurrentEntry && (history.state as { layer?: unknown } | null)?.layer === undefined && !isScreenPath(location.pathname);
    if (own && addressSeam.parse(location.pathname, location.search).panel) {
      const { state } = store.read();
      bridge.replace(history.state, addressOf(String(state.page ?? ""), state));
    }
    const answer = reopenAddressedPanel(search, onCurrentEntry && !own, framesLeft > 1);
    if (answer !== "not yet") return;
    framesLeft -= 1;
    requestAnimationFrame(reopenWhenTheSubjectIsThere);
  };
  reopenWhenTheSubjectIsThere();
}

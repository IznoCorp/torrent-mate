// THE ADDRESSED PANELS — a panel named in the address reopens.
//
// An ADDRESSED panel reopens on a cold load — otherwise its address would be
// decoration, written but never read. Every entry of the table answers TWO
// questions: how to open the panel, and whether the subject is one this
// interface HOLDS.
//
// THREE WAYS A VALUE IS REFUSED, and all three land the reader on the page with
// a clean address rather than on a panel nobody serves: a value that is not
// `<kind>:<subject>`, a kind the table does not carry, and a subject nobody
// holds. The last is why `resolves` exists at all — the producers answer for
// anything, which is right for the door inside the application and wrong for a
// door anyone can type.
//
// Split on the FIRST colon only, because a subject carries its own: a setting is
// addressed `<file>:<key>`, and a follow by the contract's `<provider>:<providerId>`.
import { addressSeam } from "../lib/addresses";
import { sharedQueryClient } from "../lib/query-client";
import { notReopenedWords } from "./panel-readers";
import { panel, toast } from "../lib/shell-doors";
import { walk } from "./page-switch";

type Opener = {
  open: (subject: string) => void;
  resolves: (subject: string) => boolean;
};

/**
 * The opener of a kind whose subject is an id its feature resolves against the served data.
 *
 * Args:
 *     kind: The panel kind, which is also the address's.
 *
 * Returns:
 *     The opener: the feature produces the panel and answers whether a served answer carries the id.
 */
function servedId(kind: string): Opener {
  return {
    open: (subject) => panel.produce(kind, subject),
    resolves: (subject) => panel.holds(kind, subject),
  };
}

/**
 * The kinds that name a medium's panel, each by a served id.
 * One of them refused by a typed address is SAID on the screen (auditor, 2026-12-23): the reader typed or
 * reloaded a medium, and a silent nothing would read as a medium the interface lost.
 */
const MEDIUM_KINDS: ReadonlySet<string> = new Set(["follow", "journey", "journeys", "acquisition", "dossier", "ladder", "media", "reassign"]);

/** What `media:` and `journeys:` carry in an address: a kind, then a provider and its id. */
const MEDIUM_ID = /^(movie|show):(tvdb|tmdb):[^:]+$/;

/** The kinds whose subject a tap may name by a title, which no address opens. */
const BY_MEDIUM: ReadonlySet<string> = new Set(["media", "journeys"]);

const REOPEN: Readonly<Record<string, Opener | undefined>> = {
  /* BY THE ID A SERVED ANSWER CARRIES, never a title (served-state P2, DESIGN § 3.2): a follow by the
     contract's key, a card by its tunnel's, its wanted row's or its staged folder's id, a journey sheet
     by its card's or its decision's. Each feature answers whether it holds that id — and starts the
     read it answers from, so a cold load waits rather than refuses. A title is NOT an id: `follow:Silo`
     opens nothing, with no compatibility (ruling). A medium nobody follows is named by its kind and its
     provider id (`media:show:tvdb:1`), and a reassignment by what it moves, then the medium the same way
     (`reassign:follow:show:tvdb:1`). */
  follow: servedId("follow"),
  journey: servedId("journey"),
  journeys: servedId("journeys"),
  acquisition: servedId("acquisition"),
  dossier: servedId("dossier"),
  ladder: servedId("ladder"),
  media: servedId("media"),
  reassign: servedId("reassign"),
  /* « COMPTES »' TWO PANELS, an account's and a role's: each by the id the roster serves. */
  roster: servedId("roster"),
  role: servedId("role"),
  /* A TRACKER by its configured name: that name is its id, the roster serves no other. */
  tracker: servedId("tracker"),
  /* THE TWO CARDS OF « À TRAITER » THAT ARE NO MEDIUM: an outage by its tracker, the trigger's hold by why it is off. */
  outage: servedId("outage"),
  /* A SHOW PROPOSED TO LEAVE, by its follow's key. */
  "long-wait": servedId("long-wait"),
  "trigger-hold": servedId("trigger-hold"),
  setting: {
    /* The feature produces the panel and answers whether it holds the subject. */
    open: (subject) => panel.produce("setting", subject),
    resolves: (subject) => panel.holds("setting", subject),
  },
  action: {
    /* Both halves are the feature's: it produces the panel, and it answers
       whether it HOLDS the subject. */
    open: (subject) => panel.produce("action", subject),
    resolves: (subject) => panel.holds("action", subject),
  },
  torrent: {
    /* A torrent on its tracker, `<hash>:<tracker>` — where the push of an
       obligation met or released lands. Both halves are the feature's. */
    open: (subject) => panel.produce("torrent", subject),
    resolves: (subject) => panel.holds("torrent", subject),
  },
};

/**
 * Opens the panel an address names, when the interface holds its subject.
 *
 * ONE reader for `panel=`, and it is one because it is asked from two places:
 * the boot, on a cold load, and a FORWARD back onto a layer entry. Two readers
 * of one parameter are two answers waiting to differ, and the second of them
 * was missing entirely — a Forward re-entered the panel's own entry with nothing
 * open, so the address named a panel the interface was not showing.
 *
 * Args:
 *     search: The query string the value is read from.
 *     onCurrentEntry: True when the entry recording this panel already exists
 *         and is the one being stood on, so nothing is pushed.
 *     waiting: True when the caller can ask again, so a subject the cache has
 *         not delivered yet answers « not yet » rather than a refusal.
 *
 * Returns:
 *     True when a panel was opened, false when the value was refused — a
 *     refusal leaves the caller's entry alone and says why — and "not yet" when
 *     a waiting caller should ask again.
 */
export function reopenAddressedPanel(
  search: string,
  onCurrentEntry: boolean,
  waiting?: boolean,
): boolean | "not yet" {
  const asked = addressSeam.parse(location.pathname, search);
  if (!asked.panel) return false;
  const separator = asked.panel.indexOf(":");
  const kind = separator > 0 ? asked.panel.slice(0, separator) : "";
  const subject = separator > 0 ? asked.panel.slice(separator + 1) : "";
  /* A TITLE IS NO ID, and no read to come makes one of it: `media:<title>`, which a tap inside the application
     may produce, is refused from an address at once, as a kind the table does not carry. */
  const entry = BY_MEDIUM.has(kind) && !MEDIUM_ID.test(subject) ? undefined : REOPEN[kind];
  /* NOT YET IS NOT NO, and telling them apart is what a cold load needs. Every
     entry of `REOPEN` answers « does this interface HOLD the subject », and
     those answers come from the query cache — the follows, the acquisitions in
     flight, the maintenance actions. On a cold load none of them has landed
     when the boot runs, so a perfectly good `?panel=follow:tvdb:1` looks like a
     subject nobody holds. A caller that can wait asks for `waiting`, and gets
     « not yet » instead of a refusal that warns and cleans the address it was
     about to retry from. */
  if (
    waiting &&
    !asked.notFound &&
    subject &&
    entry &&
    !entry.resolves(subject)
  ) {
    return "not yet";
  }
  if (asked.notFound || !subject || !entry || !entry.resolves(subject)) {
    /* ENGLISH, and not in the i18n resources: a console message is a tool
       message, read by a developer, never by a reader of the interface.

       AND IT SAYS WHICH REFUSAL IT IS. A panel asked for over an address nothing
       serves is refused for the ADDRESS, not for the panel: the subject may well
       be one this interface holds, and reporting it as unheld sends the reader
       looking for a missing medium instead of a mistyped path. */
    console.warn(
      asked.notFound
        ? "the addressed panel is declined because the address itself is not served:"
        : "the addressed panel names nothing this interface holds, and is ignored:",
      asked.panel,
    );
    if (!asked.notFound && subject && MEDIUM_KINDS.has(kind)) toast?.show({ message: notReopenedWords(sharedQueryClient, kind, subject) });
    return false;
  }
  /* DRIVEN because nothing here records a path of its own. The layer entry the
     panel pushes is not a path, and on a cold load it is pushed regardless —
     that entry is the point. */
  const drivenBefore = walk.driven;
  walk.driven = true;
  try {
    if (onCurrentEntry) panel.openOnCurrentEntry(() => entry.open(subject));
    else entry.open(subject);
  } catch (error) {
    console.error("reopening the addressed panel failed", error);
    return false;
  } finally {
    walk.driven = drivenBefore;
  }
  return true;
}

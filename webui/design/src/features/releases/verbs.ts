// THE RELEASE PICKER'S OWN VERB, declared to the tap registry.
//
// Choosing a candidate is the picker's act: the operator has compared what a
// search turned up and says which one to fetch.
//
// IT HAS A NAME OF ITS OWN, AND THAT IS THE REPAIR (B-309). The picker used to
// emit `data-take` — the same attribute a medium's own panel emits — and the
// engine's delegation carried two branches for it, told apart by guessing at
// the VALUE: an index was the screen's, a title was the panel's. `Number("The
// Hawk")` is NaN, the lookup answered undefined, reading its `res` threw, and
// the panel's own branch further down the chain was unreachable. Guarding that
// collision was possible; not having it is better. Two different subjects wore
// one name, and now each wears its own — the panel keeps `take`, the picker
// says `pick-release`.
//
// SO THERE IS NOTHING LEFT TO ARBITRATE, and nothing left in the engine: the
// registry holds ONE handler per name, which is exactly why one shared name
// could never have moved onto it, and why two names can.
//
// WHAT IT SAYS ONCE TAKEN is one sentence with both halves (B-322): WHICH
// candidate was retained, and WHERE the medium is followed from there.
import i18next from "i18next";
import { registerVerb } from "../../lib/verbs";
import { bridge, screens, toast, redraw } from "../../lib/shell-doors";
import { queueActions, queueNow, type TakeTarget } from "../../lib/queue";
import { whileTaken } from "../../lib/act-taken";
import { followKeyOf, followKeyOfTitle } from "../../lib/follow-key";
import { idOn } from "../../lib/act-ids";
import { asMediaKind } from "../../lib/held-identity";
import { releases } from "./queries";
import { watchPick } from "../../lib/pick-end";
import { baseTitle } from "../../lib/titles";

/** The address the picker lives at, and the only one this verb acts on. */
const RELEASES_ADDRESS = "/releases/";

/**
 * The medium the picker is open on, read from the ADDRESS.
 *
 * THE ADDRESS AND NOT THE STORE, deliberately. `state.relatedTitle` is written
 * by the screen bridge on the way in, so an entry reached by a typed or
 * bookmarked URL never set it — the same accepted debt `/add` and `/releases`
 * already carry — and a door acting on a stale subject takes the wrong medium
 * in silence. The address is the screen's identity and cannot be stale.
 *
 * Returns:
 *     The title, or null when the picker is not the screen on show.
 */
function titleOnScreen(): string | null {
  const path = window.location.pathname;
  if (!path.startsWith(RELEASES_ADDRESS)) return null;
  const title = decodeURIComponent(path.slice(RELEASES_ADDRESS.length));
  return title === "" ? null : title.normalize("NFC");
}

/**
 * The one acquisition id the takeable cards of a title serve.
 *
 * Two cards share a title (two episodes of a show, two films of one name), so the card a take leaves the
 * queue by is named only when the title names a single id.
 *
 * Args:
 *     title: The title the picker is open on.
 *
 * Returns:
 *     The id; null when no card answers or the one that does serves none (a direct add), in which case no card
 *     is taken out; undefined when cards of several ids answer, which refuses the act.
 */
function oneAcquisitionOf(title: string): string | null | undefined {
  const served = new Set(queueNow().takeable.filter((one) => one.title === title).map((one) => one.acquisitionId ?? null));
  if (served.size > 1) return undefined;
  const [only] = served;
  return only ?? null;
}

/**
 * The follow key the picker's address carries (`?key=`), which names the medium whatever its title.
 *
 * Returns:
 *     The key, or null for an address that carries none (a typed address, a door that knew no identity).
 */
function keyOnScreen(): string | null {
  const key = new URLSearchParams(window.location.search ?? "").get("key");
  return key === null || key === "" ? null : key;
}

/**
 * The one acquisition id the takeable cards of a MEDIUM serve, for the row a release numbers.
 *
 * Two media share a title and two episodes share a show: the card is the medium's by its key, and the
 * episode's by the season and episode the chosen release numbers.
 *
 * Args:
 *     followKey: The medium's follow key.
 *     chosen: The release picked.
 *
 * Returns:
 *     The id; null when no card answers or the one that does serves none; undefined when cards of several ids
 *     still answer, which refuses the act.
 */
function acquisitionOfKey(
  followKey: string, chosen: { season?: number | null; episode?: number | null },
): string | null | undefined {
  const ofMedium = queueNow().takeable.filter((one) => followKeyOf(one) === followKey);
  const ofRow = ofMedium.filter((one) => (one.season ?? null) === (chosen.season ?? null)
    && (one.episode ?? null) === (chosen.episode ?? null));
  const served = new Set((ofRow.length > 0 ? ofRow : ofMedium).map((one) => one.acquisitionId ?? null));
  if (served.size > 1) return undefined;
  const [only] = served;
  return only ?? null;
}

/** The release picked, as the picker's list holds it. */
type Chosen = { id: string; resolution: string; source: string; language: string };

/**
 * Asks for the release chosen, and says it retained once the server has accepted it.
 *
 * THE PICKER STAYS UNTIL THEN, its button busy: it was left at the tap under « retenue … suivez-le », and a refusal
 * left the person on another screen, told of a take that had not happened. Accepted, or kept by the outbox, the act is
 * done and the picker leaves — unless the person has left it already. Refused, the queue says why and the row is
 * there to press again. ACCEPTED AND NOT TAKEN AFTER ALL — somebody picked another at the same instant — it is said when
 * its run ends (`lib/pick-end.ts`).
 *
 * @param target The follow and its card, by their ids.
 * @param chosen The release.
 * @param title The medium's title.
 */
async function takeChosen(target: TakeTarget, chosen: Chosen, title: string): Promise<void> {
  const from = window.location.href;
  const outcome = await queueActions?.take(target, chosen.id, (runUid) => watchPick(runUid, title));
  if (outcome === undefined || outcome === "refused") return;
  if (window.location.href === from) bridge.back();
  redraw();
  if (outcome !== "taken") return;
  toast?.show({
    message: i18next.t("verbs.releases.taken", {
      quality: `${chosen.resolution} ${chosen.source} ${chosen.language}`,
      title: baseTitle(title),
    }),
  });
}

/**
 * Takes the release the tapped row names.
 *
 * SAID IN PROGRESS AT THE TAP, and once: a second row pressed while the first is out asks nothing.
 *
 * A VALUE NAMING NO ROW DOES NOTHING, and it is not defensive dressing: the
 * list is asked rather than the value's spelling, so a picker drawn from a
 * list that has since been answered again cannot take a candidate nobody is
 * looking at.
 */
registerVerb("pick-release", (value, element) => {
  const title = titleOnScreen();
  if (title === null) return;
  const carried = keyOnScreen();
  const chosen = (releases?.(title, carried ?? "") ?? [])[value as unknown as number];
  if (chosen === undefined) return;
  const underWay = i18next.t("message.underWay", { act: (element?.textContent ?? "").replace(/\s+/g, " ").trim() });
  const refuse = () => void toast?.show({ message: i18next.t("verbs.acquisition.refused") });
  // BY THE KEY ITS ADDRESS CARRIES (rows 736, 643): the take names the medium and the row's own card, and the
  // title is never crossed again — two media of one title, or two episodes of one show, each keep their take.
  const acquisitionId = carried !== null ? acquisitionOfKey(carried, chosen) : oneAcquisitionOf(title);
  // A TITLE OR A ROW that cards of different ids answer to is refused, never taken for the first of them.
  if (acquisitionId === undefined) return refuse();
  return whileTaken(`pick-release:${carried ?? title}`, underWay, null, async () => {
    // AN ADDRESS WITH NO KEY: the follow's key is crossed from its title here, at the door, once (served-state P4).
    // A title no read identifies has no key, and the act does not leave.
    let followKey = carried;
    try {
      followKey ??= await followKeyOfTitle(title);
    } catch {
      return void toast?.show({ message: i18next.t("verbs.acquisition.failed") });
    }
    if (followKey === null) return refuse();
    await takeChosen({ followKey, acquisitionId }, chosen, title);
  });
});

/* THE TWO SURFACE-OPENERS. Each opens its screen at once: the screen's door
   closes the panel inside the navigation's own commit and keeps its entry, so a
   Back from the screen comes back to the panel. */

// Another release: the release screen of the medium the act names — by the follow's key it carries beside its
// verb (`data-follow-key`), the title only its heading.
registerVerb("releases", (title, element) => screens.releases(title, idOn(element, "followKey") ?? undefined));

// The quality profile. Both are ROUTES, and opening one STACKS wherever it is
// asked from (§ 16 rule 1, DECIDED 2 = A): over the release screen, whose
// Retour gives it back, and over a panel's entry.
// ADDRESSED BY THE FOLLOW'S KEY the act carries beside its verb (`data-follow-key`), never by the title two media
// may share; an act that carries none — the default profile, a card no identity names — opens at its value.
// A MEDIUM NOT FOLLOWED YET says its kind beside its key (`data-kind`): the page chooses the profile it is added with.
registerVerb("profile", (profile, element) => {
  const key = idOn(element, "followKey");
  const kind = asMediaKind(element.dataset.kind);
  if (key === null || kind === null) return screens.profile(key ?? profile);
  return screens.profile(key, { title: profile, kind });
});

// A dead download whose replacement the reswitch holds back, posed for the harness (row 954).
//
// THE BACKEND SERVES IT SO. A pass of `reswitch_stalled` that judged a grabbed download dead and still switched
// nothing leaves its cause and the start of the run (`acquire/_reswitch.py`); the queue's ladder carries it on the
// « téléchargement » rung while that rung runs (`app/tunnels/read_model.py`), and the downloads read carries it on the
// entry. The ladder's rung is laid when its ladder is first read, so the pose is held apart and laid on every read.
import { acquisitionKey } from "../../lib/arrival-slots.ts";
import type { HeldCard } from "../held-card.ts";
import { mockState } from "../state.ts";
import type { components } from "../../contract/types";

type Withheld = components["schemas"]["ReplacementWithheld"];

/** The records posed, by the acquisition's key, per state of the layer — renewed by a reset. */
const posed = new WeakMap<object, Map<string, Withheld>>();

// The season and the episode of the acquisition posed: the key and the card's second line say them.
const SEASON = 1;
const EPISODE = 3;
// Where the card stands: « attrapé » passed, « téléchargement » running (the seed's five positions).
const DOWNLOADING = [1, "now", 0, 0, 0];

/**
 * Poses an acquisition whose download is dead and whose replacement is held back, in flight, until the layer is next
 * reset — a DERIVATION, shown as one: no seeded download is dead, so an INVENTED episode is laid on its running
 * « téléchargement » rung and the record is served there.
 *
 * @param title The invented show's title.
 * @param withheld What the server serves: the cause, the start of the run, the last reading.
 */
export function poseReplacementWithheld(title: string, withheld: Withheld): void {
  const owner = mockState();
  const card = {
    title,
    acquisitionId: `wanted-${title.toLowerCase().replace(/\W+/g, "-")}`,
    secondaryLine: "S01E03 · 1080p",
    kind: "show",
    season: SEASON,
    episode: EPISODE,
    strip: DOWNLOADING,
    ids: null,
    poster: null,
  } as unknown as HeldCard;
  owner.inFlight = [card, ...owner.inFlight.filter((one) => one.title !== title)];
  const held = posed.get(owner) ?? new Map<string, Withheld>();
  held.set(acquisitionKey(card), withheld);
  posed.set(owner, held);
}

/**
 * The record posed for an acquisition.
 *
 * @param subject The acquisition, by key.
 * @returns The record, or undefined when no download of it is posed dead.
 */
export function withheldOf(subject: string): Withheld | undefined {
  return posed.get(mockState())?.get(subject);
}

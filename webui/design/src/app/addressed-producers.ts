// ONE PRODUCER PER KIND (served-state P2, DESIGN § 3.2): an address names its
// kind and the producer that answers it, and a kind this table does not carry
// opens nothing — it never falls to the follow panel with whatever follows the
// colon. The follow, card, folder and journey-sheet kinds are addressed by the
// id their card or follow serves; `media:` by a title from a card, by the medium's id from an address.
const ADDRESSED_PRODUCERS: Readonly<Record<string, string | undefined>> = {
  sug: "suggestion",
  add: "add",
  torrent: "torrent",
  tracker: "tracker",
  reassign: "reassign",
  roster: "roster",
  role: "role",
  follow: "follow",
  journey: "journey",
  journeys: "journeys",
  acquisition: "acquisition",
  dossier: "dossier",
  ladder: "ladder",
  media: "media",
  outage: "outage",
  "long-wait": "long-wait",
  "trigger-hold": "trigger-hold",
  unidentified: "unidentified",
  "same-id": "same-id",
};

/**
 * What an address a control carries asks for.
 *
 * @param address The address, `<kind>:<subject>`; the subject carries its own colons.
 * @returns The producer and its subject, or null for a kind no producer answers.
 */
export function addressedProducer(address: string): { kind: string; subject: string } | null {
  const separator = address.indexOf(":");
  const named = separator > 0 ? address.slice(0, separator) : "";
  const kind = Object.hasOwn(ADDRESSED_PRODUCERS, named) ? ADDRESSED_PRODUCERS[named] : undefined;
  return kind === undefined ? null : { kind, subject: address.slice(separator + 1) };
}

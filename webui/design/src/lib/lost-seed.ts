// What a torrent whose files left the disk says of itself: on its card of « À traiter », and whole in its torrent's panel.
import i18next from "i18next";
import type { LostSeed } from "./arrival-slots";
import { momentOf } from "./clock";
import { trackerName } from "./tracker-name";

/**
 * Why its seeding stopped, then the way out.
 *
 * FILES PUT BACK SEED NOTHING until the client checks them: what is said then asks for that check.
 *
 * @param lost The torrent, as the queue serves it.
 * @returns The sentences.
 */
export function lostSeedSaid(lost: LostSeed): string {
  const values = { tracker: trackerName(lost.tracker), time: momentOf(lost.since) };
  const [cause, lift] = lost.filesBack ? ["backCause", "backLift"] : ["cause", "lift"];
  return `${i18next.t(`screens.acquisition.lostSeed.${cause}`, values)} ${i18next.t(`screens.acquisition.lostSeed.${lift}`)}`;
}

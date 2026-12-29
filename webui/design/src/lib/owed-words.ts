// What a filed medium still misses, in one sentence: the sheet and the maintenance list say the same.
import i18next from "i18next";
import { dayOf, isToday, timeOfDay } from "./clock";
import type { Schemas } from "./contract-schemas";

/**
 * When the next try is, as a sentence names it.
 *
 * @param epoch The instant, epoch seconds: a try due waits for the hourly pass.
 * @returns « dans l'heure », « aujourd'hui vers 15:35 » or « le 6 janvier ».
 */
export function whenOf(epoch: number): string {
  if (epoch * 1000 <= Date.now()) return i18next.t("owed.when.soon");
  if (isToday(epoch)) return i18next.t("owed.when.today", { time: timeOfDay(epoch) });
  return i18next.t("owed.when.day", { day: dayOf(epoch) });
}

/**
 * One thing a medium misses.
 *
 * WHAT EXISTS NOWHERE IS NOT SAID TO COME: the source was asked and holds none.
 *
 * @param thing The thing, as the server serves it.
 * @returns The sentence.
 */
export function owedWords(thing: Schemas["OwedThing"]): string {
  const none = thing.cause === "none_found";
  if (thing.nextTryAt === null) return i18next.t(`owed.${thing.kind}.${none ? "noneFoundEnded" : "failedEnded"}`);
  return i18next.t(`owed.${thing.kind}.${none ? "noneFound" : "coming"}`, { when: whenOf(thing.nextTryAt) });
}

// RWK's codes in words, each by its own literal key so a code the contract adds does not compile unworded.
import i18next from "i18next";
import type { Schemas } from "../../lib/contract-schemas";

type Why = Schemas["RwkNotTaken"];
type Refusal = Schemas["RwkRefusal"];

const REASONS: Record<Why, () => string> = {
  trial: () => i18next.t("screens.rwk.reason.trial"),
  off: () => i18next.t("screens.rwk.reason.off"),
  tracker_off: () => i18next.t("screens.rwk.reason.tracker_off"),
  tracker_breached: () => i18next.t("screens.rwk.reason.tracker_breached"),
  rules_unknown: () => i18next.t("screens.rwk.reason.rules_unknown"),
  held_off: () => i18next.t("screens.rwk.reason.held_off"),
  batch_reached: () => i18next.t("screens.rwk.reason.batch_reached"),
  held_limit: () => i18next.t("screens.rwk.reason.held_limit"),
  ceiling_reached: () => i18next.t("screens.rwk.reason.ceiling_reached"),
  floor_reached: () => i18next.t("screens.rwk.reason.floor_reached"),
  size_unknown: () => i18next.t("screens.rwk.reason.size_unknown"),
  client_unavailable: () => i18next.t("screens.rwk.reason.client_unavailable"),
  no_folder: () => i18next.t("screens.rwk.reason.no_folder"),
  folder_unavailable: () => i18next.t("screens.rwk.reason.folder_unavailable"),
  folder_outside_sandbox: () => i18next.t("screens.rwk.reason.folder_outside_sandbox"),
  no_tag: () => i18next.t("screens.rwk.reason.no_tag"),
  lock_busy: () => i18next.t("screens.rwk.reason.lock_busy"),
  freeleech_gone: () => i18next.t("screens.rwk.reason.freeleech_gone"),
  no_seeder: () => i18next.t("screens.rwk.reason.no_seeder"),
  too_many_seeders: () => i18next.t("screens.rwk.reason.too_many_seeders"),
  too_large: () => i18next.t("screens.rwk.reason.too_large"),
  in_library: () => i18next.t("screens.rwk.reason.in_library"),
  followed: () => i18next.t("screens.rwk.reason.followed"),
  freeleech_unconfirmed: () => i18next.t("screens.rwk.reason.freeleech_unconfirmed"),
  in_client: () => i18next.t("screens.rwk.reason.in_client"),
  fetch_failed: () => i18next.t("screens.rwk.reason.fetch_failed"),
  obligation_unwritten: () => i18next.t("screens.rwk.reason.obligation_unwritten"),
  add_failed: () => i18next.t("screens.rwk.reason.add_failed"),
  no_free_release: () => i18next.t("screens.rwk.reason.no_free_release"),
  library_unreadable: () => i18next.t("screens.rwk.reason.library_unreadable"),
  interrupted: () => i18next.t("screens.rwk.reason.interrupted"),
};

const REFUSALS: Record<Refusal, (count: number) => string> = {
  freeleech_unstated: (count) => i18next.t("screens.rwk.refused.freeleech_unstated", { count }),
  not_free: (count) => i18next.t("screens.rwk.refused.not_free", { count }),
  no_seeder: (count) => i18next.t("screens.rwk.refused.no_seeder", { count }),
  too_many_seeders: (count) => i18next.t("screens.rwk.refused.too_many_seeders", { count }),
  size_unknown: (count) => i18next.t("screens.rwk.refused.size_unknown", { count }),
  too_large: (count) => i18next.t("screens.rwk.refused.too_large", { count }),
  in_library: (count) => i18next.t("screens.rwk.refused.in_library", { count }),
  followed: (count) => i18next.t("screens.rwk.refused.followed", { count }),
  in_client: (count) => i18next.t("screens.rwk.refused.in_client", { count }),
};

/** Why a release was not taken, or why nothing more is. */
export function reasonWords(why: Why): string {
  return REASONS[why]();
}

/** How many releases one reason set aside. */
export function refusedCount(reason: Refusal, count: number): string {
  return REFUSALS[reason](count);
}

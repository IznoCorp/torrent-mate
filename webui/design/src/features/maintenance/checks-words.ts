// What a check is called and what its last run came to, in the interface's words: the wire carries ids and figures.
import i18next from "i18next";
import type { Schemas } from "../../lib/contract-schemas";

/**
 * A sentence of the checks.
 *
 * @param key Its key under `screens.maintenance.checks`.
 * @param facts What it is filled with.
 * @returns The sentence.
 */
export function say(key: string, facts?: Record<string, string | number>): string {
  return i18next.t(`screens.maintenance.checks.${key}`, facts);
}

/**
 * A check's name and what it looks for.
 *
 * @param check The check.
 * @returns Both; the id itself as the title of a check the interface has no word for.
 */
export function checkWords(check: string): { title: string; explanation: string } {
  const key = `screens.maintenance.checks.names.${check}`;
  return {
    title: i18next.t(`${key}.title`, { defaultValue: check }),
    explanation: i18next.t(`${key}.explanation`, { defaultValue: "" }),
  };
}

/**
 * What a check's last run came to. « Nothing found » is never said of a run that could not read everything.
 *
 * @param state The check.
 * @returns The sentence.
 */
export function resultWords(state: Schemas["MaintenanceCheck"]): string {
  if (state.running) return say("running");
  if (state.checkedAt === null) return say("never");
  if (state.findings > 0) return say("found", { count: state.findings });
  return say(state.unread > 0 ? "incomplete" : "clean");
}

/**
 * A key for each of a check's findings, its own even where two folders hold one medium, or two unidentified ones bear
 * one title and year: the wire names no folder.
 *
 * @param media The findings, in their order.
 * @returns One key each.
 */
export function findingKeys(media: Schemas["MaintenanceCheckReport"]["media"]): string[] {
  const seen = new Map<string, number>();
  return media.map((one) => {
    const base = one.ref === null ? `${one.title}:${one.year}` : `${one.kind}:${one.ref.provider}:${one.ref.providerId}`;
    const before = seen.get(base) ?? 0;
    seen.set(base, before + 1);
    return `${base}#${before}`;
  });
}

// The arbitration VOCABULARY — how a scrape decision's reason, its state and
// the way its choice was reached are said.
//
// The server holds each as a TOKEN (the contract says so on `reason`, `state`
// and `via`); the word, the sentence explaining it and the chip's tone are this
// interface's. The words live in `i18n/fr.json` under `screens.resolution`.
// The reasons are said as the REASON a folder is here, never as a state nobody
// can act on, and `dismissed`/`superseded` are spelled out as what happened to
// the folder rather than what the code did.
import i18next from "i18next";

/** The tone of a reason's chip, by reason token. */
export const REASON_TONE: Record<string, string> = {
  below_threshold: "danger",
  mid_band: "warning",
  ambiguous: "info",
  manual: "neutral",
};

/** The tone of a settled decision's state chip, by state token. */
export const DECISION_STATE_TONE: Record<string, string> = {
  resolved: "success",
  dismissed: "neutral",
  superseded: "info",
};

/**
 * One word of a token-keyed group of the resources, or nothing when the token
 * has none.
 *
 * @param group The group's key under `screens.resolution`.
 * @param token The token.
 * @returns The word, or null for a token the interface has no word for.
 */
function wordFor(group: string, token: string): string | null {
  const key = `screens.resolution.${group}.${token}`;
  return i18next.exists(key) ? i18next.t(key) : null;
}

/**
 * The chip's word for why a decision could not be taken alone.
 *
 * @param reason The reason token.
 * @returns The word, or the token itself when the interface has none for it.
 */
export function reasonLabel(reason: string): string {
  return wordFor("reason", reason) ?? reason;
}

/**
 * The sentence explaining a reason.
 *
 * @param reason The reason token.
 * @returns The sentence, or an empty string when the interface has none.
 */
export function reasonDetail(reason: string): string {
  return wordFor("reasonDetail", reason) ?? "";
}

/**
 * A settled decision's state, as its chip says it.
 *
 * @param state The state token.
 * @returns The chip's tone and word, or null for a state the interface does not draw.
 */
export function decisionState(state: string): [string, string] | null {
  const label = wordFor("decisionState", state);
  return label === null ? null : [DECISION_STATE_TONE[state], label];
}

/**
 * The sentence explaining a settled decision's state.
 *
 * WHAT THE ENGINE SETTLED ALONE NOBODY CHOSE: its sentence is the clean match's own.
 *
 * @param state The state token.
 * @param settledBy Who settled it, where the caller holds it.
 * @returns The sentence, or an empty string when the interface has none.
 */
export function decisionStateDetail(state: string, settledBy?: string): string {
  if (state === "resolved" && settledBy === "engine") return reasonDetail("clean_match");
  return wordFor("decisionStateDetail", state) ?? "";
}

/**
 * How a decision's choice was reached, said in words.
 *
 * @param via The token.
 * @returns The words, or the token itself when the interface has none for it.
 */
export function viaLabel(via: string): string {
  return wordFor("via", via) ?? via;
}

/**
 * The medium a decision chose: its title, then its provider's id.
 *
 * A CHOICE SETTLED BEFORE ITS TITLE WAS KEPT is served named by its id: it is said once, under the title the
 * reader's sheet gives that very id where it does, and never under the name of what the folder was taken for.
 *
 * @param choice The choice.
 * @param known The title of the medium that id names, where the surface is that medium's.
 * @returns The words.
 */
export function choiceWords(choice: { title: string; provider: string; id: number | string }, known?: string): string {
  const id = `${choice.provider.toUpperCase()} ${choice.id}`;
  const title = choice.title === id ? known : choice.title; // title-ok: a choice whose title is its number has none
  return title ? `${title} · ${id}` : id;
}

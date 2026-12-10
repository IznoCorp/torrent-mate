// What a tracker is called on screen: its name among the settings' subjects
// (« C411 », « LaCale »), never the configuration key it is stored under
// (« c411 »), the operator's ruling A of 2026-12-10 reading « C411 injoignable ».
//
// IN `lib/` because Acquisition reads it and the naming of the settings lives in
// a feature of its own (invariant 7: features never import each other).
//
// THE TABLE IS READ FROM THE RESOURCE DIRECTLY, not through `t()`: a tracker's
// key is DATA and may hold dots (`v3x.club`), which `t()` would read as a path.
import i18next from "i18next";
import fr from "../i18n/fr.json";

/**
 * A tracker's name as the interface says it.
 *
 * @param tracker The tracker's configuration key.
 * @returns Its name among the settings' subjects, in the interface's language; the key itself when
 *   none is recorded.
 */
export function trackerName(tracker: string): string {
  const held = i18next.getResource?.(i18next.resolvedLanguage ?? i18next.language, "translation", "settings.subjects");
  const names = (held as Record<string, string> | undefined) ?? (fr.settings.subjects as Record<string, string>);
  return names[tracker] ?? tracker;
}

// Filing what a setting's field holds: one act, « Valider »'s.
import i18next from "i18next";
import { changeSetting } from "./pending-edits";
import { dropRefusal, sayRefusal } from "./refusal-toast";
import { refusalOf, typedValue, unreadableNumber } from "./state";
import type { Setting } from "./types";

/**
 * Files the text a setting's field holds, or says why it cannot be held.
 *
 * NOTHING ELSE FILES IT. The field's own blur did, so « Fermer » filed the value it was leaving, and moved the panel
 * under the finger besides: its first tap closed nothing.
 *
 * @param setting The setting.
 * @param identifier Its identifier, as the panel is addressed.
 * @param text What the field holds.
 * @param unreadable Whether the browser could not read what is typed (`validity.badInput`): a number field holding
 *     « 15- » or « 1e » then answers an empty text, which is a value asked removed.
 * @returns True when the text was taken.
 */
export function fileTypedText(setting: Setting, identifier: string, text: string, unreadable = false): boolean {
  // A TEXT THE SETTING CANNOT HOLD is filed nowhere, and the reader is told why where it was typed.
  // AN ENTRY NOBODY CAN READ IS NOT AN EMPTIED FIELD: taken as « no value », it took a ceiling off the releases
  // (preprod reading, 2026-12-27).
  const refusal = unreadable ? unreadableNumber(setting) : refusalOf(setting, text);
  if (refusal !== null) {
    sayRefusal(identifier, i18next.t(refusal.key, refusal.values ?? {}));
    return false;
  }
  // A VALUE TAKEN ENDS THE REFUSAL OF THE ONE BEFORE IT (`refusal-toast.ts`).
  dropRefusal();
  changeSetting(identifier, typedValue(setting, text));
  return true;
}

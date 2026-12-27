// Filing what a setting's field holds: one act, « Valider »'s.
import i18next from "i18next";
import { changeSetting } from "./pending-edits";
import { dropRefusal, sayRefusal } from "./refusal-toast";
import { refusalOf, typedValue } from "./state";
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
 * @returns True when the text was taken.
 */
export function fileTypedText(setting: Setting, identifier: string, text: string): boolean {
  // A TEXT THE SETTING CANNOT HOLD is filed nowhere, and the reader is told why where it was typed.
  const refusal = refusalOf(setting, text);
  if (refusal !== null) {
    sayRefusal(i18next.t(refusal.key, refusal.values ?? {}));
    return false;
  }
  // A VALUE TAKEN ENDS THE REFUSAL OF THE ONE BEFORE IT (`refusal-toast.ts`).
  dropRefusal();
  changeSetting(identifier, typedValue(setting, text));
  return true;
}

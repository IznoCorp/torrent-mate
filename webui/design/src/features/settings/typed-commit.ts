// Filing what a setting's field holds: ONE act, reached by the field's own change and by « Valider ».
import i18next from "i18next";
import { panel } from "../../lib/shell-doors";
import { changeSetting } from "./pending-edits";
import { dropRefusal, sayRefusal } from "./refusal-toast";
import { refusalOf, typedValue } from "./state";
import type { Setting } from "./types";

/*
 * HOW MANY TEXTS WERE REFUSED: the commit button of a setting's panel is renewed by each (`Action.renewal`).
 *
 * ONE GESTURE, ONE SENTENCE. The press on « Valider » blurs the field, whose native `change` runs this act
 * first; the click that ends the press ran it again, and the refusal was said twice. A filed text already
 * re-produces the panel without the pressed button (the pending edit changes its acts). A refused one
 * re-produces it with ANOTHER commit button: the pressed one has left the document, its click lands nowhere,
 * and the next press, on the button now drawn, is a new gesture that is answered again.
 */
let refusals = 0;

/**
 * The renewal of the commit button: another number after each refused text.
 *
 * @returns The count of texts refused so far.
 */
export function commitRenewal(): number {
  return refusals;
}

/**
 * Files the text a setting's field holds, or says why it cannot be held; the panel is re-produced either way.
 *
 * @param setting The setting.
 * @param identifier Its identifier, as the panel is addressed.
 * @param text What the field holds.
 */
export function fileTypedText(setting: Setting, identifier: string, text: string): void {
  // A TEXT THE SETTING CANNOT HOLD is filed nowhere, and the reader is told why where it was typed.
  const refusal = refusalOf(setting, text);
  if (refusal !== null) {
    refusals += 1;
    sayRefusal(i18next.t(refusal.key, refusal.values ?? {}));
    panel.produce("setting", identifier);
    return;
  }
  // A VALUE TAKEN ENDS THE REFUSAL OF THE ONE BEFORE IT (`refusal-toast.ts`).
  dropRefusal();
  changeSetting(identifier, typedValue(setting, text));
  // REDRAWN THROUGH THE SEAM: the pending chip, the two value lines and the bottom bar all read the edit.
  panel.produce("setting", identifier);
}

// Why the text a setting's field holds was refused, under that field until the entry changes (`refusal-toast.ts`), and
// why the last save did not take the setting.
import type { ReactElement } from "react";
import { useStoreContent } from "../../lib/store-access";
import { fieldError } from "../../ui/variants";
import { savedRefusal } from "./state";
import { refusalAt } from "./refusal-toast";

/** The id the refused control names its sentence by: one setting's panel is open at a time. */
const REFUSAL_ID = "setting-field-refusal";

/** What a refused control says of itself to a reader that does not see the sentence. */
type RefusedControl = { "aria-invalid"?: true; "aria-describedby"?: string };

/**
 * The refusal standing at a setting's field, read again on every change of the store.
 *
 * @param identifier The setting's `<file>:<key>`.
 * @returns The sentence, null while nothing is refused, and what its control carries for it.
 */
export function useFieldRefusal(identifier: string): { refusal: string | null; control: RefusedControl } {
  useStoreContent((content) => content.version);
  const refusal = refusalAt(identifier);
  return { refusal, control: refusal === null ? {} : { "aria-invalid": true, "aria-describedby": REFUSAL_ID } };
}

/**
 * The sentence, on a line of its own under the control. No live region: the toast that says it too is one.
 *
 * @param props.refusal What `useFieldRefusal` answered.
 * @returns The sentence, or nothing.
 */
export function FieldRefusal({ refusal }: { refusal: string | null }): ReactElement | null {
  if (refusal === null) return null;
  return (
    <p id={REFUSAL_ID} className={`${fieldError()} m-0 basis-full min-w-0 [overflow-wrap:anywhere]`} data-part="field/refusal">
      {refusal}
    </p>
  );
}

/**
 * Why the last save did not take a setting, under its field: the page says it at its top alone, and the field, opened
 * again on the value it still holds, said nothing. It leaves when the setting is changed again.
 *
 * @param props.identifier The setting's `<file>:<key>`.
 * @returns The sentence, or nothing.
 */
export function NotSaved({ identifier }: { identifier: string }): ReactElement | null {
  useStoreContent((content) => content.version);
  const words = savedRefusal(identifier);
  return words === null ? null
    : <p className={`${fieldError()} m-0 [overflow-wrap:anywhere]`} data-part="field/not-saved">{words}</p>;
}

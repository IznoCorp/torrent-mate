// What the two acts on a secret DO — B-334 and B-335.
//
// Both carried `target: { toast: … }`. A panel action's `target` IS its `data-*`
// map (`ui/panel/contract.ts`) and `ui/panel` attaches no handler of its own, so
// what those two buttons emitted was a SENTENCE: nothing was written anywhere,
// and the operator's reading — « ne fait rien » — was exactly right. The worse
// half is the one that did not show: an interface that says a key was replaced
// over a replacement nobody made is NE-DOIT-PAS-1.
//
// A FILE OF ITS OWN beside the producer, on `journey-verbs.ts`'s pattern: a
// verb is behaviour, a producer is a function from the cache to a descriptor.
//
// AND THE VALUE IS READ AT THE MOMENT OF THE TAP. The input lives in the panel
// (`panel-secret-field.tsx`); nothing holds a copy of what was typed, so a
// secret exists in exactly one place between the keyboard and the layer.
import i18next from "i18next";
import { sharedQueryClient } from "../../lib/query-client";
import { registerVerb } from "../../lib/verbs";
import { closePanelOf, currentPanel } from "../../lib/panel-opening";
import { neverHeldWords } from "../../lib/unsent-words";
import { configurationStatusQuery, secretsQuery, writeSecret } from "./queries";
import { dialog, panel, toast, redraw } from "../../lib/shell-doors";
import { SETTINGS_STATE } from "./state";
import type { Secret } from "./types";

/** What the layer is asked, and what each outcome is called. */
type Act = "replace" | "remove";

/**
 * Writes one secret's value — or clears it — and says what happened.
 *
 * THE MESSAGE COMES FROM WHAT CAME BACK, never from the tap. A secret's write is
 * never held (`lib/write-holding.ts`): it lands, is refused, or throws with no
 * answer, and each of the three is said in its own words.
 *
 * Args:
 *     act: Which of the two was asked for.
 *     key: The secret's key.
 *     value: What to write — the empty string clears the key.
 */
async function writeTheKey(act: Act, key: string, value: string): Promise<void> {
  // A KEY THAT WAS ABSENT IS ADDED, not replaced: read at the tap, before the write defines it.
  const held = sharedQueryClient?.getQueryData<Secret[]>(secretsQuery.queryKey)?.find((one) => one.key === key);
  const said = act === "replace" && held?.defined === false ? "add" : act;
  // ONE WRITE OF A SECRET AT A TIME: a second tap while the first is out asks nothing.
  if (SETTINGS_STATE.writingSecrets.has(key)) return;
  // UNDER WAY FROM THE TAP: the panel is drawn again with its act busy (`panel-secret.ts`), and given back its
  // acts if the write fails. The field keeps what was typed through both.
  SETTINGS_STATE.writingSecrets.set(key, act);
  const tappedIn = currentPanel();
  panel?.redraw();
  try {
    await writeSecret(key, value);
    // THE SURFACES ARE RE-READ, because « posée » / « absente » is what the row
    // and the chip both draw and neither subscribes to a call. A refetch rather
    // than an invalidation for the panel's sake: a producer is a function from
    // the cache to a descriptor, so nothing is observing this key while the
    // panel is open (measured once already, `journey-verbs.ts`).
    await sharedQueryClient?.refetchQueries({ queryKey: secretsQuery.queryKey });
    await sharedQueryClient?.invalidateQueries({
      queryKey: configurationStatusQuery.queryKey });
    SETTINGS_STATE.writingSecrets.delete(key);
    // ONLY THIS SECRET'S PANEL: another one opened meanwhile keeps the value being typed in it.
    closePanelOf(tappedIn);
    redraw();
    toast?.show({ message: i18next.t(`verbs.secret.${said}Done`) });
  } catch (failure) {
    SETTINGS_STATE.writingSecrets.delete(key);
    panel?.redraw();
    // NEVER HELD: a secret does not sit in browser storage, so with no answer from the network nothing
    // was sent and nothing will be (the table, `lib/write-holding.ts`). The write may have been delivered
    // all the same, so the read is marked stale; marked, not asked now, the network being down.
    if (typeof (failure as { status?: unknown } | null)?.status !== "number") {
      await sharedQueryClient?.invalidateQueries({ queryKey: secretsQuery.queryKey, refetchType: "none" });
    }
    // A REFUSAL IS SAID BY ITS CODE when it carries one, else by the act's own words, and no answer by
    // the words of a write that was not sent.
    toast?.show({ message: neverHeldWords(failure, `verbs.secret.${said}Refused`) });
  }
}

/** What the reader has typed into the secret's own field, or the empty string. */
function typedKey(key: string): string {
  const field = document.querySelector<HTMLInputElement>(
    `#sheetin [data-part="secret/input"][data-secret-key="${CSS.escape(key)}"]`);
  return field?.value ?? "";
}

/**
 * Asks before cutting a provider for the household (B-335, §17).
 *
 * THE SENTENCE SAYS WHAT THE CONFIRMATION IS FOR rather than « êtes-vous
 * sûr ? »: the key goes for every
 * account of the household, and the provider stops answering until a new one is
 * entered. Cancelling leaves the key exactly where it was and says nothing —
 * a confirmation one can only tap through is a delay.
 */
function askToRemove(key: string, label: string): void {
  const translate = i18next.t.bind(i18next);
  dialog?.open({
    heading: translate("panels.secret.removeConfirmHeading", { provider: label }),
    body: [
      {
        type: "paragraph",
        runs: [{ text: translate("panels.secret.removeConfirmBody") }],
      },
    ],
    actions: [
      {
        text: translate("panels.secret.removeConfirmGo"),
        tone: "danger",
        target: { "data-confirm-remove-secret": key },
      },
      {
        text: translate("panels.secret.removeConfirmCancel"),
        tone: "ghost",
        dismiss: true,
      },
    ],
  });
}

/* THE THREE VERBS, declared at module evaluation and named once in
   `app/panel-contributions.ts`.

   THE CACHE IS REACHED THROUGH `window.__queries` rather than through a client
   handed in at boot, and that is this file's neighbour's own choice:
   `panel-setting.ts` invalidates through the same seam, one directory entry
   away, because a producer is called from a tap and has no hook to read a
   client from either. Taking one here would be a second door onto one cache
   inside one feature. */
registerVerb("replacesecret", (key) => {
  const typed = typedKey(key);
  // AN EMPTY FIELD IS NOT A REMOVAL. The layer clears a key on an empty value,
  // so sending one from here would turn « Remplacer » into « Retirer » with no
  // confirmation at all — the destructive act by the harmless door.
  if (!typed) {
    toast?.show({ message: i18next.t("verbs.secret.replaceEmpty") });
    return;
  }
  return writeTheKey("replace", key, typed);
});

registerVerb("removesecret", (key) => {
  // THE PROVIDER IS NAMED FROM THE LAYER, never from the panel's own heading:
  // the question names what is about to stop answering, and reading it off the
  // screen would make the sentence depend on how the panel happens to be drawn
  // at that moment.
  askToRemove(key, i18next.t(`settings.secrets.${key}`, { defaultValue: key }));
});

registerVerb("confirm-remove-secret", (key) => {
  dialog?.close();
  void writeTheKey("remove", key, "");
});

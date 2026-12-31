// A secret's panel — what a row of the Secrets rubric raises.
//
// It lives with Configuration because that is what makes it change: which keys
// exist, and whether each is set. A secret's VALUE is never read back and never
// drawn — the panel says the key is posed, never what it is worth — and that is
// the whole sentence its note carries.
//
// A PRODUCER IS NOT A HOOK: it is called from the click delegation, so it reads
// the query cache synchronously (invariant 10).
import { accountQuery, heldRights } from "../../lib/account";
import { icons } from "../../lib/shell-doors";
import i18next from "i18next";
import { registerProducer, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
import { secretsQuery } from "./queries";
import type { Secret } from "./types";
import { SETTINGS_STATE } from "./state";

// THE ICONS COME THROUGH THE ENGINE'S DRAWING SLICE, not by importing
// `app/icons.ts`, and it is invariant 8 that decides. `app/icons.ts` is outside
// `ui/` and `lib/`, so the fan-in ceiling applies to it — four features — and a
// producer per feature importing it directly walked it to five in one phase,
// which is « no god module » arriving exactly where the guard was aimed. Every
// other drawing helper in this tree comes through the same door
// (`lib/engine-drawing.ts`), it is the SAME object either way, and it dies with
// the engine — at which point `app/icons.ts` is the durable home and this line
// is the one that changes.

/**
 * Finds one secret among those the layer answered.
 *
 * Args:
 *     key: The secret's key, as the row spells it.
 *     cache: What the query cache holds.
 *
 * Returns:
 *     The secret, or null when the layer has not answered or does not carry it.
 */
function secretOf(key: string, cache: PanelCache): Secret | null {
  const secrets = cache.held<Secret[]>(secretsQuery.queryKey);
  return secrets?.find((secret) => secret.key === key) ?? null;
}

/**
 * Builds a secret's descriptor.
 *
 * Args:
 *     key: The secret's key.
 *     cache: What the query cache holds.
 *
 * Returns:
 *     The descriptor, or null for a key the layer does not carry.
 */
function secretPanel(key: string, cache: PanelCache): PanelDescriptor | null {
  const secret = secretOf(key, cache);
  if (secret === null) return null;
  const translate = i18next.t.bind(i18next);
  // WRITING IS A RIGHT (`configuration.write`), and the instance's forbidden
  // writes subtract it (ruling 23): read through the model, as every surface does.
  const readOnly = !heldRights().holds("configuration.write");
  // THE WRITE OF THIS SECRET THAT IS OUT, if one is (`secret-verbs.ts`).
  const writing = SETTINGS_STATE.writingSecrets.get(secret.key);
  return {
    title: translate(`settings.secrets.${secret.key}`, { defaultValue: secret.key }),
    meta: [{ m: secret.key }],
    puce: secret.defined
      ? ["success", translate("panels.secret.set")]
      : ["warning", translate("panels.secret.absent")],
    blocs: [
      // The chip closes the identity just above: the note keeps the panel's block gap from it.
      // WHAT THE NOTE KNOWS IS WHAT THE LAYER ANSWERED: « posée » is said of a key that is, never of an absent one.
      {
        type: "note",
        text: translate(secret.defined ? "panels.secret.neverReturned" : "panels.secret.absentNote"),
        spacedAbove: true,
      },
      // WHERE THE NEW KEY IS TYPED. Without it « Remplacer la valeur » had
      // nothing to replace the value WITH, which is half of why it was a
      // sentence and not an act (B-334).
      readOnly ? null : { type: "secretKey", key: secret.key },
      {
        type: "actions",
        actions: [
          readOnly
            ? {
                text: translate("panels.secret.readOnly"),
                icone: icons.x,
                desactive: true,
              }
            : {
                // B-334. This carried `target: { toast: … }` — a sentence, and
                // a sentence only: no layer written, no cache, no state. The
                // reader tapped and nothing at all happened, and had the
                // message landed it would have said « remplacée » over a
                // replacement nobody made (NE-DOIT-PAS-1).
                // AN ABSENT SECRET HAS NOTHING TO REPLACE: the act says what it does.
                // THE WRITE UNDER WAY IS SAID ON THE ACT THAT ASKED IT, which can ask nothing twice meanwhile.
                text: translate(writing === "replace" ? "panels.secret.writing"
                  : secret.defined ? "panels.secret.replace" : "panels.secret.define"),
                icone: icons.wrench,
                ton: "primary",
                target: { replacesecret: secret.key },
                desactive: writing !== undefined,
              },
          secret.defined
            ? {
                // B-335, and this one is DESTRUCTIVE: a key cut is a provider
                // that stops answering for every account of the household
                // (§17), which is NE-DOIT-PAS-6's case. It asks first, and the
                // question names what stops answering.
                text: translate(writing === "remove" ? "panels.secret.removing" : "panels.secret.removeKey"),
                icone: icons.trash,
                ton: "danger",
                target: { removesecret: secret.key },
                desactive: writing !== undefined,
              }
            : null,
          // « FERMER », as on every setting's panel: the act tapped and the handle were its only ways out.
          { text: translate("panels.setting.close"), target: { closesetting: secret.key } },
        ],
      },
    ],
  };
}

registerProducer("secret", {
  followsEvents: false, because: "a secret is being typed",
  produce: secretPanel,
  needs: () => [secretsQuery, accountQuery],
  holds: (key, cache) => secretOf(key, cache) !== null,
});

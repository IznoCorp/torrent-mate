// « Suivre cette actrice », « Suivre ce studio »: a follow rule, made or found among the account's own.
//
// IT IS THE RULES' OWN: new titles are proposed, nothing is downloaded without consent, and the same rule is the one
// « Acquisition » lists and sets.
import { useState, type ReactElement } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import type { Schemas } from "../../lib/contract-schemas";
import { RULES_ADDRESS, followRulesQuery, type FollowRule } from "../../lib/follow-rules";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { HELD, send } from "../../lib/query-client";
import { failureWords } from "../../lib/refusal";
import { screens, toast } from "../../lib/shell-doors";
import { sayWriteHeld } from "../../lib/say-write-failure";
import { undoable } from "../../lib/undo";
import { Icon } from "../../ui/icon";
import { actionButton } from "../../ui/variants";
import { wordAct } from "./variants";

/** What a rule of this page matches. */
export type RuleOn = { criterion: Schemas["FollowRule"]["criterion"]; value: string; name: string };

/**
 * The account's rule on a subject.
 *
 * @param rules Its rules, undefined while unread.
 * @param on The subject.
 * @returns The rule, null when it has none, undefined while unread.
 */
export function ruleOn(rules: readonly FollowRule[] | undefined, on: RuleOn): FollowRule | null | undefined {
  return rules === undefined ? undefined
    : rules.find((rule) => rule.criterion === on.criterion && rule.value === on.value) ?? null;
}

/**
 * The button, or what says the rule stands.
 *
 * @param props.on What the rule matches.
 * @param props.label What the button says.
 * @returns It; nothing while the rules are unread.
 */
export function RuleButton({ on, label }: { on: RuleOn; label: string }): ReactElement | null {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  const client = useQueryClient();
  const rules = useQuery(followRulesQuery);
  const [sending, setSending] = useState(false);
  const rule = ruleOn(rules.data, on);
  if (rule === undefined) return null;

  const refresh = () => client.invalidateQueries({ queryKey: [RULES_ADDRESS] });
  /** Creates the rule, and offers to take it back. */
  async function create(): Promise<void> {
    if (sending) return;
    setSending(true);
    try {
      const made = await send<FollowRule>("POST", RULES_ADDRESS, {
        // A director and a collection are films whatever is said (the server's own rule): the ask says so.
        criterion: on.criterion, value: on.value, label: on.name,
        kinds: on.criterion === "director" || on.criterion === "collection" ? "movie" : "both",
        sinceYear: null, autoPerWeek: null,
      });
      if (made === HELD) return sayWriteHeld();
      await refresh();
      if (made === undefined) return;
      toast?.show(undoable({
        said: t("screens.explore.rule.made", { name: on.name }),
        undone: t("screens.explore.rule.undone", { name: on.name }),
        undo: async () => {
          const end = await send("DELETE", `${RULES_ADDRESS}/${made.id}`);
          await refresh();
          return end === HELD ? "held" : "done";
        },
      }));
    } catch (failure) {
      toast?.show({ message: failureWords(failure) ?? t("screens.explore.rule.failed") });
    } finally {
      setSending(false);
    }
  }

  if (rule !== null) {
    return (
      <div data-part="explore/rule-stands">
        <p className="m-0 text-3 font-semibold">{t("screens.explore.rule.stands")}</p>
        <p className="m-0 mt-2 text-2 text-muted-foreground">{t("screens.explore.rule.hint")}</p>
        <button type="button" className={wordAct()} data-part="explore/rule-open" onClick={() => screens?.rule(rule.id)}>
          {t("screens.explore.rule.set")}
        </button>
      </div>
    );
  }
  return (
    <button type="button" className={`${actionButton({ kind: "cardFoot", size: "footer" })} min-h-[44px]`}
      data-part="explore/rule-follow" disabled={sending} aria-busy={sending || undefined} onClick={() => void create()}>
      <Icon paths={icons.plus} />
      {label}
    </button>
  );
}

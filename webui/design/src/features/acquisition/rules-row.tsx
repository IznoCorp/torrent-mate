// The door of « Suivis » to the follow rules, and how many titles they propose.
import type { ReactElement } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { useRights } from "../../lib/account";
import { followRulesQuery } from "../../lib/follow-rules";
import { TopicRow } from "../../ui/topic-row";

/**
 * The follow rules' row.
 *
 * WHILE THE RULES ARE NOT READ it is the same door with what a rule is for: it never says « none » of what it does
 * not know, and says so once the read failed.
 *
 * @returns The row; nothing for an account that may not request, whom the server refuses the rules.
 */
export function RulesRow(): ReactElement | null {
  const { t } = useTranslation();
  const mayRequest = useRights().holds("acquisition.request");
  const { data: rules, isError } = useQuery({ ...followRulesQuery, enabled: mayRequest });
  if (!mayRequest) return null;
  const proposed = rules?.reduce((sum, rule) => sum + rule.counts.proposed, 0) ?? 0;
  return (
    <TopicRow fit title={t("screens.rules.entry")}
      subtitle={rules === undefined && isError ? t("screens.rules.entryFailed")
        : rules === undefined || rules.length === 0 ? t("screens.rules.entryNone")
        : t("screens.rules.entryCount", { count: rules.length })}
      value={proposed === 0 ? undefined : t("screens.rules.toAnswer", { count: proposed })}
      target={{ "data-rules": "" }} />
  );
}

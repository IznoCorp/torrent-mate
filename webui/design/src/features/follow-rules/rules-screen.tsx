// « Règles de suivi » — the account's own rules, and the way to state one more.
import type { ReactElement } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { useRights } from "../../lib/account";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { followRulesQuery } from "../../lib/follow-rules";
import { bridge, screens } from "../../lib/shell-doors";
import { Icon } from "../../ui/icon";
import { SurfaceError, Reading } from "../../ui/state-surfaces";
import { TopicRow } from "../../ui/topic-row";
import {
  actionButton, backAction, body, emptyNote, factName, guidance, screen, screenBar, scrollport, section,
} from "../../ui/variants";
import { ruleLine } from "./rule-words";

/**
 * The rules' list.
 *
 * @returns The screen.
 */
export function RulesScreen(): ReactElement {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  const rights = useRights();
  const { data: rules, isError, error, refetch } = useQuery(followRulesQuery);
  return (
    <section className={screen({ open: true })} data-part="screen" data-open="" data-key="rules"
      aria-label={t("screens.rules.title")}>
      <div className={screenBar()} data-part="screen/bar">
        <button className={backAction()} data-part="screen/back" onClick={() => bridge.back()}>
          <Icon paths={icons.left} />
          {t("screens.rules.back")}
        </button>
      </div>
      <div className={scrollport()} data-part="viewport">
        <div className={body()} data-part="surface/body" data-region="screen-rules/body">
          <h1 className={factName()}>{t("screens.rules.title")}</h1>
          <p className={guidance()}>{t("screens.rules.lead")}</p>
          {rights.holds("acquisition.follow") ? (
            <button className={actionButton({ kind: "cardFoot", tone: "solid" })} data-part="rules/new"
              onClick={() => screens?.newRule()}>
              {t("screens.rules.new")}
            </button>
          ) : null}
          {rules === undefined ? (
            isError ? <SurfaceError subject={t("screens.rules.subject")} failure={error} onRetry={() => void refetch()} />
              : <Reading count={2} />
          ) : rules.length === 0 ? (
            <div className={emptyNote()} data-part="empty-state">
              <b>{t("screens.rules.emptyTitle")}</b>
              {t("screens.rules.emptyBody")}
            </div>
          ) : (
            <div className={section()} data-part="section">
              {rules.map((rule) => (
                <TopicRow key={rule.id} title={rule.label} subtitle={ruleLine(rule)}
                  value={rule.counts.proposed === 0 ? undefined : t("screens.rules.toAnswer", { count: rule.counts.proposed })}
                  target={{ "data-rule-open": String(rule.id) }} />
              ))}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}

// One title a rule matched: its poster opens its sheet, its foot answers the proposal.
//
// THE TITLE STANDS ALONE ON ITS LINES AND IS NEVER CUT (§ 12): what it is, and what it would weigh, come under it.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";

import { sizeOf } from "../../lib/byte-size";
import { posterArtwork, useEngineDrawing } from "../../lib/engine-drawing";
import { sheetLinkAttributes, providerAddress } from "../../lib/held-identity";
import { Card, CardBody, CardCaption, CardContent, CardPoster, CardSubtitle, CardTitle, CardTop } from "../../ui/card";
import { PosterArtwork } from "../../ui/poster";
import { actionButton } from "../../ui/variants";
import type { RuleMatch } from "./queries";
import { matchLine } from "./rule-words";
import { matchFoot } from "./variants";

/**
 * One title.
 *
 * @param props.match The title.
 * @param props.ruleId The rule, when it is stored: its answers are then offered.
 * @param props.asking Whether every proposal of the rule is being asked for.
 * @returns The card.
 */
export function MatchCard({ match, ruleId, asking = false }: {
  match: RuleMatch;
  ruleId?: number;
  asking?: boolean;
}): ReactElement {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  const sheet: Record<string, string> & { href?: string; draggable?: "false" } = providerAddress(match.ids, match.kind) === null ? {}
    : { "data-mediasheet": match.title, ...sheetLinkAttributes(match.ids, match.kind) };
  const facts = [
    match.estimatedBytes === null ? null : t("screens.rules.sizeAbout", { size: sizeOf(match.estimatedBytes) }),
    match.waiting ? t("screens.rules.waiting") : null,
    match.seasonsBeyond === null ? null : t("screens.rules.seasonsBeyond", { count: match.seasonsBeyond }),
    match.autoFailure === null ? null : t(`screens.rules.autoFailure.${match.autoFailure}`),
  ].filter((one) => one !== null);
  const target = `${ruleId}|${match.id}`;
  return (
    <Card data-rule-match={match.id} data-state={match.state}>
      <CardPoster as={sheet.href === undefined ? "button" : "a"} aria-label={t("screens.rules.openSheet", { title: match.title })} {...sheet}>
        <PosterArtwork artwork={posterArtwork(icons, match.poster, match.title, match.kind)} />
      </CardPoster>
      <CardContent>
        <CardTop>
          <CardBody as="span">
            <CardTitle>{match.title}</CardTitle>
            <CardSubtitle>{matchLine(match)}</CardSubtitle>
            {facts.length === 0 ? null : <CardCaption>{facts.join(" · ")}</CardCaption>}
            {match.automatic ? <CardCaption>{t("screens.rules.askedByItself")}</CardCaption> : null}
          </CardBody>
        </CardTop>
        {ruleId === undefined ? null : match.state === "proposed" ? (
          <div className={matchFoot()}>
            <button className={actionButton({ kind: "cardFoot", tone: "solid" })} data-part="card/foot"
              data-rule-request={target} disabled={asking}>
              {t("screens.rules.request")}
            </button>
            <button className={actionButton({ kind: "cardFoot" })} data-part="card/foot"
              data-rule-refuse={target} disabled={asking}>
              {t("screens.rules.refuse")}
            </button>
          </div>
        ) : match.state === "refused" ? (
          <div className={matchFoot()}>
            <button className={actionButton({ kind: "cardFoot" })} data-part="card/foot" data-rule-propose-again={target}>
              {t("screens.rules.proposeAgain")}
            </button>
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}

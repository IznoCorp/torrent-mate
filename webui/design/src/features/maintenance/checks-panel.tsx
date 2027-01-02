// One check's panel: what it looks for, its last result, the run of it alone, and the media it found fault with.
//
// A CHECK ONLY READS. It is asked as a blank run of the verification, so it moves, renames and deletes nothing, and no
// confirmation stands before it.
import { useState, type ReactElement } from "react";
import i18next from "i18next";
import { useQuery, type QueryClient } from "@tanstack/react-query";
import { accountQuery, heldRights } from "../../lib/account";
import { fly, flightOf, IN_FLIGHT } from "../../lib/acts-in-flight";
import { dayOf } from "../../lib/clock";
import type { Schemas } from "../../lib/contract-schemas";
import { sheetLinkAttributes } from "../../lib/held-identity";
import { read } from "../../lib/query-client";
import { panel, toast } from "../../lib/shell-doors";
import { marksUnbroken } from "../../lib/unbroken";
import { registerVerb } from "../../lib/verbs";
import { Opener } from "../../ui/opener";
import { registerBlock, registerProducer, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
import { SurfaceError } from "../../ui/state-surfaces";
import { actionButton, factActions, factDetail, factList, factName, factRow, factRowBody, ruleNote } from "../../ui/variants";
import { runFailureWords, sendCheck } from "./action-verbs";
import { CHECKS_KEY, checksQuery, useCheckReport } from "./checks-queries";
import { checkWords, resultWords, say } from "./checks-words";

declare module "../../ui/panel/contract" {
  interface PanelBlockMap {
    checkFindings: { check: string };
  }
}

/** The history, whose key a launched run is read under so its invalidation reaches it. */
const HISTORY = "/api/v1/pipeline/history";

/** How many findings are drawn before the rest is asked for. */
const DRAWN = 20;

/**
 * Where the interface keeps the run the last ask of a check named.
 *
 * @param check The check.
 * @returns The query key.
 */
const launchedKey = (check: string) => ["maintenance/check-launched", check];

/**
 * The name a check's ask goes by while it is out.
 *
 * @param check The check.
 * @returns It.
 */
const askOf = (check: string) => `check-run:${check}`;

/**
 * Builds a check's descriptor.
 *
 * @param check The check.
 * @param cache What the query cache holds, read synchronously.
 * @returns The descriptor, or null for a check the server did not answer.
 */
function checkPanel(check: string, cache: PanelCache): PanelDescriptor | null {
  const state = cache.held<Schemas["MaintenanceCheck"][]>(checksQuery.queryKey)?.find((one) => one.check === check);
  if (state === undefined) return null;
  const words = checkWords(check);
  const asked = flightOf(askOf(check)) !== undefined;
  const text = asked ? i18next.t("panels.maintenance.asked") : say(state.running ? "running" : "run");
  return {
    address: "check:" + check,
    title: words.title,
    meta: words.explanation,
    blocs: [
      {
        type: "faits",
        lignes: [
          { c: say("lastResult"), v: resultWords(state) },
          { c: say("lastRun"), v: state.checkedAt === null ? "—" : dayOf(state.checkedAt) },
        ],
      },
      state.unread > 0 ? { type: "note", text: [say("unread", { count: state.unread })] } : null,
      // RUNNING IS A WRITE OF THE QUEUE (`pipeline.control`): an account without it reads the result alone.
      !heldRights().holds("pipeline.control") ? null : {
        type: "actions",
        actions: [asked || state.running ? { text, desactive: true } : { text, ton: "solid", target: { checkrun: check } }],
      },
      { type: "checkFindings", check, grows: true },
    ],
  };
}

/**
 * One medium a check found fault with, and the way to its sheet.
 *
 * @param props.medium The finding.
 * @returns The row.
 */
function Finding({ medium }: { medium: Schemas["MaintenanceCheckReport"]["media"][number] }): ReactElement {
  return (
    <li className={factRow()} data-part="maintenance/check-finding">
      <div className={factRowBody()}>
        <span className={factName({ wraps: true })}>
          {marksUnbroken(medium.year === null ? medium.title : `${medium.title} (${medium.year})`)}
        </span>
        {medium.ref === null ? (
          <span className={factDetail()}>{say("unidentified")}</span>
        ) : (
          <div className={factDetail()}>
            <div className={factActions()}>
              <Opener
                className={actionButton({ kind: "panelAction", tone: "plain" })}
                data-mediasheet={medium.title}
                {...sheetLinkAttributes({ [medium.ref.provider]: medium.ref.providerId }, medium.kind)}
              >
                {say("sheet")}
              </Opener>
            </div>
          </div>
        )}
      </div>
    </li>
  );
}

/**
 * Says that the run just asked did not end well: the result above is then the one before it.
 *
 * @param props.check The check.
 * @returns The sentence, or nothing.
 */
function LaunchedFailure({ check }: { check: string }): ReactElement | null {
  const { data: uid } = useQuery({ queryKey: launchedKey(check), queryFn: async () => null as string | null, staleTime: Infinity });
  const { data: run } = useQuery({
    queryKey: [HISTORY, uid],
    queryFn: async () => read<Schemas["RunDetail"]>(`${HISTORY}/${uid}`),
    enabled: uid != null,
  });
  const failed = run?.outcome === "error" || run?.outcome === "killed";
  return failed ? <SurfaceError tone="danger" part="maintenance/check-failed">{say("failed")}</SurfaceError> : null;
}

/**
 * The media a check found fault with.
 *
 * @param props.check The check.
 * @returns The list; before it ever ran, nothing.
 */
function Findings({ check }: { check: string }): ReactElement {
  const report = useCheckReport(check);
  const [drawn, setDrawn] = useState(DRAWN);
  const media = report.data?.media ?? [];
  return (
    <div data-part="maintenance/check-findings">
      <LaunchedFailure check={check} />
      {report.data === undefined && report.isError
        ? <SurfaceError subject={say("errorSubject")} failure={report.error ?? undefined} /> : null}
      {report.data !== undefined && media.length === 0 ? (
        <p className={ruleNote()}>{say(report.data.checkedAt === null ? "neverHint" : "noFinding")}</p>
      ) : null}
      {media.length === 0 ? null : (
        <ol className={factList()}>
          {media.slice(0, drawn).map((medium) => (
            <Finding key={medium.ref === null ? `${medium.title}:${medium.year}` : `${medium.kind}:${medium.ref.provider}:${medium.ref.providerId}`}
              medium={medium} />
          ))}
        </ol>
      )}
      {media.length > drawn ? (
        <button type="button" className={actionButton({ kind: "panelAction", tone: "plain" })} onClick={() => setDrawn(drawn + DRAWN)}>
          {say("more", { count: media.length - drawn })}
        </button>
      ) : null}
    </div>
  );
}

/**
 * Asks the server for one run of a check, and reads the checks again so the panel says it runs.
 *
 * @param client The cache.
 * @param check The check.
 */
async function askRun(client: QueryClient, check: string): Promise<void> {
  try {
    const answered = await sendCheck(check);
    if (answered === "held") {
      toast?.show({ message: say("held") });
      return;
    }
    client.setQueryData(launchedKey(check), answered.uid);
    toast?.show({ message: say("queued") });
    await client.refetchQueries({ queryKey: CHECKS_KEY });
  } catch (failure) {
    toast?.show({ message: runFailureWords(failure) });
  }
}

/**
 * Declares the checks' verbs to the tap registry.
 *
 * @param client The cache the panel reads.
 */
export function installCheckVerbs(client: QueryClient): void {
  registerVerb("checkopen", (check) => panel.produce("check", check));
  registerVerb("checkrun", async (check) => {
    const flown = fly(askOf(check), check, () => askRun(client, check));
    // THE PANEL IS DRAWN AGAIN AT THE TAP AND AT THE ANSWER: its button reads the flight.
    panel?.redraw();
    if ((await flown) !== IN_FLIGHT) panel?.redraw();
  });
}

registerProducer("check", {
  followsEvents: true,
  produce: checkPanel,
  needs: () => [checksQuery, accountQuery],
  holds: (check, cache) =>
    cache.held<Schemas["MaintenanceCheck"][]>(checksQuery.queryKey)?.some((one) => one.check === check) === true,
});

// KEYED BY THE CHECK: another check's panel is another list, drawn from its start.
registerBlock("checkFindings", (block) => <Findings key={block.check} check={block.check} />);

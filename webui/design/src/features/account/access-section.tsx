// « Accès pour un assistant », in Profil — the account lets an assistant act for it through the MCP server
// (the operator, 2027-01-02: « un serveur MCP complet pour TorrentMate qui permet de faire TOUT ce que fait
// TorrentMate »).
//
// EVERY ACCOUNT, no right of its own: an access never does more than its account, and reads only unless asked
// otherwise. An Admin reads and revokes every account's.
//
// THE KEY IS SHOWN ONCE, right after its creation, and held by this component alone.
//
// The rows are the account page's own (`actionRow`, as « Appareils connectés »), the form its small form.
import { useState, type FormEvent, type ReactElement } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { momentOf } from "../../lib/clock";
import { onceAGesture } from "../../lib/one-gesture";
import { read } from "../../lib/query-client";
import { ACCESSES_KEY } from "../../lib/query-keys";
import { neverHeldWords } from "../../lib/unsent-words";
import { actionButton, factsPanel, guidance, keyValueRow, loadError, loadErrorAction, qualityHint, section, sectionHeading, settingRow, surfaceError } from "../../ui/variants";
import { createAccess, LIFETIMES, WORDS, type Access, type Accesses } from "./access-acts";
import { accessSecret, accountField, accountForm, actionRow } from "./variants";

/**
 * The account's accesses, read from the server.
 *
 * @returns The query.
 */
export function useAccesses() {
  return useQuery({
    queryKey: ACCESSES_KEY,
    queryFn: () => read<Accesses>("/api/v1/auth/assistant-accesses"),
  });
}

/**
 * A value to take elsewhere: shown whole, and copied by a press.
 *
 * @param props.value The value.
 * @param props.part The block's `data-part`.
 * @returns The value and its button.
 */
function Copyable({ value, part }: {
  /** The value. */
  value: string;
  /** The block's `data-part`. */
  part: string;
}): ReactElement {
  const { t } = useTranslation();
  const [copied, setCopied] = useState(false);
  return (
    <>
      <code className={accessSecret()} data-part={part}>{value}</code>
      {/* Where the browser gives no clipboard, the value above is selected by hand. */}
      <button type="button" className={actionButton({ kind: "panelAction" })} data-part={`${part}-copy`}
        onClick={() => void navigator.clipboard?.writeText(value).then(() => setCopied(true), () => setCopied(false))}>
        {t(copied ? `${WORDS}.copied` : `${WORDS}.copy`)}
      </button>
    </>
  );
}

/**
 * One access: its name, what it may do, until when, its last use, and « Révoquer ».
 *
 * @param props.access The access.
 * @param props.still Whether every block above has landed: the button is pressed from then on.
 * @returns The row.
 */
function AccessLine({ access, still }: { access: Access; still: boolean }): ReactElement {
  const { t } = useTranslation();
  return (
    <div className={`${keyValueRow()} ${settingRow()} ${actionRow()}`} data-part="profile/access" data-access={access.id}>
      <div className="min-w-0">
        <div className="font-semibold break-words">{access.name}</div>
        {access.account ? <div className={qualityHint()}>{t(`${WORDS}.of`, { name: access.account.name })}</div> : null}
        <div className={qualityHint()}>{t(`${WORDS}.reach.${access.reach}`)}</div>
        <div className={qualityHint()}>
          {t(access.expired ? `${WORDS}.expired` : `${WORDS}.until`, { moment: momentOf(access.expiresAt) })}
        </div>
        <div className={qualityHint()}>
          {access.lastUsedAt === undefined ? t(`${WORDS}.neverUsed`) : t(`${WORDS}.lastUsed`, { moment: momentOf(access.lastUsedAt) })}
        </div>
      </div>
      <button type="button" className={`${actionButton({ kind: "panelAction" })}${still ? "" : " invisible"}`}
        data-part="profile/access-revoke" data-access-revoke={access.id} disabled={!still}>
        {t(`${WORDS}.revoke`)}
      </button>
    </div>
  );
}

/**
 * The form of a new access, and the key it answered.
 *
 * @returns The form.
 */
function NewAccess(): ReactElement {
  const { t } = useTranslation();
  const [state, setState] = useState<{ kind: "rest" } | { kind: "sending" } | { kind: "made"; key: string } | { kind: "refused"; words: string }>({ kind: "rest" });

  async function submit(form: HTMLFormElement): Promise<void> {
    const fields = new FormData(form);
    const name = String(fields.get("name") ?? "").trim();
    if (!name) return setState({ kind: "refused", words: t(`${WORDS}.unnamed`) });
    setState({ kind: "sending" });
    const made = await createAccess({
      name,
      reach: fields.get("reach") === "full" ? "full" : "read",
      days: Number(fields.get("days")),
    });
    if ("key" in made) {
      form.reset();
      return setState({ kind: "made", key: made.key });
    }
    setState({ kind: "refused", words: neverHeldWords(made.problem, `${WORDS}.refused`) });
  }

  return (
    <form className={accountForm()} data-part="profile/access-form" noValidate onSubmit={(event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      const form = event.currentTarget;
      void onceAGesture("assistant-access", () => submit(form));
    }}>
      {state.kind === "made" ? (
        <div className={section()} role="status" data-part="profile/access-made">
          <p className={guidance()}>{t(`${WORDS}.once`)}</p>
          <Copyable value={state.key} part="profile/access-key" />
          <button type="button" className={actionButton({ kind: "panelAction" })} data-part="profile/access-done"
            onClick={() => setState({ kind: "rest" })}>{t(`${WORDS}.done`)}</button>
        </div>
      ) : null}
      <label>
        {t(`${WORDS}.name`)}
        <input className={accountField()} name="name" type="text" maxLength={80} autoComplete="off" required />
      </label>
      <label>
        {t(`${WORDS}.reachLabel`)}
        <select className={accountField()} name="reach" defaultValue="read">
          <option value="read">{t(`${WORDS}.reach.read`)}</option>
          <option value="full">{t(`${WORDS}.reach.full`)}</option>
        </select>
      </label>
      <label>
        {t(`${WORDS}.lifetime`)}
        <select className={accountField()} name="days" defaultValue="90">
          {LIFETIMES.map((days) => <option key={days} value={days}>{t(`${WORDS}.days`, { count: days })}</option>)}
        </select>
      </label>
      {state.kind === "refused" ? (
        <p className={surfaceError({ tone: "danger" })} role="status" data-part="profile/access-refusal">{state.words}</p>
      ) : null}
      <button className={actionButton({ kind: "cardFoot", tone: "solid" })} type="submit" data-part="profile/access-create"
        disabled={state.kind === "sending"}>
        {t(state.kind === "sending" ? `${WORDS}.creating` : `${WORDS}.create`)}
      </button>
    </form>
  );
}

/**
 * The « Accès pour un assistant » section.
 *
 * @param props.still Whether every block above it, and its own read, have landed.
 * @returns The section.
 */
export function AccessSection({ still }: { still: boolean }): ReactElement {
  const { t } = useTranslation();
  const read_ = useAccesses();
  const answer = read_.data;
  const state = read_.isError ? "failed" : answer === undefined ? "loading" : !answer.enabled ? "off" : answer.accesses.length === 0 ? "none" : "list";
  return (
    <section className={section()} data-part="profile/assistant" data-state={state}>
      <h2 className={sectionHeading()} data-part="heading">{t(`${WORDS}.heading`)}</h2>
      <p className={guidance()}>{t(`${WORDS}.intro`)}</p>
      {state === "loading" ? <p className={qualityHint()} role="status">{t(`${WORDS}.loading`)}</p> : null}
      {state === "failed" ? (
        <div className={loadError()} role="alert">
          <b>{t(`${WORDS}.loadFailed`)}</b>
          <button type="button" className={loadErrorAction()} onClick={() => void read_.refetch()}>{t(`${WORDS}.retry`)}</button>
        </div>
      ) : null}
      {state === "off" ? <p className={guidance()} data-part="profile/assistant-off">{t(`${WORDS}.off`)}</p> : null}
      {answer && answer.accesses.length > 0 ? (
        <div className={factsPanel()} data-part="panel">
          {answer.accesses.map((access) => <AccessLine key={access.id} access={access} still={still} />)}
        </div>
      ) : null}
      {state === "none" ? <p className={qualityHint()} data-part="profile/assistant-none">{t(`${WORDS}.none`)}</p> : null}
      {answer?.enabled ? (
        <>
          <p className={guidance()}>{t(`${WORDS}.address`)}</p>
          <Copyable value={`${globalThis.location?.origin ?? ""}${answer.path}`} part="profile/assistant-address" />
          <p className={qualityHint()} data-part="profile/assistant-howto">{t(`${WORDS}.howTo`)}</p>
          <NewAccess />
        </>
      ) : null}
    </section>
  );
}

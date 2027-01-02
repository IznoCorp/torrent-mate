// « Appareils connectés », in Profil — where the account is signed in, and what it was told of its
// latest sign-ins.
//
// The operator's ruling Q4 A (2026-10-06): a Plex sign-in can be phished, so every account sees its
// live sessions and ends the ones it does not recognise; a new session is told in the application
// (and by push). Both are the ACCOUNT'S OWN acts — no right, like its language and its switches.
//
// THE CURRENT SESSION IS NAMED AND NEVER OFFERED « Mettre fin » (signing out is the page's own
// button): the server refuses it too (`session.current`). Every other session carries one, and it
// asks first — a confirmation that names the device — because ending a session cannot be undone.
// The end is the registered verb `session-end` (`session-end.ts`).
//
// THE DEVICE IN HAND AND THE FEW LAST USED ARE SHOWN, the rest behind « Voir les n autres »: an account signed in sixty
// times had a page of sixty rows. Every one of them can still be ended, in the fold.
//
// WHILE THE LIST IS READ, THE ROOM OF THE DEVICE IN HAND IS KEPT. How many rows follow is not known before the answer:
// « Mettre fin » and « Tout marquer comme lu » are drawn once every block above them has landed (`late-blocks.ts`).
//
// THE STATES ARE NAMED in `variants.ts`: loading, the list, only the current
// session, one being ended, a refusal, and the network down (the end is HELD by the outbox and
// said so, never shown as done).
//
// THE NOTICES SIT UNDER THE LIST, newest first, an unread one distinguished. They are marked read
// by the account's own press, « Tout marquer comme lu », which names the newest notice it saw: one
// raised meanwhile is not marked unseen. THEIR STATES ARE NAMED TOO — being read, failed to read
// (with a retry), none to report, the mark being written, refused, or HELD offline (said, and the
// button off so the mark is not queued twice) — because nothing happens in silence.
import { useEffect, useState, type ReactElement } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { momentOf } from "../../lib/clock";
import { typesReceivedBy } from "../../lib/notification-rights";
import { HELD, read, send } from "../../lib/query-client";
import { Chip } from "../../ui/chip";
import { Disclosure } from "../../ui/disclosure";
import { AwaitedRoom } from "../../ui/state-surfaces";
import { actionButton, factsPanel, guidance, keyValueRow, loadError, loadErrorAction, qualityHint, section, sectionHeading, settingRow, surfaceError } from "../../ui/variants";
import { endedSince, useStateFacts } from "./notice-state";
import { noticeInWords } from "./notice-words";
import { useAccount } from "./queries";
import { forgetEndings, useEndings, WORDS, type Ending } from "./session-end";
import { shownAndFolded } from "./sessions-shown";
import { actionRow, noticeRow, noticesSection, sessionRow, sessionsSection } from "./variants";
import type { components } from "../../contract/types";
import { onceAGesture } from "../../lib/one-gesture";
import { NOTICES_KEY, SESSIONS_KEY } from "../../lib/query-keys";

type OwnSession = components["schemas"]["OwnSession"];
type Notice = components["schemas"]["Notice"];

/**
 * The account's live sessions, read from the server.
 *
 * @returns The query.
 */
function useOwnSessions() {
  return useQuery({
    queryKey: SESSIONS_KEY,
    queryFn: () => read<{ sessions: OwnSession[] }>("/api/v1/auth/sessions"),
  });
}

/**
 * The account's notices, read from the server.
 *
 * @returns The query.
 */
function useNotices() {
  return useQuery({
    queryKey: NOTICES_KEY,
    queryFn: () => read<{ notices: Notice[] }>("/api/v1/notices"),
  });
}

/**
 * What the row of the device in hand says.
 *
 * @param props.device The device's name.
 * @returns The row's words.
 */
function CurrentSession({ device }: {
  /** The device's name. */
  device: string;
}): ReactElement {
  const { t } = useTranslation();
  return (
    <>
      <div className="font-semibold">{device}</div>
      <div className="my-1 flex"><Chip tone="success" label={t(`${WORDS}.current`)} /></div>
      <div className={qualityHint()}>{t(`${WORDS}.inUse`)}</div>
    </>
  );
}

/**
 * What the row of another device says.
 *
 * @param props.device The device's name.
 * @param props.lastSeenAt When it was last seen, epoch seconds.
 * @returns The row's words.
 */
function OtherSession({ device, lastSeenAt }: Pick<OwnSession, "device" | "lastSeenAt">): ReactElement {
  const { t } = useTranslation();
  return (
    <>
      <div className="font-semibold">{device ?? t(`${WORDS}.unknownDevice`)}</div>
      <div className={qualityHint()}>{t(`${WORDS}.lastSeen`, { moment: momentOf(lastSeenAt) })}</div>
    </>
  );
}

/**
 * One session: the device, where its end stands, and « Mettre fin » where it can be ended.
 *
 * @param props.session The session.
 * @param props.ending Where its end stands, if one was asked.
 * @param props.still Whether every block above the list has landed.
 * @returns The row.
 */
function SessionLine({ session, ending, still }: { session: OwnSession; ending: Ending | undefined; still: boolean }): ReactElement {
  const { t } = useTranslation();
  const rowState = session.current ? "current" : (ending?.kind ?? "rest");
  return (
    <div className={`${keyValueRow()} ${settingRow()} ${actionRow()} ${sessionRow({ state: rowState })}`}
      data-part="profile/session" data-session-state={rowState} data-current={session.current || undefined}>
      <div className="min-w-0">
        {/* THE INSTANT SERVED IS THE LAST TOKEN RENEWAL, written at most once an hour, never the last
            request: the device in hand is in use now, and another device's instant is approximate. */}
        {session.current ? <CurrentSession device={session.device ?? t(`${WORDS}.unknownDevice`)} /> : <OtherSession {...session} />}
        {ending?.kind === "held" ? (
          <div className={qualityHint()} role="status" data-part="profile/session-held">{t(`${WORDS}.held`)}</div>
        ) : null}
        {ending?.kind === "refused" ? (
          <p className={surfaceError({ tone: "danger" })} role="status" data-part="profile/session-refusal">
            {ending.words}
          </p>
        ) : null}
      </div>
      {session.current || ending?.kind === "held" ? null : !still ? (
        <button type="button" className={`${actionButton({ kind: "panelAction" })} invisible`} disabled aria-hidden="true">{t(`${WORDS}.end`)}</button>
      ) : (
        <button type="button" className={actionButton({ kind: "panelAction" })} data-part="profile/session-end"
          data-session-end={session.id} disabled={ending?.kind === "ending"}>
          {t(ending?.kind === "ending" ? `${WORDS}.ending` : `${WORDS}.end`)}
        </button>
      )}
    </div>
  );
}

/**
 * Whether everything this section reads has answered or failed: the sessions, the notices, and the state they tell of.
 *
 * @returns True once nothing of it is awaited.
 */
export function useSessionsRead(): boolean {
  const sessions = useOwnSessions();
  const notices = useNotices();
  const { awaited } = useStateFacts(notices.data?.notices ?? []);
  return !sessions.isPending && !notices.isPending && !awaited;
}

/**
 * The « Appareils connectés » section.
 *
 * @param props.still Whether every block above the section has landed: « Mettre fin » is drawn from then on.
 * @param props.landed Whether the section's own reads have landed too: « Tout marquer comme lu » is drawn from then on.
 * @returns The section.
 */
export function SessionsSection({ still, landed }: { still: boolean; landed: boolean }): ReactElement {
  const { t } = useTranslation();
  const sessions = useOwnSessions();
  const endings = useEndings();
  // A visit starts from the server's list: an end still held when Profil was left is not carried over.
  useEffect(() => forgetEndings, []);

  const { shown, folded } = shownAndFolded(sessions.data?.sessions ?? []);
  const others = shown.filter((one) => !one.current);
  const state = sessions.isError ? "failed" : sessions.data === undefined ? "loading" : others.length === 0 ? "only-current" : "list";

  return (
    <section className={sessionsSection()} data-part="profile/sessions" data-state={state}>
      <div className={section()}>
      <h2 className={sectionHeading()} data-part="heading">{t(`${WORDS}.heading`)}</h2>
      <p className={guidance()} data-part="profile/sessions-guidance">{t(`${WORDS}.intro`)}</p>
      {state === "loading" ? (
        <>
          <div className={factsPanel()} data-part="panel">
            <div className={`${keyValueRow()} ${settingRow()} ${actionRow()}`} data-part="profile/session-awaited">
              <div className="min-w-0"><AwaitedRoom><CurrentSession device={t(`${WORDS}.unknownDevice`)} /></AwaitedRoom></div>
            </div>
          </div>
          <p className={qualityHint()} role="status" data-part="profile/sessions-loading">{t(`${WORDS}.loading`)}</p>
        </>
      ) : null}
      {state === "failed" ? (
        <div className={loadError()} role="alert" data-part="profile/sessions-failed">
          <b>{t(`${WORDS}.loadFailed`)}</b>
          <button type="button" className={loadErrorAction()} onClick={() => void sessions.refetch()}>{t(`${WORDS}.retry`)}</button>
        </div>
      ) : null}
      {sessions.data ? (
        <div className={factsPanel()} data-part="panel">
          {shown.map((session) => <SessionLine key={session.id} session={session} ending={endings[session.id]} still={still} />)}
        </div>
      ) : null}
      {folded.length > 0 ? (
        <Disclosure data-part="profile/sessions-fold" summary={t(`${WORDS}.seeOthers`, { count: folded.length })}>
          <div className={factsPanel()} data-part="panel">
            {folded.map((session) => <SessionLine key={session.id} session={session} ending={endings[session.id]} still={still} />)}
          </div>
        </Disclosure>
      ) : null}
      {state === "only-current" ? (
        <p className={qualityHint()} data-part="profile/sessions-only-current">{t(`${WORDS}.onlyCurrent`)}</p>
      ) : null}
      </div>
      <NoticesList landed={landed} />
    </section>
  );
}

/**
 * The notices of the account (a new sign-in, a system notice such as a refused supervisor boot), the
 * unread ones distinguished and marked read by a press.
 *
 * @param props.landed Whether every block above the press has landed: until then its place is kept, inert.
 * @returns The block, in the state the read and the mark are in.
 */
export function NoticesList({ landed }: { landed: boolean }): ReactElement {
  const { t } = useTranslation();
  const client = useQueryClient();
  // WHAT THE ACCOUNT IS SENT, by its role alone as the server reads it: an instance that forbids following still
  // tells of the titles followed before.
  const account = useAccount().data;
  const sent = account === undefined ? [] : typesReceivedBy(account);
  const holds = ["signIns", ...(sent.includes("system.disk_full") ? ["machine"] : []),
    ...(sent.includes("acquisition.arrived") ? ["replaced"] : []),
    ...(sent.some((type) => !type.startsWith("system.") && type !== "account.sign_in") ? ["elsewhere"] : [])];
  const notices = useNotices();
  const [marking, setMarking] = useState<"rest" | "marking" | "failed">("rest");
  // THE NEWEST NOTICE A HELD MARK COVERS: once those are read, one raised since can be marked in its turn.
  const [heldUpTo, setHeldUpTo] = useState(0);
  const list = notices.data?.notices ?? [];
  const facts = useStateFacts(list);
  const unread = list.filter((one) => one.readAt === undefined);
  const held = unread.some((one) => one.id <= heldUpTo);
  const state = notices.isError ? "failed"
    : notices.data === undefined ? "loading"
      : list.length === 0 ? "empty"
        : marking === "marking" ? "marking"
          : marking === "failed" ? "mark-failed"
            : held ? "held"
              : "list";
  // THE NEWEST NOTICE THE ACCOUNT SAW: one raised after it has a higher id and stays unread.
  const newest = Math.max(0, ...list.map((one) => one.id));

  async function markAll(): Promise<void> {
    // ONE WRITE AT A TIME: a press while one is asked or held queues nothing more.
    if (marking === "marking" || held) return;
    setMarking("marking");
    try {
      const answer = await send("POST", "/api/v1/notices/read", { upTo: newest });
      setMarking("rest");
      // HELD offline: the mark is not done and is not shown as done; a refetch would only put the
      // unread marks back over it, so none is asked and the button stays off.
      if (answer === HELD) return setHeldUpTo(newest);
      await client.invalidateQueries({ queryKey: NOTICES_KEY });
    } catch {
      setMarking("failed");
    }
  }

  return (
    <div className={`${noticesSection({ state })} ${section()}`} data-part="profile/notices" data-state={state} data-unread={unread.length}>
      <h3 className={sectionHeading()} data-part="heading">{t(`${WORDS}.notices.heading`)}</h3>
      {/* WHAT THE LIST HOLDS, said: the machine's alerts pushed to the devices are kept in it (a reader who
          received « disque plein » looked for it here), the acquisition and tracker pushes are not. Each sentence is
          for those its notices reach: a guest read of alerts and of follows they never have. */}
      <p className={qualityHint()} data-part="profile/notices-holds">
        {holds.map((one) => t(`${WORDS}.notices.holds.${one}`)).join(" ")}
      </p>
      {state === "loading" ? (
        <p className={qualityHint()} role="status" data-part="profile/notices-loading">{t(`${WORDS}.notices.loading`)}</p>
      ) : null}
      {state === "failed" ? (
        <div className={loadError()} role="alert" data-part="profile/notices-failed">
          <b>{t(`${WORDS}.notices.loadFailed`)}</b>
          <button type="button" className={loadErrorAction()} onClick={() => void notices.refetch()}>{t(`${WORDS}.retry`)}</button>
        </div>
      ) : null}
      {state === "empty" ? (
        <p className={qualityHint()} data-part="profile/notices-none">{t(`${WORDS}.notices.none`)}</p>
      ) : null}
      {list.length > 0 ? (
        <div className={factsPanel()} data-part="panel">
          {list.map((notice) => {
            // A NOTICE OF A STATE OUTLIVES IT: where the application reads that it ended, the row says so.
            const ended = endedSince(notice, facts);
            return (
            <div key={notice.id} className={`${keyValueRow()} ${noticeRow({ unread: notice.readAt === undefined })}`}
              data-part="profile/notice" data-notice-code={notice.code} data-unread={notice.readAt === undefined || undefined}>
              <div className="min-w-0">
                <div>{noticeInWords(notice)}</div>
                <div className={qualityHint()}>{momentOf(notice.createdAt)}</div>
                {ended === null ? null : <div className={qualityHint()} data-part="profile/notice-ended">{ended}</div>}
              </div>
              {notice.readAt === undefined ? <Chip tone="info" label={t(`${WORDS}.notices.new`)} /> : null}
            </div>
            );
          })}
        </div>
      ) : null}
      {state === "mark-failed" ? (
        <p className={surfaceError({ tone: "danger" })} role="status" data-part="profile/notices-refusal">
          {t(`${WORDS}.notices.markFailed`)}
        </p>
      ) : null}
      {state === "held" ? (
        <p className={qualityHint()} role="status" data-part="profile/notices-held">{t(`${WORDS}.notices.held`)}</p>
      ) : null}
      {unread.length > 0 && !landed ? (
        <AwaitedRoom><div className={actionButton({ kind: "cardFoot" })}>{t(`${WORDS}.notices.markAll`)}</div></AwaitedRoom>
      ) : unread.length > 0 ? (
        <button type="button" className={actionButton({ kind: "cardFoot" })} data-part="profile/notices-mark"
          disabled={state === "marking" || state === "held"} onClick={() => void onceAGesture("notices-read", markAll)}>
          {t(state === "marking" ? `${WORDS}.notices.marking` : `${WORDS}.notices.markAll`)}
        </button>
      ) : null}
    </div>
  );
}

// What a surface shows when it has nothing to show yet, or nothing at all.
//
// ONE DERIVATION PER QUESTION (§13 of the constitution). Eight surfaces are
// about to be wired to a query cache and every one of them needs a skeleton and
// an error surface; eight implementations of the same two is how two surfaces
// come to answer one question differently, and the operator sees two truths.
//
// IT KNOWS NO DOMAIN (invariants 7 and 10). It takes what it renders — how many
// placeholders, what could not be loaded, what to do about it — and it never
// asks which surface is asking.
//
// WHY THE ERROR SURFACE IS A COMPONENT AT ALL, and it is not tidiness. The
// library drew it by asking the ENGINE for a string and handing it to
// `dangerouslySetInnerHTML`: the markup, the French and the retry all lived in
// `surfErrInner`, in `engine/legacy.js@c0a5062ac`. That is the engine reaching into a converted
// surface, and D5 says its share dies with the surface that stops needing it.
// Nothing draws it from a string any more.
//
// THE RETRY STAYS DELEGATED until a surface has a query to re-ask. See the
// note on `SurfaceError`: a callback was written here and taken back in the
// same phase, because it made a component write a server-state key.
import type { Unread } from "../lib/unread";
import { useSyncExternalStore, type ReactElement, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { failureWords } from "../lib/refusal";
import { readCondition, subscribeToCondition } from "../lib/relay-condition";
import { awaitedRoom, guidance, skeleton, skeletonLine, surfaceError } from "./variants";

/**
 * The placeholders a surface shows while its data is in flight.
 *
 * THE MARKUP IS THE ONE THE ENGINE DREW, kept to the character. `sk` carries the shimmer,
 * `data-skeleton` names it, and `tile` against `skcard` is
 * the difference between a gallery cell and a list row. Re-deriving any of that
 * here would move a rectangle, for no reason at all.
 */
export function Skeletons({
  count,
  shape,
}: {
  /** How many placeholders. */
  count: number;
  /** Which shape: a gallery cell, or a list row. */
  shape: "tile" | "card";
}): ReactElement {
  return (
    <>
      {Array.from({ length: count }, (_, index) => (
        <div
          key={index}
          className={skeleton({ shape })}
          data-skeleton=""
          data-part={shape === "tile" ? "tile" : undefined}
        />
      ))}
    </>
  );
}

/**
 * A block whose read is out, SAID as well as drawn: its placeholders under « Lecture en cours… ».
 *
 * A heading over an empty box reads as « nothing here », and a grey bar alone as a decoration.
 */
export function Reading({ count = 1 }: {
  /** How many placeholders stand for the answer. */
  count?: number;
}): ReactElement {
  const { t } = useTranslation();
  return (
    <div className="flex flex-col gap-3" data-part="surface/reading" role="status">
      <p className={guidance()}>{t("surfaces.reading")}</p>
      <Skeletons count={count} shape="card" />
    </div>
  );
}

/**
 * One line of placeholder where a sentence will go, while its read is in flight.
 *
 * A PART, NEVER A BLOCK: it stands inside the element that will carry the
 * answer, so the screen's blocks are the same blocks at every instant and a
 * read that lands replaces a line, not a layout. `data-skeleton` names
 * them; `aria-hidden` because a placeholder says nothing a reader
 * should hear.
 */
export function SkeletonLine({
  width,
}: {
  /** Roughly how long the sentence will be. */
  width?: "full" | "wide" | "half" | "short";
}): ReactElement {
  return <span className={`${skeleton({ shape: "line" })} ${skeletonLine({ width })}`} data-skeleton="" aria-hidden="true" />;
}

/**
 * The placeholder of a block whose size is known before its answer: it takes exactly the room of what
 * it is handed, whatever the width, so what stands below does not move when the answer lands.
 *
 * WHAT IT IS HANDED IS LAID OUT AND NEVER SHOWN: invisible, so neither an eye, a finger, the keyboard
 * nor a screen reader meets words nobody has answered yet.
 */
export function AwaitedRoom({ children }: {
  /** What the answer is expected to draw. */
  children: ReactNode;
}): ReactElement {
  return (
    <div className={`${skeleton({ shape: "line" })} ${awaitedRoom()}`} data-skeleton="" aria-hidden="true">
      <div className="invisible">{children}</div>
    </div>
  );
}

/** A read that failed: the error surface's own words, and a retry. */
type FailedRead = {
  /** What could not be loaded, in the interface's own words. */
  subject: string;
  /** What the read was refused with: its code is said in the reader's words, never its wire text. */
  failure?: unknown;
  /** Re-asks the caller's own read. Without one, the retry stays delegated. */
  onRetry?: () => void;
  /** Whether it is being read again: said in place of the reason, and the retry reads as taken. */
  again?: boolean;
};

/** A notice: the caller's words, in a tone — warning, info and success are never alerts. */
type Notice = {
  /** What the notice says. */
  children: ReactNode;
  /** What it means: a failure, something to heed, something to know, good news. */
  tone: "danger" | "warning" | "info" | "success";
  /** The name a rule reads the notice by. */
  part: string;
};

/** The statuses by which a server, or what stands before it, says it stopped waiting. */
const TIMED_OUT: ReadonlySet<unknown> = new Set([408, 504]);

/**
 * Whether a read failed by running out of time.
 *
 * @param failure What the read was refused with.
 * @returns True for an aborted deadline, or such a status with no code of its own.
 */
function ranOutOfTime(failure: unknown): boolean {
  const said = failure as { name?: unknown; status?: unknown; code?: unknown } | null | undefined;
  return said?.name === "TimeoutError" || TIMED_OUT.has(said?.status) && said?.code === undefined;
}

/**
 * What a surface shows when its data could not be loaded at all — or, given a
 * tone and its words, a notice that is not a failure (TMDB disconnected, a
 * folder to identify, a read-only setting): the one notice of the app.
 *
 * IT OWNS ITS OUTER ELEMENT, which the six call sites drew themselves in two
 * different ways: five through the typed variant, and the library through the
 * raw `surferr` class inside a string the engine built. The two render
 * identically — the residue rule and the variant declared the same terms —
 * so unifying them moves nothing.
 *
 * `role="alert"` is L03's and it stays: an error nobody is told about is
 * NE-DOIT-PAS-5 with extra steps.
 *
 * THE RETRY RE-ASKS: a caller holding a read passes `onRetry`, and when none
 * does the control carries `data-retry`, which the frame answers by asking
 * every active read again — what « Réessayer » means. It once wrote a page's
 * UI phase instead and re-asked nothing, so the control said « Réessayer » and
 * did something else.
 *
 * AND A FAILURE CARRIES ITS OWN REASON — BY CODE. A server that answered says why
 * in the reader's language: its refusal code read from `fr.json`, and a server
 * failure's own sentence when it carried no code the interface knows. That stands
 * where the body sentence would: the TIMEOUT one is for a read that ran out of time,
 * and was once printed over a 502 that had answered: a constant that cannot change when the reality does is
 * the first thing §13 forbids. The wire's `detail` is never drawn — it is an
 * English line for logs, and the sheet printed « An unexpected error occurred. »
 * under a French lead until the surface took the failure instead of its text
 * (B-697, B-699; i18n OPEN-1 B).
 *
 * AN `onRetry` PROP WAS WRITTEN AND TAKEN BACK ONCE BEFORE. It made the
 * library's surface write `phase` — a SERVER-STATE key — from a component, and
 * `check-state-ownership.py --arm server-state` refused it: the component share
 * went 4 → 5 against the ceiling in force that day, which is what a component
 * ceiling exists to see — the union alone stays put when the engine already
 * writes the key. (Both numbers moved after that phase: the ceiling is 0 now
 * and so is the share. This paragraph records the measurement that refused the
 * prop, not a threshold in force.) The arm was right about what it refused: a
 * component writing a SERVER-STATE key. `onRetry` re-asks a query and writes
 * nothing, which is the case that paragraph's own last sentence reserved for a
 * surface that owns a read — and this one does.
 *
 * B-031 SHRINKS BY ONE SURFACE and is not closed: « Réessayer on every error
 * surface is inert » stays true of every surface without a read to re-ask.
 */
export function SurfaceError(props: FailedRead | Notice): ReactElement {
  const { t } = useTranslation();
  // ONCE PER PAGE, NOT ONCE PER BLOCK: a connection lost is said by the line at the foot, and no block repeats it.
  const { condition } = useSyncExternalStore(subscribeToCondition, readCondition, readCondition);
  // A NOTICE IS THE SAME SURFACE IN ANOTHER TONE. It says what the caller
  // hands it; only the danger tone is an alert, because only a failure is one.
  if ("children" in props) {
    return (
      <div className={surfaceError({ tone: props.tone })} data-part={props.part}
        role={props.tone === "danger" ? "alert" : undefined}>
        {props.children}
      </div>
    );
  }
  const { subject, failure, onRetry, again = false } = props;
  const timedOut = ranOutOfTime(failure);
  const reason = timedOut ? undefined : failureWords(failure);
  return (
    <div className={surfaceError()} data-part="surface-error" role="alert">
      <b>{t("surfaces.error.lead", { subject })}</b>
      {/* PRESENCE, NOT TRUTHINESS. A failure whose reason is an empty string is
          still a failure that ANSWERED, and falling back on the timeout sentence
          there says the opposite of what happened. */}
      {again ? <span data-part="surface-error/again">{t("surfaces.error.again")}</span> : reason !== undefined ? (
        <span data-part="surface-error/detail">{reason}</span>
      ) : timedOut ? (
        t("surfaces.error.body")
      ) : condition === "lost" ? null : (
        t("surfaces.error.unreachable")
      )}
      {/* ONE ELEMENT, AND NO SPREAD. The markup guard SKIPS an element whose
          props are spread, so the contract this button carries — its part name,
          and the delegation attribute it wears only when no caller re-asks —
          sat outside the guard that exists to read exactly that. Two literal
          elements read the same to a browser and count as two bare buttons to
          the guard, which is one allowance spent on a drawing that has not
          changed; the conditional props are written on the one element instead,
          and React omits an undefined one. */}
      <button
        data-part="surface-error/retry"
        onClick={onRetry}
        data-retry={onRetry ? undefined : ""}
        aria-busy={again || undefined}
      >
        {t("surfaces.error.retry")}
      </button>
    </div>
  );
}

/**
 * The error surface of a read known to be unread (`lib/unread.ts`), from its failure until it has answered.
 *
 * @param props.subject What could not be loaded, in the interface's own words.
 * @param props.unread What is unread.
 * @returns The surface.
 */
export function SurfaceUnread({ subject, unread }: { subject: string; unread: Unread }): ReactElement {
  return <SurfaceError subject={subject} failure={unread.failure} again={unread.again} onRetry={unread.retry} />;
}

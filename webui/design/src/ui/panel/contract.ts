// The panel's contract: what a producer may ask for, and how a block kind
// makes itself renderable.
//
// It holds no component and imports no feature, so both sides can depend on it
// without depending on each other — which is the whole point. The panel is the
// one surface in this interface that five domains reach into, and a renderer
// that had to KNOW those five domains would be a primitive that knows what a
// television season and a configuration setting are.
//
// THE BLOCK UNION IS OPEN, and that is a typing decision rather than a
// convenience. `PanelBlockMap` is an interface, so a feature ADDS its own kind
// to it by declaration merging — `declare module` — and the union derived from
// it stays a discriminated union: `block.type === "saisons"` still narrows to
// that kind's own fields, and a missing field is still a compile error. An
// open union spelled `{ type: string }` would have bought the same layering at
// the price of every generic block's typing.
//
// The `type` values and every field name are the PRODUCERS' own vocabulary —
// the legacy engine builds these objects — so they stay whatever the fragment
// writes.
import type { JSX } from "react";
import type { Schemas } from "../../lib/contract-schemas";

// A `richText` segment: plain text, a mono/code aside (`{ m }`), or an
// emphasised aside (`{ e }`) — exactly the three shapes `richText` switches
// on in refonte.html@60530dbd8.
export type Segment = string | { m: string } | { e: string };
export type RichTextValue = string | Segment[];

// An ACTION is `{ texte, icone, cible, ton, desactive, mention, infobulle }`
// — `target` is a map of DATA ATTRIBUTES, never a handler and never markup;
// the click delegation reads those attributes, exactly as it does for a
// card. The component that draws it adds NO `onClick` of its own for it.
export type Action = {
  text: string;
  icone?: string;
  target?: Record<string, string | number>;
  ton?: string;
  desactive?: boolean;
  mention?: string;
  /** The mention follows the label, centred with it, instead of standing at the button's far end. */
  mentionBeside?: boolean;
  /** What the act leads to, said under its label, on as many lines as it takes. */
  detail?: string;
  infobulle?: string;
  /**
   * The press leaves the focus where it is: a field the person typed in keeps it, and its keyboard, until the
   * act's own verb has read it. Without it the press blurs the field before its click.
   */
  keepsFocus?: boolean;
};

/**
 * Whether an action is a menu's entry for the page one is already on (B-675).
 *
 * A menu's entry CHOOSES a destination and says so (`destination` in its
 * target, read by `app/frame-verbs.ts` as a chooser); its `go` names the page.
 * On that page it is « you are here », as the side menu says it, and not an
 * entry that seems to lead elsewhere and « ne mène à rien ».
 *
 * @param target The action's data attributes.
 * @param page The page shown now.
 * @returns True when the entry names the page one is on.
 */
export function isCurrentPlace(target: Action["target"], page: unknown): boolean {
  return target?.destination !== undefined && target.go !== undefined && String(target.go) === String(page);
}

// A LIGNE of « faits » is `{ c, v, pip, pipValeur, terne, dotted }`: caption, value,
// a status dot on either side — one qualifies the step and the other the
// figure —, whether the value is still to come, and whether it is a name whose
// words are joined by dots, which then wraps after them.
export type FactLine = {
  c: string;
  v: string;
  pip?: string;
  pipValue?: string;
  terne?: boolean;
  dotted?: boolean;
};

// A CHOICE of a one-among-several list: its words, a hint, whether it is the one
// in force, and — as an action's — a map of data attributes, never a handler.
export type Choice = { text: string; hint?: string; checked: boolean; target: Record<string, string | number> };

/**
 * Every block kind a descriptor may declare.
 *
 * `ui/panel` declares the four that know no domain. A feature adds its own
 * by merging into this interface from its own file:
 *
 *     declare module "…/ui/panel/contract" {
 *       interface PanelBlockMap {
 *         saisons: { follow: Follow; seasons: Season[] };
 *       }
 *     }
 *
 * Adding the kind to this map is only half of it — the other half is
 * `registerBlock`, which supplies what DRAWS it. A kind declared here with no
 * renderer registered is refused at render time, loudly, by `refuseBlock`.
 */
export interface PanelBlockMap {
  note: { text: RichTextValue; spacedAbove?: boolean };
  faits: { lignes: FactLine[]; spacedAbove?: boolean };
  actions: {
    actions: (Action | null | undefined)[];
    secondary?: boolean;
    /** Set by the panel that stands beside its list: what follows its first act lies two on a line. */
    beside?: boolean;
  };
  /** One question and its answers; its label is said where a panel asks several. */
  choices: { options: Choice[]; label?: string };
}

// A BLOCK is `{ type, … }`, never HTML. Order matters and is the caller's.
export type PanelBlock = {
  [Kind in keyof PanelBlockMap]: { type: Kind } & PanelBlockMap[Kind] & {
    /** Its size is known only once a read lands: beside its list the panel draws it last, and nothing else moves. */
    grows?: boolean;
  };
}[keyof PanelBlockMap];

// THE DESCRIPTOR — facts, never markup. `title` is read unconditionally by
// `panneauHTML` (no guard around it), so it is required here, not optional
// as a first read of the legacy source might suggest.
export type PanelDescriptor = {
  // The panel's ADDRESS, as `<kind>:<subject>` — D1's second tier, where a
  // screen state travels in the query. Present on the panels whose subject is
  // stable and nameable, absent on the ones that are not: a menu has no
  // subject, and a panel keyed on a POSITION in a list the engine regenerates
  // would, after that list moved, reopen about something the operator never
  // asked for. Absent means transient — Back still closes it, it simply has no
  // URL, which is D1's third tier.
  address?: string;
  title: string;
  subtitle?: string;
  // The subject's own id, drawn in the mono face as the lists draw one.
  identifier?: string;
  meta?: RichTextValue;
  puce?: [string, string] | null;
  // `source` is the picture the producer's own data carries for the medium. `folder` is the
  // word of a FOLDER nobody has identified: its card draws a folder and that word in the
  // poster's place, and the panel draws the same instead of a picture it does not have.
  poster?: { t: string; k?: string; source?: string | null; folder?: string };
  avatar?: string;
  // A block may be ABSENT and say so in place: a caller writes
  // `setting.note ? { type: "note", … } : null` inline rather than assembling
  // the list conditionally, and `panneauBlocHTML` answered an empty string for
  // it. The same tolerance, expressed in the type instead of discovered at
  // render time.
  blocs?: (PanelBlock | null | undefined)[];
};

// What draws one block. The parameter is the OPEN union, so a registered
// renderer narrows on `type` exactly as the closed switch used to.
type BlockRenderer = (block: PanelBlock) => JSX.Element;

const renderers = new Map<string, BlockRenderer>();

/**
 * Declares what draws a block kind.
 *
 * Called at module evaluation by the module that owns the kind — `ui/panel`
 * for the three generic ones, a feature for its own. The shell imports those
 * feature modules at boot, before anything can open a panel.
 *
 * Args:
 *     kind: The block's `type` value, as a producer writes it.
 *     render: What draws it.
 */
export function registerBlock<Kind extends keyof PanelBlockMap>(
  kind: Kind,
  render: (block: { type: Kind } & PanelBlockMap[Kind]) => JSX.Element,
): void {
  // The registry ERASES the kind, so the stored signature is the open union
  // while every renderer accepts one arm of it. The widening is safe by
  // construction and by construction only: `BlockView` looks a renderer up BY
  // `block.type`, so the block it is handed is always the arm it was
  // registered for. TypeScript cannot see that — a `Map` forgets which key
  // produced which value — hence the step through `unknown`, which is the
  // narrowest way to say it and is not an `any`.
  renderers.set(kind as string, render as unknown as BlockRenderer);
}

/**
 * Finds what draws a block kind.
 *
 * Args:
 *     kind: The block's `type` value.

 * Returns:
 *     The registered renderer, or null when nothing has registered one.
 */
export function rendererFor(kind: string): BlockRenderer | null {
  return renderers.get(kind) ?? null;
}

/**
 * Refuses a block nothing can draw.
 *
 * Named, so the probe that exercises it (`window.__unknownPanel`, published
 * by the shell) raises the SAME error the renderer raises rather than a copy
 * of its message that can drift. Silence here would draw an empty panel and
 * blame the data — which is also what a forgotten `registerBlock` would look
 * like, and the reason this throws rather than rendering nothing.
 *
 * Args:
 *     block: The block whose kind nothing declared.

 * Raises:
 *     Error: Always. The message names the kind.
 */
export function refuseBlock(block: { type: string }): never {
  // ENGLISH, and deliberately not in `fr.json`: this is a tool message. It
  // reaches a developer console, never a reader of the
  // interface, so it is not a translatable string — the same reason
  // `console.error` calls in the shell are English.
  throw new Error("unknown panel block: " + block.type);
}

// ─── WHO PRODUCES A DESCRIPTOR ───────────────────────────────────────────────
//
// The half above says what a descriptor may CONTAIN and who draws each block.
// This half says who BUILDS one, and it is the same shape for the same reason:
// a producer belongs with what makes it change (invariant 10), and the panel
// must be able to open one without knowing which domain answered.
//
// A PRODUCER IS NOT A HOOK AND NOT A COMPONENT. It is called from a click
// delegation, in the middle of a task that cannot await — invariant 10's own
// words, « a function from the cache to a descriptor ».

/**
 * What a producer may ask the query cache for.
 *
 * STRUCTURAL, AND DELIBERATELY SO. This file may not import a feature and
 * carries a domain-word ceiling of zero: a `QueryClient` type would pull the
 * caching library into a primitive that draws, and a query KEY spelled out
 * here would name a domain. `held` takes an opaque key and answers what is
 * cached under it — this file learns nothing about either side.
 */
export type PanelCache = {
  held: <Result>(key: readonly unknown[]) => Result | undefined;
};

/**
 * What builds one panel's descriptor.
 *
 * Answering `null` opens nothing, and it is the honest reply for a subject the
 * cache does not hold yet — the reply the engine's own producers already give
 * by returning early. A producer that guessed instead would draw a panel about
 * a medium nobody has fetched.
 */
export type PanelProducer = (
  subject: string,
  cache: PanelCache,
) => PanelDescriptor | null;

/**
 * A read a producer needs to have LANDED before it can answer.
 *
 * WHY A PRODUCER DECLARES THIS AT ALL, and it was measured rather than
 * foreseen: a producer reads the cache synchronously, and nothing fills a cache
 * for a surface no component has mounted. The account menu is raised from the
 * header on every page and its query belongs to the account PAGE, so the first
 * reading of it was `undefined` on every page but one — the producer answered
 * `null`, correctly, and the menu opened nowhere.
 *
 * The answer is declared beside the producer, never in a list the frame keeps
 * for everybody: a list of that kind grows one entry per conversion and is
 * forgotten on the entry nobody tests.
 *
 * STRUCTURAL, like `PanelCache`: a key and a function that answers. This file
 * learns neither the caching library nor the address.
 */
export type PanelNeed = {
  queryKey: readonly unknown[];
  queryFn: () => Promise<unknown>;
  /** The right its address asks of the account, or several, any one; the host asks it only for one that holds it. */
  right?: Schemas["Right"] | readonly Schemas["Right"][];
  /**
   * How long an answer stands, by what it says — absent, the cache's own policy. A need whose answer can say
   * « not yet » asks again when it said so (the follow producers' resolved subject).
   */
  staleTime?: (query: { state: { data: unknown } }) => number;
};

/**
 * Everything a feature declares about one panel kind.
 *
 * ONE OBJECT RATHER THAN A GROWING ARGUMENT LIST, because the three answers are
 * about one subject and a positional third argument is a positional fourth
 * waiting to happen.
 *
 * `holds` is separate from `produce` ANSWERING, and the addressed-panel table
 * is why: a producer answers for anything, which is right for a door inside the
 * application and wrong for a door anyone can type into the address bar. The
 * table asks « does this interface hold this subject » before it opens
 * anything, and that question is the FEATURE's knowledge — the engine answered
 * it from its own fixture, which is precisely what keeps a fixture alive after
 * its producer has left.
 */
export type PanelRegistration = {
  produce: PanelProducer;
  /**
   * What must have landed. A LIST when the answer is the same whatever panel is
   * opened, and a FUNCTION OF THE SUBJECT when it is not — a journey is read
   * per medium, and a boot cannot know which one will be asked for. The
   * function form is therefore invisible to the boot's prefill, by
   * construction, and is resolved when a panel is actually asked for.
   */
  needs?: readonly PanelNeed[] | ((subject: string) => readonly PanelNeed[]);
  holds?: (subject: string, cache: PanelCache) => boolean;
  /**
   * What the panel draws BEYOND its needs, known only once they landed: the producer asks for each the first time, and
   * the host asks it again once an event made it stale, on opening and while the panel is open, as it does a need.
   */
  alsoReads?: (subject: string, cache: PanelCache) => readonly PanelNeed[];
  /**
   * What the panel names that the account's rights let it see, null when it names nothing of the kind. FOR A KIND THAT
   * STILL HAS SOMETHING TO DRAW ONCE THAT THING IS HIDDEN: a medium's panel drew the title of another account's follow
   * after the right to see it was withdrawn. The host closes the panel when a right moved and it names it no more.
   */
  names?: (subject: string, cache: PanelCache) => string | null;
} & (
  /**
   * The open panel is read again the moment an event makes one of its needs stale: a panel of facts. A redraw puts
   * the whole panel back; a field being typed in is left alone.
   */
  | { followsEvents: true }
  /**
   * It stands as it was opened, AND SAYS WHY: a journey's panel left this unsaid, and offered the buttons of a step
   * long passed for as long as it stayed open (2026-12-30). A kind that declares neither does not compile.
   */
  | { followsEvents: false; because: string }
);

/** Why a list of choices stands as it was opened: its rows must not move under the finger. */
export const CHOICES_STAND = "a list of choices, opened to be tapped and closed at once";

const producers = new Map<string, PanelProducer>();
const needs = new Map<
  string, readonly PanelNeed[] | ((subject: string) => readonly PanelNeed[])
>();
const holders = new Map<string, (subject: string, cache: PanelCache) => boolean>();
const eventFollowers = new Set<string>();
const naming = new Map<string, (subject: string, cache: PanelCache) => string | null>();
const furtherReads = new Map<string, (subject: string, cache: PanelCache) => readonly PanelNeed[]>();

/**
 * Declares what produces a panel kind.
 *
 * Called at module evaluation by the feature that owns the kind, exactly as
 * `registerBlock` is. The shell imports those feature modules at boot, before
 * anything can open a panel.
 *
 * Args:
 *     kind: The panel's kind, as the delegation asks for it.
 *     produce: What builds its descriptor.
 */
export function registerProducer(
  kind: string,
  registration: PanelRegistration,
): void {
  producers.set(kind, registration.produce);
  if (registration.needs !== undefined) needs.set(kind, registration.needs);
  if (registration.holds) holders.set(kind, registration.holds);
  if (registration.followsEvents === true) eventFollowers.add(kind);
  if (registration.names !== undefined) naming.set(kind, registration.names);
  if (registration.alsoReads !== undefined) furtherReads.set(kind, registration.alsoReads);
}

/**
 * What a panel names that the account's rights let it see.
 *
 * Args:
 *     kind: The panel's kind.
 *     subject: What it is about.
 *     cache: What the query cache holds.
 *
 * Returns:
 *     It; null when it names nothing of the kind, and for a kind that declares none.
 */
export function namedBy(kind: string, subject: string, cache: PanelCache): string | null {
  return naming.get(kind)?.(subject, cache) ?? null;
}

/**
 * What a kind of panel draws beyond its needs, for a subject.
 *
 * Args:
 *     kind: The panel's kind.
 *     subject: What it is about.
 *     cache: What the query cache holds.
 *
 * Returns:
 *     The reads; none for a kind that declares none.
 */
export function furtherReadsOf(kind: string, subject: string, cache: PanelCache): readonly PanelNeed[] {
  return furtherReads.get(kind)?.(subject, cache) ?? [];
}

/**
 * Whether the open panel of a kind is read again when an event makes one of its needs stale.
 *
 * Args:
 *     kind: The panel's kind.
 *
 * Returns:
 *     True when its registration asks for it.
 */
export function followsEvents(kind: string): boolean {
  return eventFollowers.has(kind);
}

/**
 * Finds what answers « does this interface hold this subject » for a kind.
 *
 * Args:
 *     kind: The panel's kind.

 * Returns:
 *     The declared answer, or null when the kind declares none — in which case
 *     the caller decides, and the addressed-panel table refuses rather than
 *     guessing.
 */
export function holderFor(
  kind: string,
): ((subject: string, cache: PanelCache) => boolean) | null {
  return holders.get(kind) ?? null;
}

/**
 * Every read the registered producers need to have landed.
 *
 * Answered as one list rather than per kind, because the caller is a boot and a
 * reset — both of which ask for all of it at once — and a per-kind door would
 * invite asking at open time, which is the one moment a producer cannot await.
 *
 * Returns:
 *     The needs, in registration order, with no attempt to remove duplicates:
 *     the cache deduplicates by key, which is the layer that knows how.
 */
export function producerNeeds(): readonly PanelNeed[] {
  // THE LIST FORM ONLY. A need that depends on the subject cannot be asked for
  // at boot without inventing a subject, and a panel about an invented subject
  // is worse than a panel that waits.
  return [...needs.values()].filter(Array.isArray).flat() as PanelNeed[];
}

/**
 * What one kind needs to have landed for one subject.
 *
 * Args:
 *     kind: The panel's kind.
 *     subject: The subject asked for.

 * Returns:
 *     The reads to ask for, resolved.
 */
export function needsFor(kind: string, subject: string): readonly PanelNeed[] {
  const declared = needs.get(kind);
  if (declared === undefined) return [];
  return typeof declared === "function" ? declared(subject) : declared;
}

/**
 * Finds what produces a panel kind.
 *
 * Args:
 *     kind: The panel's kind.

 * Returns:
 *     The registered producer, or null when nothing has registered one.
 */
export function producerFor(kind: string): PanelProducer | null {
  return producers.get(kind) ?? null;
}

/**
 * Names every kind a producer has been registered for.
 *
 * Published for the rule that reads the seam from outside. A rule that had to
 * import this module to ask would be a rule coupled to how the module is
 * built, which is the arrangement `__store` and `__panel` already refuse.
 *
 * Returns:
 *     The kinds, sorted, so a reading is comparable with the one before it.
 */
export function registeredProducers(): string[] {
  return [...producers.keys()].sort();
}

/**
 * Refuses a panel kind nothing produces.
 *
 * `refuseBlock`'s reasoning, one level up and word for word: silence here
 * would open an empty panel and blame the data, which is also what a forgotten
 * `registerProducer` looks like. That is why this throws rather than opening
 * nothing — the two are indistinguishable from the outside, and only one of
 * them is a defect.
 *
 * Args:
 *     kind: The kind nothing registered.

 * Raises:
 *     Error: Always. The message names the kind.
 */
export function refuseProducer(kind: string): never {
  // ENGLISH, and deliberately not in `fr.json`, for the reason `refuseBlock`
  // gives: a tool message reaches a developer console,
  // never a reader of the interface.
  throw new Error("unknown panel producer: " + kind);
}

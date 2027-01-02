// The bottom panel — one constructor, and the four blocks that know no domain.
//
// Every panel in the legacy engine is built by ONE function (`panneauHTML`,
// refonte.html@60530dbd8) from a plain descriptor of facts — never ready-made markup —
// and this component is that same constructor, transplanted: same tags, same
// classes, same data-attribute vocabulary, so the document-level click
// delegation the legacy engine still runs (`.sact[data-mediasheet]`,
// `.ep[data-ep]`, `.field*[data-field]`, …) keeps working unchanged.
//
// Markup is TRANSPLANTED, not translated: React escapes text nodes natively,
// so there is no `escapeHtml` here — every plain string prop below is a JSX
// child or attribute value, which is already safe.
//
// WHAT THIS FILE DOES NOT KNOW, and that is the point: a television season and
// a configuration setting. Those two blocks live with the domains that own
// them and register themselves through `contract.ts`. While they lived here,
// this « primitive » read `seasonsOf`, `ownedFor`, `sheetFor` and
// `settingLabel`, and eight entries of the engine's reference surface counted
// as shared between two domains for no reason but this file.
//
// Prose — anything a reader reads as a sentence — goes through `t()`, so this
// component re-renders when the language changes.
import { Fragment, type JSX } from "react";
import { posterArtwork, useEngineDrawing } from "../../lib/engine-drawing";
import { Chip } from "../chip";
import { PosterArtwork, useFailedPicture } from "../poster";
import { Icon } from "../../ui/icon";
import { AFTER_A_DOT, Breakable, RELEASE_SEPARATORS } from "../breakable";
import { useUiState } from "../../lib/store-access";
import { heldRights } from "../../lib/account";
import { sheetsOpen } from "../../lib/rights";
import { actionButton, actionDetail, avatarImage, comingSoon, factKey, factsPanel, keyValueName, keyValueRow, mentionedAction, option, optionGroupLabel, optionLabel, optionList, optionMark, ruleNote, sheetActions, sheetAvatar, sheetFacts, sheetHead, sheetIdentity, sheetMeta, cardFolderLabel, sheetPoster, sheetPosterFolder, sheetTitle, statusDot, type ChipTone, type StatusTone } from "../variants";
import {
  isCurrentPlace,
  refuseBlock,
  registerBlock,
  rendererFor,
  type Action,
  type Choice,
  type PanelBlock,
  type PanelDescriptor,
  type RichTextValue,
} from "./contract";
import { marksUnbroken } from "../../lib/unbroken";

function RichText({ value }: { value: RichTextValue | null | undefined }) {
  if (value == null) return null;
  if (typeof value === "string") return <>{value}</>;
  return (
    <>
      {value.map((segment, index) =>
        typeof segment === "string" ? (
          <Fragment key={index}>{segment}</Fragment>
        ) : "m" in segment ? (
          <code key={index}>{segment.m}</code>
        ) : (
          <b key={index}>{segment.e}</b>
        ),
      )}
    </>
  );
}

// The panel head's poster: the picture the producer's data carries, or its fallback.
function Poster({ poster }: { poster: NonNullable<PanelDescriptor["poster"]> }) {
  const { icons } = useEngineDrawing();
  // A FOLDER NOBODY IDENTIFIED is drawn as its card draws it, not as initials over a kind's icon.
  if (poster.folder !== undefined) {
    return (
      <span className={sheetPosterFolder()} data-part="sheet/poster-folder">
        <Icon paths={icons.folder} strokeWidth={1.6} />
        <span className={cardFolderLabel()}>{poster.folder}</span>
      </span>
    );
  }
  return <PosterArtwork artwork={posterArtwork(useEngineDrawing().icons, poster.source, poster.t, poster.k)} />;
}

// The tones a panel action draws. Any other tone word stays on the button as a
// class, as it always did, and the action draws plain.
function panelActionTone(tone: string | undefined): "plain" | "primary" | "danger" {
  return tone === "primary" || tone === "danger" ? tone : "plain";
}

// The only dynamically-keyed attributes set in this file: a `target`'s keys are
// the caller's own vocabulary (`mediaSheet`, `go`, `toast`, …), decided by each
// call site, not by this component.
function targetAttributes(target: Record<string, string | number> | undefined): Record<`data-${string}`, string> {
  return Object.fromEntries(
    Object.entries(target ?? {}).map(([name, value]) => [`data-${name}`, String(value)]),
  ) as Record<`data-${string}`, string>;
}

/**
 * Keeps the focus where it is through a press: the browser moves it on `mousedown`, by default.
 *
 * @param event The press.
 */
function keepFocus(event: { preventDefault: () => void }): void {
  event.preventDefault();
}

function PanelActionButton({ action }: { action: Action | null | undefined }) {
  const page = useUiState().page;
  if (!action) return null;
  const attributes = targetAttributes(action.target);
  const current = isCurrentPlace(action.target, page);
  return (
    <button
      className={`${actionButton({ kind: "panelAction", tone: current ? "current" : panelActionTone(action.ton) })}${action.ton && panelActionTone(action.ton) === "plain" ? ` ${action.ton}` : ""}`}
      data-part="sheet/action"
      aria-current={current ? "page" : undefined}
      data-tone={action.ton || undefined}
      disabled={action.desactive || undefined}
      title={action.infobulle || undefined}
      // A FOCUS KEPT IS THE PRESS'S DEFAULT PREVENTED (`Action.keepsFocus`); the click still comes.
      onMouseDown={action.keepsFocus ? keepFocus : undefined}
      {...attributes}
    >
      {action.icone ? <Icon paths={action.icone} /> : null}
      {/* A MENTION AT THE FAR END makes the button a row: its words start at the left whether they take one line or
          two, where the button's own centring took over as soon as they wrapped. */}
      {action.detail !== undefined ? (
        <span className={mentionedAction()}>
          {action.text}
          <span className={actionDetail()} data-part="action/detail">{action.detail}</span>
        </span>
      ) : action.mention && !action.mentionBeside ? <span className={mentionedAction()}>{action.text}</span> : action.text}
      {action.mention ? <span className={comingSoon({ beside: action.mentionBeside })}>{action.mention}</span> : null}
    </button>
  );
}

/* KEYED BY ITS VERB, not by its place alone. A panel re-produced between a press and its click (a field's
   native `change` fires on the blur the press causes) may hold another act at the same place: keyed by the
   index, the very button under the finger became that other act and the click ran it — « Valider » on a
   list's new row turned into « Annuler la modification ». Another verb is another button: the one pressed
   leaves the document and its click lands nowhere.
*/
function actionKey(action: Action, index: number): string {
  return `${Object.keys(action.target ?? {}).sort().join("+")}:${index}`;
}

function ActionsBlock({
  block,
}: {
  block: Extract<PanelBlock, { type: "actions" }>;
}) {
  // NO DOOR TO A SHEET THAT WOULD BE REFUSED (§ 17): whichever panel names it, here is where its button is drawn.
  const list = (block.actions ?? []).filter((action): action is Action =>
    Boolean(action) && (action?.target?.mediasheet === undefined || sheetsOpen(heldRights())),
  );
  if (!list.length) return null;
  return (
    <div className={sheetActions({ secondary: Boolean(block.secondary), paired: block.beside ? (block.secondary ? "all" : "afterFirst") : undefined })} data-part="sheet/actions">
      {list.map((action, index) => (
        <PanelActionButton key={actionKey(action, index)} action={action} />
      ))}
    </div>
  );
}

/* ONE CHOICE AMONG SEVERAL: the option list an enumerated setting draws — a
   circle per option, the one in force checked — so a panel offering a choice
   draws it the one way the application draws a choice. */
function ChoicesBlock({ block }: { block: Extract<PanelBlock, { type: "choices" }> }) {
  const list = (
    <div className={optionList()} data-part="option/list" role="radiogroup" aria-label={block.label}>
      {block.options.map((choice: Choice, index) => (
        <button key={index} className={option()} data-part="option" role="radio" aria-checked={choice.checked}
          {...targetAttributes(choice.target)}>
          <span className={optionMark({ kind: "radio" })} />
          <span className={optionLabel()}>
            {choice.text}
            {choice.hint ? <small>{choice.hint}</small> : null}
          </span>
        </button>
      ))}
    </div>
  );
  if (block.label === undefined) return list;
  return (
    <div data-part="option/group">
      <h3 className={optionGroupLabel()}>{block.label}</h3>
      {list}
    </div>
  );
}

function NoteBlock({
  block,
}: {
  block: Extract<PanelBlock, { type: "note" }>;
}) {
  return (
    <p className={ruleNote({ spacedAbove: block.spacedAbove })}>
      <RichText value={block.text} />
    </p>
  );
}

function FactsBlock({
  block,
}: {
  block: Extract<PanelBlock, { type: "faits" }>;
}) {
  return (
    <div className={`${factsPanel()} ${sheetFacts({ spacedAbove: block.spacedAbove })}`} data-part="panel">
      {(block.lignes ?? []).map((line, index) => (
        <div
          key={index}
          className={keyValueRow({ withPip: Boolean(line.pip), upcoming: Boolean(line.terne) })}
          data-part="key-value"
        >
          <span>
            {line.pip ? <span className={statusDot({ tone: line.pip as StatusTone })} data-part="status-dot" data-tone={line.pip} /> : null}
            {line.c}
          </span>
          <span>
            {line.pipValue ? (
              <span className={statusDot({ tone: line.pipValue as StatusTone })} data-part="status-dot" />
            ) : null}
            {line.dotted ? <bdi className={keyValueName()}><Breakable text={line.v} at={AFTER_A_DOT} /></bdi> : line.v}
          </span>
        </div>
      ))}
    </div>
  );
}

/* --- the dispatcher -------------------------------------------------- */

// The four kinds this file owns, declared to the registry as this module
// evaluates. A feature's own block registers itself the same way, from its own
// file — see `contract.ts`.
registerBlock("note", (block) => <NoteBlock block={block} />);
registerBlock("choices", (block) => <ChoicesBlock block={block} />);
registerBlock("faits", (block) => <FactsBlock block={block} />);
registerBlock("actions", (block) => <ActionsBlock block={block} />);

function BlockView({ block }: { block: PanelBlock }) {
  const render = rendererFor(block.type);
  // Silence here would draw an empty panel and blame the data. A block type
  // nobody declared is a fact nobody declared — and so is a block kind whose
  // owning feature was never imported at boot, which is the new way this can
  // go wrong and the reason it throws rather than rendering nothing. The
  // refusal goes through the ONE named thrower, so the signal a probe reads
  // (the Error's text) is the one `window.__unknownPanel` exercises rather
  // than a copy of it that can drift.
  if (!render) return refuseBlock(block);
  return render(block);
}

export function PanelContent({
  descriptor,
  beside = false,
}: {
  descriptor: PanelDescriptor;
  /** Whether it stands beside its list, drawn by itself while nobody touches the page. */
  beside?: boolean;
}): JSX.Element {
  // A PICTURE THAT DOES NOT LOAD IS NO PICTURE: the server answers an address,
  // and a Gravatar asked with `d=404` answers no image for an e-mail that has
  // none. The panel then reads as one with no avatar — keyed by the address, so
  // a descriptor carrying another one is given its own chance.
  const [avatarFailed, failAvatar] = useFailedPicture(descriptor.avatar);
  const avatar = descriptor.avatar && !avatarFailed ? descriptor.avatar : null;
  const blocks = (descriptor.blocs ?? []).filter((block): block is PanelBlock => Boolean(block));
  const identity = (
    <>
      <h2 className={sheetTitle()} data-part="sheet/title">
        <Breakable text={marksUnbroken(descriptor.title)} at={RELEASE_SEPARATORS} />
      </h2>
      {descriptor.subtitle ? (
        <span className="sheetsub">{descriptor.subtitle}</span>
      ) : null}
      {descriptor.identifier ? (
        <code className={factKey()} data-part="sheet/identifier">{descriptor.identifier}</code>
      ) : null}
      {descriptor.meta ? (
        <p className={sheetMeta()} data-part="sheet/meta">
          <RichText value={descriptor.meta} />
        </p>
      ) : null}
      {descriptor.puce ? <Chip tone={descriptor.puce[0] as ChipTone} label={descriptor.puce[1]} /> : null}
    </>
  );
  const poster = descriptor.poster ? (
    <span className={sheetPoster()} data-part="sheet/poster">
      <Poster poster={descriptor.poster} />
    </span>
  ) : avatar ? (
    <span className={`avatar ${sheetAvatar()}`} data-part="avatar" aria-hidden="true">
      <img className={avatarImage()} src={avatar} alt="" referrerPolicy="no-referrer" onError={failAvatar} />
    </span>
  ) : null;

  return (
    <>
      {poster ? (
        <div
          className={sheetHead({ withPoster: Boolean(descriptor.poster) })}
        >
          {poster}
          <div className={sheetIdentity()}>{identity}</div>
        </div>
      ) : (
        identity
      )}
      {(beside ? [...blocks.filter((block) => !block.grows), ...blocks.filter((block) => block.grows)] : blocks)
        .map((block, index) => (
          <BlockView key={index} block={beside && block.type === "actions" ? { ...block, beside } : block} />
        ))}
    </>
  );
}

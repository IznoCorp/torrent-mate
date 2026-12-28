// THE CONFIRMATION LAYER — `#dlg`, drawn from a descriptor.
//
// It renders at the same id and the same identity class the document declared,
// with `role="dialog"` and `aria-modal="true"` — and it takes its NAME from
// the descriptor's heading rather than by reading back markup it has just
// written. That read existed because the engine handed `openDlg` an HTML
// string and the heading was only discoverable inside it; a dialog does not
// take its name from its content the way a named section does, and an
// `aria-labelledby` id would have to be kept in step by every template that
// opened one.
//
// CLOSED IS A CLASS, NEVER AN ABSENCE: the transition that carries it in and
// out needs both states on the same element, and the engine's `#dlg` likewise
// kept its content after closing.
import { useState, type ReactElement } from "react";

import { sayUnderWay } from "../../lib/act-taken";
import {
  refuseDialogBlock,
  type DialogBlock,
  type DialogEntry,
  type DialogDescriptor,
} from "./contract";
import {
  dialog,
  dialogActions,
  dialogBody,
  dialogButton,
  dialogExcerpt,
  dialogFact,
  dialogFactHeading,
  dialogFactLabel,
  dialogFactValue,
  dialogFacts,
  dialogFold,
  dialogHeading,
  dialogManifest,
  dialogManifestEntry,
  dialogManifestValue,
  dialogParagraph,
  dialogWarning,
  option,
  optionLabel,
  optionList,
  optionMark,
} from "../variants";

/**
 * A choice the confirmation carries: a box, checked or not.
 *
 * THE VALUE BELONGS TO THIS BLOCK, never to the layer: the closed `#dlg` keeps
 * its content, so a value held across descriptors would open the next
 * confirmation on the last one's choice. A new block starts from its own default.
 *
 * @param props.block The block.
 * @returns The box.
 */
function CheckBlock({ block }: { block: Extract<DialogBlock, { type: "check" }> }): ReactElement {
  const [held, setHeld] = useState({ block, checked: block.checked });
  const checked = held.block === block ? held.checked : block.checked;
  return (
    <button
      type="button"
      // SPACED LIKE EVERY BLOCK OF THE DIALOG: the choice carries its own room above the buttons.
      className={`${option()} check mb-5`}
      data-part="dialog/check"
      role="checkbox"
      aria-checked={checked}
      onClick={() => {
        setHeld({ block, checked: !checked });
        block.toggle(!checked);
      }}
    >
      <span className={optionMark({ kind: "check" })} />
      <span className={optionLabel()}>{block.label}</span>
    </button>
  );
}

/**
 * One of several acts, and what the one chosen touches.
 *
 * THE CHOICE BELONGS TO THIS BLOCK, like a box's value: the next confirmation opens on its own first option, or on
 * none where its choice is `open`.
 *
 * @param props.block The block.
 * @param props.made Told that a choice was made.
 * @returns The options, then the chosen one's blocks.
 */
function ChoiceBlock({ block, made }: { block: Extract<DialogBlock, { type: "choice" }>; made?: () => void }): ReactElement {
  const [held, setHeld] = useState<{ block: DialogBlock; at: number } | null>(null);
  const chosen = held?.block === block ? held.at : block.open ? null : 0;
  return (
    <>
      <div className={`${optionList()} mb-5`} data-part="dialog/choice" role="radiogroup" aria-label={block.label}>
        {block.options.map((one, at) => (
          <button key={at} type="button" className={option()} role="radio" aria-checked={at === chosen}
            onClick={() => { setHeld({ block, at }); block.choose(at); made?.(); }}>
            <span className={optionMark({ kind: "radio" })} />
            <span className={optionLabel()}>{one.label}</span>
          </button>
        ))}
      </div>
      {chosen === null ? null : block.options[chosen].body.map((inner, at) => <Block key={`${chosen}:${at}`} block={inner} />)}
    </>
  );
}

/**
 * What would be touched, line by line — a long list folded, and all of it one tap away.
 *
 * THE FOLD BELONGS TO THIS BLOCK, like a box's value: the next confirmation opens folded.
 *
 * @param props.block The block.
 * @returns The list.
 */
function ManifestBlock({ block }: { block: Extract<DialogBlock, { type: "manifest" }> }): ReactElement {
  const [openOf, setOpenOf] = useState<DialogBlock | null>(null);
  const unfolded = openOf === block;
  const line = (entry: DialogEntry, at: number) => (
    <li key={at} className={dialogManifestEntry()}>
      {entry.text}
      <b className={dialogManifestValue()}>{entry.value}</b>
    </li>
  );
  const { folded } = block;
  return (
    <ul className={dialogManifest({ unfolded })} data-part="dialog/manifest">
      {block.entries.map(line)}
      {folded === undefined ? null : (
        <>
          {unfolded ? folded.entries.map((entry, at) => line(entry, block.entries.length + at)) : null}
          <li>
            <button type="button" className={dialogFold()} data-part="dialog/fold" aria-expanded={unfolded}
              onClick={() => setOpenOf(unfolded ? null : block)}>
              {unfolded ? folded.close : folded.open}
            </button>
          </li>
        </>
      )}
    </ul>
  );
}

function Block({ block, made }: { block: DialogBlock; made?: () => void }): ReactElement {
  switch (block.type) {
    case "paragraph":
      return (
        <p className={dialogParagraph()}>
          {block.runs.map((run, at) =>
            run.strong ? <b key={at}>{run.text}</b> : <span key={at}>{run.text}</span>,
          )}
        </p>
      );
    case "manifest":
      return <ManifestBlock block={block} />;
    case "facts":
      return (
        <div className={dialogFacts()} data-part="dialog/facts">
          <p className={dialogFactHeading()}>{block.label}</p>
          {block.entries.map((entry, at) => (
            <div key={at} className={dialogFact()}>
              <p className={dialogFactLabel()}>{entry.label}</p>
              <p className={dialogFactValue()}>{entry.value}</p>
            </div>
          ))}
        </div>
      );
    case "excerpt":
      return (
        <div className={dialogFacts()} data-part="dialog/excerpt">
          <p className={dialogFactHeading()}>{block.label}</p>
          <p className={dialogExcerpt({ columns: block.columns ?? false })}>{block.text}</p>
        </div>
      );
    case "warning":
      return (
        <div className={dialogWarning()}>
          <b>{block.strong}</b> {block.text}
        </div>
      );
    case "check":
      return <CheckBlock block={block} />;
    case "choice":
      return <ChoiceBlock block={block} made={made} />;
    default:
      return refuseDialogBlock(block);
  }
}

export function Dialog({
  descriptor,
  open,
  close,
}: {
  descriptor: DialogDescriptor | null;
  open: boolean;
  close: () => void;
}): ReactElement {
  /* WHERE FOCUS LANDS WHEN THE DIALOG OPENS, and it is the WAY OUT.
     `app/focus.ts` moves focus into a layer that opens: it asks for the
     layer's own named entry, `[autofocus]`, and falls back to the first
     control the reader would reach anyway. A confirmation that names none puts
     focus on its first button, which is the ACT: on the restart confirmation
     that handed a keyboard's or a switch control's next Enter the
     household-wide restart the dialog exists to prevent.

     So the way out names itself, and no producer has to remember to: the first
     action that dismisses is the entry. A dialog offering none — the dry run
     and the real run, where both buttons act — keeps the default, because
     inventing a way out that the descriptor does not offer would be worse than
     the first-button rule it replaces. */
  const [decided, setDecided] = useState<DialogDescriptor | null>(null);
  const made = () => setDecided(descriptor);
  const undecided = decided !== descriptor && descriptor?.body.some((block) => block.type === "choice" && block.open) === true;
  const entryAt = descriptor
    ? descriptor.actions.findIndex((action) => action.dismiss)
    : -1;
  // A `Record<string, string>`, the way `action.target` is: an attribute NAME
  // React does not know is a name TypeScript does not know either, and a
  // literal spread into JSX is checked for it. The same door the descriptor's
  // own `data-*` come through.
  const namedEntry: Record<string, string> = { autofocus: "" };
  return (
    <div
      id="dlg"
      data-part="dialog"
      role="dialog"
      aria-modal="true"
      aria-label={open ? descriptor?.heading : undefined}
      data-open={open || undefined}
      className={dialog({ open, size: descriptor?.size ?? "regular" })}
    >
      {descriptor ? (
        <>
          <h2 className={dialogHeading()}>{descriptor.heading}</h2>
          {descriptor.size === "full" ? (
            <div className={dialogBody()} data-part="dialog/body">
              {descriptor.body.map((block, at) => (
                <Block key={at} block={block} made={made} />
              ))}
            </div>
          ) : (
            descriptor.body.map((block, at) => <Block key={at} block={block} made={made} />)
          )}
          {descriptor.footer?.map((block, at) => <Block key={at} block={block} />)}
          <div className={dialogActions()}>
            {/* THE WAY OUT IS NAMED, and `data-dialog-dismiss` is that name. It
                was `id="dlgcancel"` — an id the engine's producer invented and
                two rules selected — and an id on a control a DESCRIPTOR may
                repeat is a contract that breaks the second time a dialog offers
                two ways out. It is written so a false state omits the
                attribute, which is what every boolean state attribute here
                does.

                IT IS NOT `data-dismiss`, and the qualifier is not decoration:
                a bare verb-shaped name is one a delegated handler can come to
                answer, and this control must answer to nothing but the dialog. */}
            {descriptor.actions.map((action, at) => (
              <button
                key={at}
                data-part="dialog/button"
                {...(action.tone === "danger" || action.tone === "dangerOutline" ? { "data-tone": "danger" } : {})}
                {...(action.dismiss ? { "data-dialog-dismiss": "" } : {})}
                {...(at === entryAt ? namedEntry : {})}
                {...(action.target ?? {})}
                className={dialogButton({ tone: action.tone ?? "neutral" })}
                disabled={action.afterChoice === true && undecided}
                onClick={() => {
                  // THE ORDER IS THE ENGINE'S: close first, act second. A
                  // producer's act may open the next layer on its very next
                  // line, and that layer raises the SAME shared scrim.
                  if (action.dismiss || action.run) close();
                  sayUnderWay(action.text, () => action.run?.());
                }}
              >
                {action.text}
              </button>
            ))}
          </div>
        </>
      ) : null}
    </div>
  );
}

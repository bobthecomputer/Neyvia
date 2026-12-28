// The row a slash picker opens above a chat box: "/theme", "/model", "/font", "/access"… (nxSlashPickers.jsx lists
// them). Like Claude Code's /theme and /model, as a row: arrows move along it, and a "live" picker (the look ones)
// tries each choice on the whole app as you move. Enter or a click keeps it, Esc puts back what you had and clears
// the command. Words after the command narrow the row ("/theme ember", "/model opus"); when nothing matches, Enter
// sends the text to the agent as written. A choice with `confirm` (Bypass) needs a second Enter.
// NxComposer (inside a chat) and NxNewChat (a new chat and the overview's box) use it through useSlashPicker.
import { useEffect, useRef, useState } from "react";
import { explainSettingsError } from "./nxSettingsApi.js";
import { filterOptions, parsePickerDraft, startOption, stepOption } from "./nxSlashPickerModel.js";
import "./nxSlashMenu.css";

export const PICKER_ROW_ID = "nx-pickrow";

/**
 * pickers: [{ id, words, title, live, quiet, current, options: [{ id, label, note, keys, art, confirm }],
 *            apply(id) (try it on; live pickers only), keep(id) (save; may return a message or a promise),
 *            unavailable (a reason the row shows instead of choices) }]
 */
export function useSlashPicker({ draft, clearDraft, pickers }) {
  const parsed = parsePickerDraft(draft, pickers);
  const picker = parsed?.picker || null;
  const latest = useRef(picker);
  latest.current = picker;
  const [closedFor, setClosedFor] = useState(null);
  const open = Boolean(picker) && closedFor !== draft;
  const list = open && !picker.unavailable ? filterOptions(picker.options, parsed.query) : [];
  const [pickId, setPickId] = useState(null);
  const [was, setWas] = useState(null);
  const [armed, setArmed] = useState(null);
  const [notice, setNotice] = useState(null);
  const before = useRef(null); // { picker, value } to put back while a live picker is being tried; else null
  const track = useRef(null);
  const openId = open ? picker.id : null;

  const putBack = () => {
    const held = before.current;
    before.current = null;
    if (held?.picker.live && held.value != null) held.picker.apply?.(held.value);
  };

  // Opening remembers what is picked now and starts on it, so opening changes nothing until you move.
  // Closing without keeping (the text was deleted or changed) puts it back.
  useEffect(() => {
    if (openId) {
      before.current = { picker: latest.current, value: latest.current.current };
      setWas(latest.current.current);
      setNotice(null);
    }
    return () => {
      putBack();
      setPickId(null);
      setArmed(null);
    };
  }, [openId]);

  const shown = list.some(option => option.id === pickId) ? pickId : startOption(list, was);

  // A live picker tries the shown choice on the whole app while the row is open.
  useEffect(() => {
    if (open && shown != null && before.current && latest.current?.live) latest.current.apply?.(shown);
  }, [open, shown]);
  useEffect(() => {
    setArmed(null);
    track.current?.querySelector(".is-active")?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [shown]);
  useEffect(() => {
    if (!notice) return undefined;
    const timer = setTimeout(() => setNotice(null), notice.kind === "error" ? 8000 : 3500);
    return () => clearTimeout(timer);
  }, [notice]);

  const keep = id => {
    const choice = list.find(option => option.id === (id ?? shown));
    if (!choice || !picker) return;
    if (choice.confirm && armed !== choice.id) { setPickId(choice.id); setArmed(choice.id); return; }
    const owner = picker;
    before.current = null; // kept: nothing to put back
    if (owner.live) owner.apply?.(choice.id);
    setPickId(null);
    setArmed(null);
    clearDraft();
    Promise.resolve()
      .then(() => owner.keep?.(choice.id))
      .then(message => { if (!owner.quiet) setNotice({ kind: "ok", text: message || `${owner.title}: ${choice.label}` }); })
      .catch(failure => setNotice({ kind: "error", text: explainSettingsError(failure).message }));
  };
  // Esc: what you had comes back. The command goes too; text the row could not match stays, to send as a message.
  const cancel = () => {
    putBack();
    setPickId(null);
    setArmed(null);
    if (list.length || picker?.unavailable) clearDraft();
    else setClosedFor(draft);
  };

  /** Enter, Tab or the Send button on an open row; false when there is nothing to keep and the text is a message. */
  const press = () => {
    if (!open || (!list.length && !picker.unavailable)) return false;
    if (picker.unavailable) cancel(); else keep();
    return true;
  };
  /** Call first in the textarea's onKeyDown; true means the row used the key. */
  const onKeyDown = event => {
    if (!open || event.isComposing) return false;
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
    if (step && list.length) { event.preventDefault(); setPickId(stepOption(list, shown, step)); return true; }
    if ((event.key === "Enter" && !event.shiftKey) || event.key === "Tab") {
      const used = press();
      if (used) event.preventDefault();
      return used;
    }
    if (event.key === "Escape") { event.preventDefault(); cancel(); return true; }
    return false;
  };

  const shownOption = list.find(option => option.id === shown);
  const cards = list.some(option => option.art);
  const row = open ? (
    <div className={`nx-slash nx-pickrow${cards ? " has-art" : ""}`} id={PICKER_ROW_ID} role="listbox" aria-label={picker.title} aria-orientation="horizontal">
      <div className="nx-slash-head">
        <span>{picker.title}</span>
        <span className="nx-slash-keys">{picker.live ? "←→ try · Enter keep · Esc put back" : "←→ choose · Enter pick · Esc close"}</span>
      </div>
      {picker.unavailable ? <p className="nx-slash-empty">{picker.unavailable}</p> : list.length ? (
        <>
          <div className="nx-pickrow-track" ref={track}>
            {list.map(option => {
              const on = option.id === shown;
              return (
                <button key={option.id} id={`nx-pick-${picker.id}-${option.id}`} type="button" role="option" aria-selected={on} tabIndex={-1}
                  className={`nx-pickrow-chip${on ? " is-active" : ""}${option.confirm ? " is-warn" : ""}`} aria-label={option.note ? `${option.label}: ${option.note}` : option.label}
                  onMouseDown={event => event.preventDefault()} onClick={() => keep(option.id)}>
                  {cards ? <span className="nx-pickrow-art" aria-hidden="true">{option.art}</span> : null}
                  <span className="nx-pickrow-name">{option.label}{option.id === was ? <small>now</small> : null}</span>
                  {!cards && option.note ? <span className="nx-pickrow-note">{option.note}</span> : null}
                </button>
              );
            })}
          </div>
          {armed ? <p className="nx-pickrow-blurb is-warn" role="status">{shownOption?.confirm}</p>
            : cards && shownOption?.note ? <p className="nx-pickrow-blurb">{shownOption.note}</p> : null}
        </>
      ) : <p className="nx-slash-empty">No {picker.title.toLowerCase()} matches “{parsed.query}”. Press Enter to send it to the agent as written.</p>}
    </div>
  ) : notice ? <p className={`nx-pickrow-notice${notice.kind === "error" ? " nx-notice is-error" : ""}`} role={notice.kind === "error" ? "alert" : "status"}>{notice.text}</p> : null;

  return {
    typed: Boolean(picker),
    open,
    row,
    onKeyDown,
    press,
    canPress: open && Boolean(list.length || picker.unavailable),
    activeId: open && shown != null && !picker.unavailable ? `nx-pick-${picker.id}-${shown}` : undefined,
  };
}
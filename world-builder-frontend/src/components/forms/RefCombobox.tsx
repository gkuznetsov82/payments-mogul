// A picker for an argument that names an existing entity of the draft
// (`x-ref`, catalog contract §3). It is a combobox: a text input with the
// list of the matching entries under it. Choosing an entry writes its id;
// typing an id that is not listed stays possible, because a batch may name an
// entity an earlier operation of the same batch creates.
//
// Keyboard: ArrowDown / ArrowUp open the list and move through it, Enter
// takes the highlighted entry, Escape closes the list. A click on the input
// or on the button opens it.
//
// PROPS
//   id          id of the input (the field's label points at it)
//   path        dotted path of the argument (`data-arg-path`, test ids)
//   label       the text of the field's label; the list and the button are
//               named after it
//   value       the id as typed or chosen
//   options     what the picker offers (lib/catalogSchema.ts `pickerOptions`)
//   onChange    (text, option): `option` is the entry when one was chosen
//               from the list, null when the text was typed
//   inputProps  attributes of the field's input (test id, aria marks)

import { useRef, useState, type KeyboardEvent } from "react";

import type { PickerOption } from "../../lib/catalogSchema";

export interface RefComboboxProps {
  id: string;
  path: string;
  label: string;
  value: string;
  options: PickerOption[];
  onChange: (text: string, option: PickerOption | null) => void;
  inputProps?: Record<string, unknown>;
}

function matches(option: PickerOption, needle: string): boolean {
  const text = needle.toLowerCase();
  return (
    option.id.toLowerCase().includes(text) ||
    option.label.toLowerCase().includes(text) ||
    option.detail.toLowerCase().includes(text)
  );
}

export function RefCombobox({ id, path, label, value, options, onChange, inputProps }: RefComboboxProps) {
  const [open, setOpen] = useState(false);
  // What the list is narrowed by: the text typed since it opened. Opening it
  // with a click or an arrow shows every entry, whatever the input holds.
  const [filter, setFilter] = useState<string | null>(null);
  const [active, setActive] = useState(-1);
  const inputRef = useRef<HTMLInputElement>(null);
  const listId = `${id}-list`;

  const shown = filter ? options.filter((o) => matches(o, filter)) : options;
  const current = options.find((o) => o.id === value.trim()) ?? null;

  function close() {
    setOpen(false);
    setFilter(null);
    setActive(-1);
  }

  function pick(option: PickerOption) {
    onChange(option.id, option);
    close();
  }

  function onKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!open) {
        setOpen(true);
        setFilter(null);
        setActive(e.key === "ArrowDown" ? 0 : options.length - 1);
        return;
      }
      if (shown.length === 0) return;
      const step = e.key === "ArrowDown" ? 1 : -1;
      setActive((i) => (i < 0 ? (step > 0 ? 0 : shown.length - 1) : (i + step + shown.length) % shown.length));
      return;
    }
    if (e.key === "Enter" && open && active >= 0 && active < shown.length) {
      // Enter takes the entry; it does not submit the form.
      e.preventDefault();
      pick(shown[active]);
      return;
    }
    if (e.key === "Escape" && open) {
      // Escape closes the list, not the dialog the form is in.
      e.preventDefault();
      e.stopPropagation();
      close();
    }
  }

  if (options.length === 0) {
    // No entry to offer: a plain text field (catalog contract §3.4).
    return (
      <input
        {...inputProps}
        id={id}
        type="text"
        autoComplete="off"
        spellCheck={false}
        data-arg-path={path}
        data-entries="0"
        value={value}
        onChange={(e) => onChange(e.target.value, null)}
      />
    );
  }

  return (
    <span className="wb-combobox" data-open={open ? "true" : "false"}>
      <span className="wb-combobox-row">
        <input
          {...inputProps}
          ref={inputRef}
          id={id}
          type="text"
          role="combobox"
          aria-expanded={open}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={open && active >= 0 && active < shown.length ? `${listId}-${active}` : undefined}
          autoComplete="off"
          spellCheck={false}
          data-arg-path={path}
          data-entries={options.length}
          data-listed={value.trim() === "" ? undefined : current ? "true" : "false"}
          value={value}
          onChange={(e) => {
            onChange(e.target.value, null);
            setFilter(e.target.value);
            setOpen(true);
            setActive(-1);
          }}
          onClick={() => setOpen(true)}
          onKeyDown={onKeyDown}
          onBlur={close}
        />
        <button
          type="button"
          className="wb-combobox-toggle"
          tabIndex={-1}
          aria-label={`Show the entries for ${label}`}
          data-testid={`entries-${path}`}
          // The input keeps the focus, so the list stays open under it.
          onMouseDown={(e) => e.preventDefault()}
          onClick={() => {
            if (open) close();
            else {
              setFilter(null);
              setOpen(true);
              inputRef.current?.focus();
            }
          }}
        >
          ▾
        </button>
      </span>
      {open && (
        <ul
          id={listId}
          role="listbox"
          className="wb-combobox-list"
          aria-label={`Entries for ${label}`}
          data-testid={`listbox-${path}`}
        >
          {shown.length === 0 && (
            <li className="wb-combobox-none" role="presentation">
              No entry matches; the id is sent as typed.
            </li>
          )}
          {shown.map((option, i) => (
            <li
              key={option.id}
              id={`${listId}-${i}`}
              role="option"
              aria-selected={option.id === value.trim()}
              className={`wb-combobox-option${i === active ? " wb-combobox-active" : ""}`}
              data-value={option.id}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => pick(option)}
            >
              <span className="wb-combobox-id">{option.id}</span>
              {option.label !== option.id && <span className="wb-combobox-label"> {option.label}</span>}
              {option.detail && <span className="wb-combobox-detail"> {option.detail}</span>}
            </li>
          ))}
        </ul>
      )}
      {value.trim() !== "" &&
        (current ? (
          (current.label !== current.id || current.detail) && (
            <span className="wb-combobox-picked" data-testid={`picked-${path}`}>
              {[current.label !== current.id ? current.label : "", current.detail].filter(Boolean).join(" · ")}
            </span>
          )
        ) : (
          <span className="wb-combobox-unlisted" data-testid={`unlisted-${path}`}>
            Not among the entries offered here; sent as typed.
          </span>
        ))}
    </span>
  );
}

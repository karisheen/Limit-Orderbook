// Adapted from zadescoxp/order-flow-screener (Apache-2.0), revision 2b451b5. Modified for Limit Orderbook: Vite integration, strict typing and local workspace.

import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { Icon } from "./Icons";
import { createPickerModel, nextPickerIndex, pickerResultWindow, PICKER_WINDOW_SIZE, type SearchablePickerOption } from "../../../picker-search";

export interface PickerOption<T extends string> extends SearchablePickerOption {
  value: T;
  icon?: ReactNode;
  disabled?: boolean;
}

/** Pill button that opens a searchable list; replaces native selects where options need icons. */
export function Picker<T extends string>({
  value,
  fallbackLabel = value,
  options,
  onChange,
  ariaLabel,
  searchable = false,
  className = "",
  renderValue,
  width = 280,
}: {
  value: T;
  fallbackLabel?: string;
  options: PickerOption<T>[];
  onChange: (value: T) => void;
  ariaLabel: string;
  searchable?: boolean;
  className?: string;
  renderValue?: (option: PickerOption<T> | undefined) => ReactNode;
  width?: number;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const listId = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const [offset, setOffset] = useState(0);
  const root = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const current = useMemo(() => options.find((option) => option.value === value), [options, value]);
  const model = useMemo(() => open ? createPickerModel(options, query, value) : null, [open, options, query, value]);
  const [cursor, setCursor] = useState<{ model: typeof model; active: number; page: number }>({ model: null, active: -1, page: 0 });
  // Resolve against this render's model, not an effect: a changed query must never
  // expose a stale active descendant or select an old result on Enter.
  const active = cursor.model === model ? cursor.active : model?.active ?? -1;
  const page = cursor.model === model ? cursor.page : Math.floor(Math.max(0, active) / PICKER_WINDOW_SIZE);
  const visible = useMemo(() => model ? pickerResultWindow(model.groups, page) : null, [model, page]);
  const activeId = visible && active >= visible.start && active < visible.end && !model?.options[active]?.disabled
    ? `${listId}-${active}` : undefined;
  const activate = (index: number) => setCursor({ model, active: index, page: Math.floor(Math.max(0, index) / PICKER_WINDOW_SIZE) });

  const changePage = (nextPage: number) => {
    if (!model) return;
    const start = nextPage * PICKER_WINDOW_SIZE;
    const index = nextPickerIndex(model.options, -1, "Home", start, Math.min(model.options.length, start + PICKER_WINDOW_SIZE));
    setCursor({ model, active: index, page: nextPage });
    (input.current ?? list.current)?.focus();
  };

  useEffect(() => {
    if (!open) return;
    const close = (event: PointerEvent) => {
      if (root.current && !root.current.contains(event.target as Node)) setOpen(false);
    };
    const reposition = () => {
      const left = root.current?.getBoundingClientRect().left ?? 0;
      setOffset(Math.min(0, window.innerWidth - left - Math.min(width, window.innerWidth - 24) - 12));
    };
    reposition();
    window.addEventListener("pointerdown", close);
    window.addEventListener("resize", reposition);
    const frame = requestAnimationFrame(() => (input.current ?? list.current)?.focus());
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("pointerdown", close);
      window.removeEventListener("resize", reposition);
    };
  }, [open, width]);

  useEffect(() => {
    list.current?.querySelector<HTMLElement>(`[data-index="${active}"]`)?.scrollIntoView({ block: "nearest" });
  }, [active, model, page]);

  const choose = (option: PickerOption<T> | undefined) => {
    if (!option || option.disabled) return;
    onChange(option.value);
    setOpen(false);
    trigger.current?.focus();
  };

  const toggle = () => {
    if (!open) setQuery("");
    setOpen((v) => !v);
  };

  const onKeyDown = (event: React.KeyboardEvent) => {
    if (!open || !model || !visible) return;
    if (event.key === "Escape") {
      setOpen(false);
      trigger.current?.focus();
    } else if (event.key === "ArrowDown" || event.key === "ArrowUp" || event.key === "Home" || event.key === "End") {
      const anchor = active >= 0 ? active : event.key === "ArrowUp" ? visible.start : visible.end - 1;
      const next = nextPickerIndex(model.options, anchor, event.key);
      if (next >= 0) activate(next);
    } else if (event.key === "Enter") {
      // Paging controls and the trigger retain their native button activation.
      if (event.target instanceof HTMLButtonElement) return;
      choose(model.options[active]);
    } else return;
    event.preventDefault();
    event.stopPropagation();
  };

  return (
    <div className="picker" ref={root} onKeyDown={onKeyDown} onBlur={(event) => {
      if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOpen(false);
    }}>
      <button
        type="button"
        ref={trigger}
        className={`ui-button picker-button ${className} ${open ? "is-open" : ""}`}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        aria-label={`${ariaLabel}: ${current?.label ?? fallbackLabel}`}
        onClick={toggle}
      >
        {renderValue ? renderValue(current) : (
          <>
            {current?.icon}
            <span className="picker-label">{current?.label ?? fallbackLabel}</span>
          </>
        )}
        <span className="picker-chevron"><Icon.Chevron /></span>
      </button>
      {open && model && visible && (
        <div className="picker-popover" style={{ width, left: offset }} role="dialog" aria-label={ariaLabel}>
          {searchable && (
            <label className="picker-search">
              <Icon.Search />
              <input
                ref={input}
                value={query}
                placeholder="Search"
                onChange={(e) => setQuery(e.target.value)}
                aria-label={`Search ${ariaLabel.toLowerCase()}`}
                role="combobox"
                aria-expanded={open}
                aria-controls={listId}
                aria-activedescendant={activeId}
              />
              <kbd>esc</kbd>
            </label>
          )}
          <div id={listId} className="picker-list" role="listbox" ref={list} tabIndex={searchable ? -1 : 0} aria-label={ariaLabel} aria-activedescendant={activeId}>
            {visible.total === 0 && <div className="picker-empty">No matches</div>}
            {visible.groups.map(group => (
              <div key={group.label} role={group.label ? "group" : "presentation"} aria-label={group.label || undefined}>
                {group.label && <div className="picker-group-label" aria-hidden="true">{group.label}</div>}
                {group.options.map((option, position) => {
                  const index = group.start + position;
                  return <button
                    type="button"
                    key={option.value}
                    data-index={index}
                    id={`${listId}-${index}`}
                    tabIndex={-1}
                    role="option"
                    aria-selected={option.value === value}
                    aria-disabled={option.disabled || undefined}
                    aria-posinset={index + 1}
                    aria-setsize={visible.total}
                    disabled={option.disabled}
                    className={`picker-option ${index === active ? "is-active" : ""} ${option.value === value ? "is-selected" : ""}`}
                    onMouseEnter={() => { if (!option.disabled) activate(index); }}
                    onClick={() => choose(option)}
                  >
                    {option.icon}
                    <span className="picker-option-text">
                      <span>{option.label}</span>
                      {option.sub && <small>{option.sub}</small>}
                    </span>
                    {option.value === value && <span className="picker-check" aria-hidden>●</span>}
                  </button>;
                })}
              </div>
            ))}
          </div>
          {visible.pages > 1 && (
            <div className="picker-pagination" style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, padding: 8 }}>
              <button type="button" className="ui-button" aria-label="Previous results" disabled={visible.page === 0} onClick={() => changePage(visible.page - 1)}>Previous</button>
              <span role="status" aria-live="polite" aria-atomic="true">{visible.start + 1}–{visible.end} of {visible.total}</span>
              <button type="button" className="ui-button" aria-label="Next results" disabled={visible.page + 1 >= visible.pages} onClick={() => changePage(visible.page + 1)}>Next</button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

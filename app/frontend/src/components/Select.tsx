import { Children, isValidElement, useId, useLayoutEffect, useRef, useState } from "react";
import type { KeyboardEvent, ReactNode } from "react";
import "./Select.css";

interface SelectProps {
  children: ReactNode;
  value: string;
  disabled?: boolean;
  "aria-label"?: string;
  onValueChange: (value: string) => void;
}

// Keep focus on the combobox. A top-layer popover stays inside the owning
// dialog for accessibility without being clipped by a scrolling settings pane.
export function Select({ children, value, disabled, onValueChange, "aria-label": label }: SelectProps) {
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const popup = useRef<HTMLSpanElement>(null);
  const [active, setActive] = useState(-1);
  const search = useRef({ at: 0, text: "" });
  const choices = Children.toArray(children).flatMap(child =>
    isValidElement<{ value: string; disabled?: boolean; children: ReactNode }>(child)
      ? [{ ...child.props, text: Children.toArray(child.props.children).join("") }] : []);
  const selected = choices.findIndex(option => option.value === value);
  const enabled = choices.map((_, i) => i).filter(i => !choices[i].disabled);
  const open = active >= 0 && !disabled && !!choices[active];
  const initial = enabled.includes(selected) ? selected : enabled[0] ?? -1;
  const close = () => setActive(-1);
  const choose = (index: number) => {
    if (!enabled.includes(index)) return;
    close();
    trigger.current?.focus({ preventScroll: true });
    if (index !== selected) onValueChange(choices[index].value);
  };

  useLayoutEffect(() => {
    if (!open) return;
    const button = trigger.current!;
    const menu = popup.current!;
    menu.setAttribute("popover", "manual");
    menu.showPopover();
    const position = () => {
      const rect = button.getBoundingClientRect();
      const below = innerHeight - rect.bottom - 16;
      const above = rect.top - 16;
      // Account for the checkmark and the option list's own padding.
      menu.style.width = "max-content";
      const width = Math.min(innerWidth - 20, Math.max(208, rect.width, Math.min(menu.offsetWidth + 12, 460)));
      menu.style.width = width + "px";
      const up = below < Math.min(275, menu.scrollHeight) && above > below;
      menu.style.left = Math.max(10, Math.min(innerWidth - width - 10, rect.left)) + "px";
      menu.style.maxHeight = Math.max(48, Math.min(300, up ? above : below)) + "px";
      menu.style.top = (up ? rect.top - menu.offsetHeight - 6 : rect.bottom + 6) + "px";
    };
    const dismiss = (event: Event) => {
      if (!button.contains(event.target as Node) && !menu.contains(event.target as Node)) close();
    };
    const scroll = (event: Event) => { if (event.target !== menu) close(); };
    position();
    window.addEventListener("resize", position);
    document.addEventListener("scroll", scroll, true);
    document.addEventListener("pointerdown", dismiss, true);
    document.addEventListener("focusin", dismiss);
    return () => {
      if (menu.matches(":popover-open")) menu.hidePopover();
      window.removeEventListener("resize", position);
      document.removeEventListener("scroll", scroll, true);
      document.removeEventListener("pointerdown", dismiss, true);
      document.removeEventListener("focusin", dismiss);
    };
  }, [open]);

  useLayoutEffect(() => {
    if (!open) return;
    const menu = popup.current!;
    const row = menu.children[active] as HTMLElement;
    if (row.offsetTop < menu.scrollTop) menu.scrollTop = row.offsetTop;
    if (row.offsetTop + row.offsetHeight > menu.scrollTop + menu.clientHeight)
      menu.scrollTop = row.offsetTop + row.offsetHeight - menu.clientHeight;
  }, [active, open]);

  function handleKey(event: KeyboardEvent<HTMLButtonElement>) {
    if (event.key === "Tab") { close(); return; }
    if (!enabled.length || event.metaKey || event.ctrlKey) return;
    const index = enabled.indexOf(open ? active : selected);
    switch (event.key) {
      case "Escape": if (!open) return; close(); break;
      case "Enter": case " ": open ? choose(active) : setActive(initial); break;
      case "ArrowDown": setActive(enabled[Math.min(index + 1, enabled.length - 1)]); break;
      case "ArrowUp": setActive(enabled[Math.max(0, index - 1)]); break;
      case "Home": setActive(enabled[0]); break;
      case "End": setActive(enabled[enabled.length - 1]); break;
      default: {
        if (event.key.length !== 1 || event.altKey) return;
        const at = Date.now();
        const text = (at - search.current.at < 650 ? search.current.text : "") + event.key.toLocaleLowerCase();
        search.current = { at, text };
        const match = enabled.find(i => choices[i].text.toLocaleLowerCase().startsWith(text));
        if (match !== undefined) setActive(match);
      }
    }
    event.stopPropagation();
    event.preventDefault();
  }

  return <span className="mb-select">
    <button ref={trigger} type="button" role="combobox" aria-label={label}
      aria-expanded={open} aria-controls={id} aria-activedescendant={open ? id + active : undefined}
      disabled={disabled || !enabled.length} onKeyDown={handleKey} onClick={() => open ? close() : setActive(initial)}>
      <span>{choices[selected]?.text ?? value}</span>
      <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="m4 6 4 4 4-4" /></svg>
    </button>
    <span id={id} ref={popup} role="listbox" aria-label={label} className="mb-options"
      onMouseDown={event => event.preventDefault()} onClick={event => event.preventDefault()}>
      {choices.map((option, index) => <span role="option" key={option.value} id={id + index}
        aria-selected={selected === index} aria-disabled={!!option.disabled} data-active={active === index}
        onClick={() => choose(index)}>
        <span>{option.text}</span>
        {selected === index && <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="m3 8 3 3 7-7" /></svg>}
      </span>)}
    </span>
  </span>;
}

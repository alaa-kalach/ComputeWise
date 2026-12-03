import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from "react";

export interface MenuItem {
  label: string;
  onSelect: () => void;
  danger?: boolean;
}

/** A small "⋯" menu for the less common actions of a row or a card. Closes on a click
 *  outside, on Escape, or after choosing an item.
 *
 *  The list is placed with position: fixed, next to its button, so a box that scrolls or clips
 *  (the keys-and-pods table scrolls sideways on a phone) can't cut it off. It opens upwards
 *  when there is no room below. */
export function RowMenu({ label, items }: { label: string; items: MenuItem[] }) {
  const [open, setOpen] = useState(false);
  const [place, setPlace] = useState<CSSProperties | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    if (!open) {
      setPlace(null);
      return;
    }
    const position = () => {
      const b = button.current?.getBoundingClientRect();
      if (!b) return;
      const height = list.current?.offsetHeight ?? 0;
      const right = Math.max(8, window.innerWidth - b.right);
      const fitsBelow = b.bottom + 4 + height <= window.innerHeight - 8 || b.top - 4 - height < 8;
      setPlace(fitsBelow ? { top: b.bottom + 4, right } : { bottom: window.innerHeight - b.top + 4, right });
    };
    position();
    window.addEventListener("resize", position);
    window.addEventListener("scroll", position, true); // any scrolling box: follow the button
    return () => {
      window.removeEventListener("resize", position);
      window.removeEventListener("scroll", position, true);
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);

  if (items.length === 0) return null;
  return (
    <div className="rowmenu" ref={ref}>
      <button ref={button} type="button" className="btn btn-secondary btn-sm rowmenu-btn" aria-label={label}
        aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
          <circle cx="3" cy="8" r="1.5" fill="currentColor" />
          <circle cx="8" cy="8" r="1.5" fill="currentColor" />
          <circle cx="13" cy="8" r="1.5" fill="currentColor" />
        </svg>
      </button>
      {open && (
        <div ref={list} className="rowmenu-list" role="menu" aria-label={label}
          style={place ?? { visibility: "hidden" }}>
          {items.map((it) => (
            <button key={it.label} type="button" role="menuitem"
              className={`rowmenu-item${it.danger ? " danger" : ""}`}
              onClick={() => {
                setOpen(false);
                it.onSelect();
              }}>
              {it.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
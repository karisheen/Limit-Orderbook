// Adapted from zadescoxp/order-flow-screener (Apache-2.0), revision 2b451b5. Modified for Limit Orderbook: Vite integration, strict typing and local workspace.

import {
  useEffect,
  useRef,
  useState,
  type ButtonHTMLAttributes,
  type HTMLAttributes,
  type ReactNode,
  type SelectHTMLAttributes,
} from "react";
import { CANVAS_FAILURE_EVENT, CANVAS_RETRY_EVENT, type CanvasFailure } from "@/lib/session/canvasScheduler";
import { hideTooltip } from "../GlobalTooltip";

export function Button({ className = "", ...props }: ButtonHTMLAttributes<HTMLButtonElement>) {
  return <button type="button" className={`ui-button ${className}`} {...props} />;
}

export function Badge({ className = "", ...props }: HTMLAttributes<HTMLSpanElement>) {
  return <span className={`ui-badge ${className}`} {...props} />;
}

export function Select({ className = "", ...props }: SelectHTMLAttributes<HTMLSelectElement>) {
  return <select className={`ui-select ${className}`} {...props} />;
}

// ─── Segmented control ───────────────────────────────────────────
export function Segmented<T extends string | number>({
  value,
  options,
  onChange,
  size = "sm",
  ariaLabel,
  accent = false,
}: {
  value: T;
  options: readonly { value: T; label: ReactNode; title?: string; disabled?: boolean }[];
  onChange: (value: T) => void;
  size?: "xs" | "sm" | "md";
  ariaLabel?: string;
  accent?: boolean;
}) {
  return (
    <div className={`segmented segmented-${size} ${accent ? "segmented-accent" : ""}`} role="radiogroup" aria-label={ariaLabel}>
      {options.map((option) => (
        <button
          key={String(option.value)}
          type="button"
          role="radio"
          aria-checked={value === option.value}
          title={option.title}
          disabled={option.disabled}
          className={value === option.value ? "is-active" : ""}
          onClick={() => onChange(option.value)}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

// ─── Panel shell ─────────────────────────────────────────────────
export function Panel({
  title,
  subtitle,
  value,
  icon,
  actions,
  footer,
  children,
  className = "",
  bodyClassName = "",
}: {
  title: string;
  subtitle?: ReactNode;
  value?: ReactNode;
  icon?: ReactNode;
  actions?: ReactNode;
  footer?: ReactNode;
  children: ReactNode;
  className?: string;
  bodyClassName?: string;
}) {
  const panelRef = useRef<HTMLElement>(null);
  const [failures, setFailures] = useState<Map<HTMLElement, string>>(() => new Map());
  useEffect(() => {
    const panel = panelRef.current;
    if (!panel) return;
    const failure = (event: Event) => {
      const { host, message } = (event as CustomEvent<CanvasFailure>).detail;
      if (message !== null) hideTooltip();
      setFailures((previous) => {
        if (message === null && !previous.has(host)) return previous;
        if (message !== null && previous.get(host) === message) return previous;
        const next = new Map(previous);
        if (message === null) next.delete(host);
        else next.set(host, message);
        return next;
      });
    };
    panel.addEventListener(CANVAS_FAILURE_EVENT, failure);
    return () => panel.removeEventListener(CANVAS_FAILURE_EVENT, failure);
  }, []);
  return (
    <section ref={panelRef} data-canvas-panel className={`panel ${className}`} aria-label={title}>
      <header className="panel-header" onFocusCapture={event => {
        const header = event.currentTarget;
        const control = event.target;
        if (!(control instanceof HTMLElement) || !control.matches(":focus-visible") || header.scrollWidth <= header.clientWidth) return;
        const viewport = header.getBoundingClientRect();
        const target = control.getBoundingClientRect();
        const left = viewport.left + header.clientLeft + 2;
        const right = viewport.left + header.clientLeft + header.clientWidth - 2;
        // Only this header scrolls; keyboard focus must expose the whole control.
        if (target.right > right) header.scrollLeft += target.right - right;
        else if (target.left < left) header.scrollLeft -= left - target.left;
      }}>
        <div className="panel-heading">
          {icon && <span className="panel-icon">{icon}</span>}
          <div className="panel-titles">
            <h2 className="panel-title">
              {title}
              {value !== undefined && <span className="panel-value">{value}</span>}
            </h2>
            {subtitle && <span className="panel-subtitle">{subtitle}</span>}
          </div>
        </div>
        {actions && <div className="panel-actions">{actions}</div>}
      </header>
      <div className={`panel-body ${bodyClassName}`}>
        {children}
        {failures.size > 0 && (
          <div className="panel-render-error" role="alert">
            <strong>{title} could not be drawn</strong>
            <span>Chart pixels are unavailable. Market data collection continues.</span>
            {[...failures.values()].map((message, index) => <span key={index}>{message}</span>)}
            <Button onClick={() => {
              for (const host of failures.keys()) host.dispatchEvent(new Event(CANVAS_RETRY_EVENT));
            }}>Retry drawing</Button>
          </div>
        )}
      </div>
      {footer && <footer className="panel-footer">{footer}</footer>}
    </section>
  );
}

// ─── Stat chip ───────────────────────────────────────────────────
export function Stat({
  label,
  value,
  sub,
  tone,
  title,
}: {
  label: string;
  value: ReactNode;
  sub?: ReactNode;
  tone?: "buy" | "sell" | "warn" | "accent" | "muted" | "vwap" | "poc";
  title?: string;
}) {
  return (
    <div className="stat" title={title}>
      <span className="stat-label">{label}</span>
      <span className={`stat-value ${tone ? `tone-${tone}` : ""}`}>{value}</span>
      {sub !== undefined && <span className="stat-sub">{sub}</span>}
    </div>
  );
}

// ─── Popover menu ────────────────────────────────────────────────
export function Menu({
  label,
  ariaLabel,
  children,
  align = "right",
  buttonClassName = "",
}: {
  label: ReactNode;
  ariaLabel?: string;
  children: ReactNode;
  align?: "left" | "right";
  buttonClassName?: string;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent) => {
      if (ref.current && !ref.current.contains(event.target as Node)) setOpen(false);
    };
    const escape = (event: KeyboardEvent) => event.key === "Escape" && setOpen(false);
    window.addEventListener("mousedown", close);
    window.addEventListener("keydown", escape);
    return () => {
      window.removeEventListener("mousedown", close);
      window.removeEventListener("keydown", escape);
    };
  }, [open]);
  return (
    <div className="menu" ref={ref}>
      <Button
        className={`${buttonClassName} ${open ? "is-active" : ""}`}
        aria-label={ariaLabel}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        {label}
      </Button>
      {open && (
        <div className={`menu-popover menu-${align}`} role="menu">
          {children}
        </div>
      )}
    </div>
  );
}

export function MenuCheckbox({
  checked,
  onChange,
  label,
  hint,
}: {
  checked: boolean;
  onChange: (checked: boolean) => void;
  label: string;
  hint?: string;
}) {
  return (
    <label className="menu-item" role="menuitemcheckbox" aria-checked={checked}>
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      <span className="menu-check" aria-hidden />
      <span className="menu-item-text">
        <span>{label}</span>
        {hint && <small>{hint}</small>}
      </span>
    </label>
  );
}

export function MenuSection({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="menu-section">
      <div className="menu-section-title">{title}</div>
      {children}
    </div>
  );
}

export function EmptyState({ children }: { children: ReactNode }) {
  return <div className="empty-state">{children}</div>;
}

import { createContext, useContext, useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { compact, exact } from './format';
import { traderReason } from './terminal-incident';

export function Value({ value, className = '' }: { value: string | null | undefined; className?: string }) {
  return <span className={`number ${className}`} title={exact(value)}>{compact(value)}</span>;
}
export const ReasonPresentation = createContext<'trader' | 'diagnostic'>('trader');

export function Reasons({ reasons, diagnostic }: { reasons: readonly string[]; diagnostic?: boolean }) {
  const presentation = useContext(ReasonPresentation);
  if (!reasons.length) return null;
  const raw = [...new Set(reasons)];
  const exactReasons = <ul className="reasons">{raw.map(reason => <li key={reason}><code>{reason}</code></li>)}</ul>;
  if (diagnostic ?? presentation === 'diagnostic') return exactReasons;
  return <><ul className="reasons">{[...new Set(raw.map(traderReason))].map(reason => <li key={reason}>{reason}</li>)}</ul>
    <details><summary>Diagnostic reason codes</summary>{exactReasons}</details></>;
}
export function Details({ title = 'Evidence', value, lazy = false, active = true }: { title?: string; value: unknown; lazy?: boolean; active?: boolean }) {
  const disclosure = useRef<HTMLDetailsElement>(null);
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    if (!lazy) return;
    const node = disclosure.current;
    if (!node) return;
    const sync = () => setVisible(active && node.open && !node.closest('[hidden], [inert], details:not([open])'));
    // A nested disclosure may stay open when its containing menu closes.
    // Suspend only opt-in analytical bodies; ordinary evidence remains eager.
    const observer = new MutationObserver(sync);
    for (let ancestor: HTMLElement | null = node; ancestor; ancestor = ancestor.parentElement) {
      observer.observe(ancestor, { attributes: true, attributeFilter: ['open', 'hidden', 'inert'] });
    }
    sync();
    return () => observer.disconnect();
  }, [lazy, active]);
  return <details ref={disclosure} className="evidence"><summary>{title}</summary>{(!lazy || (active && visible)) && <pre>{JSON.stringify(value, null, 2)}</pre>}</details>;
}
export function Panel({ title, extra, children, className = '' }: { title: string; extra?: ReactNode; children: ReactNode; className?: string }) {
  return <section className={`panel ${className}`}><header className="panel-heading"><h2>{title}</h2>{extra}</header>{children}</section>;
}
export function Empty({ children }: { children: ReactNode }) { return <p className="empty">{children}</p>; }

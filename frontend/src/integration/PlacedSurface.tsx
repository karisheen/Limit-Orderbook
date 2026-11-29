import { useLayoutEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { createPortal } from 'react-dom';
import './native-sidecar.css';

/** Placement owns only this wrapper; the portal and its evidence owners stay mounted. */
export function PlacedSurface({ target, children }: { target: HTMLElement | null; children: ReactNode }) {
  const anchor = useRef<HTMLDivElement>(null);
  const [container] = useState(() => {
    const element = document.createElement('div');
    element.className = 'placed-surface native-surface';
    return element;
  });
  useLayoutEffect(() => {
    const destination = target ?? anchor.current;
    if (!destination || container.parentElement === destination) return;
    const focused = container.contains(document.activeElement) ? document.activeElement as HTMLElement : null;
    // moveBefore preserves focus and browser-owned state when supported. The
    // fallback restores only focus lost by this move, never unrelated focus.
    const movable = destination as HTMLElement & { moveBefore?: (node: Node, before: Node | null) => void };
    if (movable.moveBefore && container.isConnected && destination.isConnected) movable.moveBefore(container, null);
    else destination.appendChild(container);
    if (focused && document.activeElement === document.body && focused.isConnected
      && !focused.closest('[hidden], [inert]') && focused.getClientRects().length) focused.focus({ preventScroll: true });
  }, [target, container]);
  useLayoutEffect(() => () => { container.remove(); }, [container]);
  return <><div ref={anchor} className="placed-surface-anchor" />{createPortal(children, container)}</>;
}

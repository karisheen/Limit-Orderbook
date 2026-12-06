import type { ReactNode, RefObject } from 'react';
import type { VisualGrid } from './api';
import type { ChartCursor } from './market-charts-model';
import { LiquidityInspectionReadout } from './LiquidityLandscape';

/** Inspector chrome survives canvas clears; only the matching drawn selection supplies its body. */
export function ChartInspector({ open, id, width, closeRef, onClose, drawn, expected, cursor, children }: {
  open: boolean; id?: string; width: number; closeRef?: RefObject<HTMLButtonElement | null>; onClose?: () => void;
  drawn: VisualGrid | null; expected: VisualGrid | null | undefined; cursor: ChartCursor | null; children: ReactNode;
}) {
  return <aside id={id} className="m4-chart-inspector" style={{ width }} aria-label="Chart Inspector" hidden={!open}>
    <div className="m4-chart-inspector-header" style={{ flexWrap: 'wrap', position: 'static' }}><strong>Inspector · Exact measurement</strong>{onClose ? <button ref={closeRef} aria-label="Close Chart Inspector" onClick={onClose}>Close</button> : null}</div>
    <p>Historical inspection is separate from the current book and tape. A cursor is not a replay seek; receive-time samples cannot be joined to exchange-time OHLCV without evidence.</p>
    {expected && (!drawn || drawn === expected && !cursor)
      ? <span role="status" data-testid="liquidity-inspection-withheld">Landscape selection withheld · awaiting a matching native repaint and pane admission. Exact measurement returns to native navigation.</span>
      : <LiquidityInspectionReadout drawn={drawn} expected={expected}>{children}</LiquidityInspectionReadout>}
  </aside>;
}

import { useCallback, useEffect, useRef, useState } from 'react';
import type { Frame, VisualGrid, VisualizationAck } from './api';
import { errorMessage } from './api';

export interface ChartMeasurement {
  view_id: string; session_id: string; generation: string; frame_id: string; frame_status: Frame['status'];
  source_id: string; source_mode: Frame['source']['mode']; instrument_id: string;
  clock_id: string; source_identity: string; scope_id: string | null; published_mono_ns: string;
  draw_ms: number; receive_ms: number; upper_bound_ms: number | null; error: string | null;
}

export interface ChartPaneReceipt extends ChartMeasurement {
  pane_id: 'heatmap' | 'flow'; clock_scope_revision: number;
}

export function useChartTelemetry(frame: Frame | null, view: VisualGrid | null, acknowledge: (viewId: string, duration: number, signal: AbortSignal) => Promise<VisualizationAck>, options?: {
  clockScopeRevision: number;
  onMeasurement: (measurement: ChartMeasurement) => void;
}) {
  const identity = frame ? `${frame.session_id}:${frame.generation}:${frame.source.mode}:${frame.source.id}:${frame.selection.instrument_id}:${options?.clockScopeRevision ?? 0}` : '';
  const current = useRef({ identity, frame, view, onMeasurement: options?.onMeasurement });
  current.current = { identity, frame, view, onMeasurement: options?.onMeasurement };
  const sent = useRef(new Set<string>());
  const pending = useRef<AbortController | null>(null);
  const [measurement, setMeasurement] = useState<ChartMeasurement | null>(null);
  useEffect(() => {
    sent.current.clear(); pending.current?.abort(); setMeasurement(null);
    return () => pending.current?.abort();
  }, [identity]);
  const onPaint = useCallback((paint: { view_id: string; receive_to_paint_ms: number; draw_ms: number }) => {
    const scope = current.current;
    if (!scope.view || scope.view.view_id !== paint.view_id || document.visibilityState !== 'visible' || sent.current.has(paint.view_id)) return;
    const owner = scope.frame;
    const painted = scope.view;
    if (!owner || painted.generation !== owner.generation || painted.instrument_id !== owner.selection.instrument_id
      || painted.time_axis.clock_id !== painted.clock_id) return;
    if (!Number.isFinite(paint.receive_to_paint_ms) || paint.receive_to_paint_ms < 0 || paint.receive_to_paint_ms > 60000) return;
    sent.current.add(paint.view_id);
    if (sent.current.size > 64) sent.current.delete(sent.current.values().next().value!);
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    const value: ChartMeasurement = {
      view_id: paint.view_id, session_id: owner.session_id, generation: painted.generation,
      frame_id: owner.frame_id, frame_status: owner.status, source_id: owner.source.id, source_mode: owner.source.mode,
      instrument_id: painted.instrument_id, clock_id: painted.clock_id, source_identity: painted.time_axis.source_identity,
      scope_id: painted.time_axis.scope_id, published_mono_ns: painted.published_mono_ns,
      draw_ms: paint.draw_ms, receive_ms: paint.receive_to_paint_ms, upper_bound_ms: null, error: null,
    };
    // Capture the pane/scope handoff at paint, not when a later ACK settles.
    const report = (next: ChartMeasurement) => {
      setMeasurement(next);
      scope.onMeasurement?.(next);
    };
    report(value);
    void acknowledge(paint.view_id, paint.receive_to_paint_ms, controller.signal).then(result => {
      if (!controller.signal.aborted && current.current.identity === scope.identity) report({ ...value, upper_bound_ms: result.publish_to_ack_upper_bound_ms });
    }).catch(cause => {
      if (!controller.signal.aborted && current.current.identity === scope.identity) report({ ...value, error: errorMessage(cause) });
    });
  }, [acknowledge]);
  return { measurement, onPaint };
}

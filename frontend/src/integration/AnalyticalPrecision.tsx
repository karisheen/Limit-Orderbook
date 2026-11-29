import { createContext, useContext, useMemo, useState } from 'react';
import type { Dispatch, ReactNode, SetStateAction } from 'react';
import type { AnalyticalPrecision, DisplayPrecision } from '../format';

const nativePrecision: AnalyticalPrecision = { price: 'exact', quantity: 'exact' };
const PrecisionContext = createContext<{ value: AnalyticalPrecision; setValue: Dispatch<SetStateAction<AnalyticalPrecision>> } | null>(null);

/** Transient presentation settings only; never persisted or passed to native queries. */
export function PrecisionProvider({ children }: { children: ReactNode }) {
  const [value, setValue] = useState<AnalyticalPrecision>(nativePrecision);
  const context = useMemo(() => ({ value, setValue }), [value]);
  return <PrecisionContext.Provider value={context}>{children}</PrecisionContext.Provider>;
}

export function useAnalyticalPrecision(): AnalyticalPrecision {
  return useContext(PrecisionContext)?.value ?? nativePrecision;
}

export function PrecisionControls() {
  const context = useContext(PrecisionContext);
  if (!context) throw new Error('PrecisionControls requires PrecisionProvider');
  const { value, setValue } = context;
  return <details className="analytical-precision">
    <summary>Precision</summary>
    <div className="analytical-precision__options">
      {(['price', 'quantity'] as const).map(field => <label key={field}>
        {field === 'price' ? 'Price' : 'Quantity'}
        <select aria-label={`${field === 'price' ? 'Price' : 'Quantity'} display precision`} value={value[field]} onChange={event => {
          const next = event.currentTarget.value as DisplayPrecision;
          if (next === 'exact' || next === '2' || next === '4' || next === '8') setValue(previous => ({ ...previous, [field]: next }));
        }}>
          <option value="exact">Native exact</option>
          <option value="2">2 decimals</option>
          <option value="4">4 decimals</option>
          <option value="8">8 decimals</option>
        </select>
      </label>)}
      <small>Display only · ≈ rounded · exact evidence remains available</small>
    </div>
  </details>;
}

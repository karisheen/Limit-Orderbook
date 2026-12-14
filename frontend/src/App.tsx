import { lazy, Suspense } from 'react';

const ReservoirStudy = lazy(() => import('./history/ReservoirStudy'));
const NativeTerminal = lazy(async () => {
  const [{ default: Terminal }, { NativeProvider }] = await Promise.all([
    import('./orderflow/components/Terminal'),
    import('./integration/NativeContext'),
  ]);
  return { default: () => <NativeProvider><Terminal /></NativeProvider> };
});

export default function App() {
  if (new URLSearchParams(window.location.search).get('study') === 'reservoir') {
    return <Suspense fallback={<p role="status">Opening historical study…</p>}><ReservoirStudy /></Suspense>;
  }
  return <Suspense fallback={<p role="status">Opening terminal…</p>}><NativeTerminal /></Suspense>;
}

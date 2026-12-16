import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { applyTheme, DEFAULT_THEME } from '../orderflow/lib/theme';
import rawStudy from './reservoir.json?raw';
import { parseStudy, studyAt } from './study-model';
import type { StudyBar, StudyMarket } from './study-model';
import { StudyChart } from './StudyChart';
import { StudyDepth, StudyTape } from './StudyDepth';
import { StudyFlow, StudyLiquidity } from './StudyFlow';
import './study.css';

const study = parseStudy(rawStudy);
const initialMs = Date.UTC(2026, 10, 17, 4, 9, 31);
const clamp = (time: number) => Math.max(study.startMs, Math.min(study.endMs, time));
const clock = (time: number) => new Date(time).toISOString().slice(11, 19);
const preciseClock = (time: number) => new Date(time).toISOString().slice(11, 23);
const instant = (time: number) => new Date(time).toISOString();

function requireMarket(symbol: string): StudyMarket {
  const market = study.markets.find(item => item.symbol === symbol);
  if (!market) throw new Error(`Historical market ${symbol} is not present in the licensed extract.`);
  return market;
}

// Publisher candle timestamps denote bar opens; never present an unfinished bar as a price.
function lastClosedBar(market: StudyMarket, atMs: number): StudyBar | undefined {
  const bars = market.candles;
  let low = 0;
  let high = bars.length;
  while (low < high) {
    const mid = (low + high) >>> 1;
    if (bars[mid]![0] + 60_000 <= atMs) low = mid + 1;
    else high = mid;
  }
  return bars[low - 1];
}

export default function ReservoirStudy() {
  const [atMs, setAtMs] = useState(() => clamp(initialMs));
  const [selected, setSelected] = useState('BTC');
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(4);
  const cursor = useRef(atMs);
  const marketStrip = useRef<HTMLElement>(null);
  const market = requireMarket(selected);
  const view = useMemo(() => studyAt(market, atMs), [market, atMs]);
  const selectedBar = lastClosedBar(market, atMs);
  const latestFill = view.trades[view.trades.length - 1];
  const touch = view.book;

  useEffect(() => { applyTheme(DEFAULT_THEME); }, []);
  useLayoutEffect(() => {
    const strip = marketStrip.current;
    const active = strip?.querySelector<HTMLButtonElement>('[aria-pressed="true"]');
    if (!strip || !active) return;
    const stripRect = strip.getBoundingClientRect();
    const activeRect = active.getBoundingClientRect();
    if (activeRect.left < stripRect.left) strip.scrollLeft += activeRect.left - stripRect.left;
    else if (activeRect.right > stripRect.right) strip.scrollLeft += activeRect.right - stripRect.right;
  }, [selected]);
  useEffect(() => {
    if (!playing) return;
    let frame = 0;
    let previous = performance.now();
    let elapsed = 0;
    const advance = (now: number) => {
      elapsed += (now - previous) * speed;
      previous = now;
      // Bound paints, not historical time: all readings still use the exact cursor.
      if (elapsed >= 50) {
        const next = Math.min(study.endMs, cursor.current + Math.floor(elapsed));
        elapsed = 0;
        cursor.current = next;
        setAtMs(next);
        if (next === study.endMs) { setPlaying(false); return; }
      }
      frame = requestAnimationFrame(advance);
    };
    frame = requestAnimationFrame(advance);
    return () => cancelAnimationFrame(frame);
  }, [playing, speed]);

  const seek = (value: number) => {
    const next = clamp(value);
    cursor.current = next;
    setAtMs(next);
    if (next === study.endMs) setPlaying(false);
  };

  return <main className="reservoir-study" data-testid="reservoir-study" aria-label="Historical reservoir study">
    <header className="study-command">
      <div className="study-command-top">
        <div className="study-identity"><span className="tapephase-wordmark">Tapephase</span><span className="study-state">Historical</span></div>
        <div className="study-scope"><strong>Hyperliquid perps</strong><span>17 Nov 2026 UTC</span><span>USDC settlement</span><span className="study-scope-note">Publisher 1m candles · top-20 L2 sampled 1m · crossed fills</span></div>
        <a className="study-return" href="/">Return to normal terminal <span aria-hidden="true">↗</span></a>
      </div>
      <nav ref={marketStrip} className="study-markets" aria-label="Historical markets">{study.markets.map(item => {
        const bar = lastClosedBar(item, atMs);
        return <button key={item.symbol} type="button" className="study-market" aria-label={`Select ${item.symbol} perpetual`} aria-pressed={selected === item.symbol} onClick={() => setSelected(item.symbol)}>
          <span className="study-market-primary"><span className="study-market-name">{item.symbol}<span className="study-market-quote"> / {item.quote}</span></span><span className="study-market-price">{bar ? bar[4] : '—'}</span></span>
          <span className="study-market-time">{bar ? <>Closed 1m · <time dateTime={instant(bar[0] + 60_000)}>{clock(bar[0] + 60_000)} UTC</time></> : 'No closed bar'}</span>
        </button>;
      })}</nav>
      <div className="study-transport" aria-label="Historical playback controls">
        <div className="study-transport-controls"><button type="button" className="study-play" aria-label={playing ? 'Pause historical study' : 'Play historical study'} onClick={() => {
          if (!playing && cursor.current === study.endMs) seek(study.startMs);
          setPlaying(value => !value);
        }}><span aria-hidden="true">{playing ? 'Ⅱ' : '▶'}</span> {playing ? 'Pause' : 'Play'}</button>
          <label className="study-speed">Speed <select aria-label="Historical speed" value={speed} onChange={event => setSpeed(Number(event.target.value))}>{[1, 2, 4, 8, 16].map(rate => <option key={rate} value={rate}>{rate}×</option>)}</select></label>
          <span className="study-clock-label">UTC</span><time data-testid="study-playhead" dateTime={instant(atMs)}>{preciseClock(atMs)}</time>
          <details className="study-time-jump"><summary>Set time</summary><label>Seek to UTC <input aria-label="Historical clock" type="time" step="1" min={clock(study.startMs)} max={clock(study.endMs)} value={clock(atMs)} onChange={event => { if (event.target.value) seek(Date.UTC(2026, 10, 17, ...event.target.value.split(':').map(Number) as [number, number, number])); }} /></label></details>
        </div>
        <div className="study-timeline"><span>{clock(study.startMs)}</span><input aria-label="Historical time" type="range" min={study.startMs} max={study.endMs} step="1000" value={atMs} onChange={event => seek(Number(event.target.value))} /><span>{clock(study.endMs)}</span></div>
      </div>
    </header>

    <div className="study-readout" aria-label="Selected market evidence"><div className="study-readout-market"><span className="study-eyebrow">SELECTED MARKET</span><strong>{market.symbol}<span> / {market.quote}</span></strong><span>Hyperliquid perp</span></div>
      <div className="study-readout-item"><span className="study-eyebrow">LAST CLOSED 1M</span><strong>{selectedBar?.[4] ?? '—'}</strong><span>{selectedBar ? <>Closed <time dateTime={instant(selectedBar[0] + 60_000)}>{clock(selectedBar[0] + 60_000)} UTC</time></> : 'No closed candle'}</span></div>
      <div className="study-readout-item"><span className="study-eyebrow">SAMPLED TOUCH · TOP 20</span><strong>{touch ? <><span className="study-buy">{touch[2][0]?.[0] ?? '—'}</span><span className="study-touch-divider"> / </span><span className="study-sell">{touch[3][0]?.[0] ?? '—'}</span></> : '—'}</strong><span>{touch ? <>Sampled <time dateTime={instant(touch[0])}>{preciseClock(touch[0])} UTC</time> · block {touch[1]}</> : 'No book sample in window'}</span></div>
      <div className="study-readout-item"><span className="study-eyebrow">LAST CROSSED FILL</span><strong className={latestFill ? (latestFill[1] === 'buy' ? 'study-buy' : 'study-sell') : undefined}>{latestFill ? `${latestFill[2]} · ${latestFill[3]} ${market.symbol}` : '—'}</strong><span>{latestFill ? <>{latestFill[1].toUpperCase()} · <time dateTime={instant(latestFill[0])}>{preciseClock(latestFill[0])} UTC</time></> : 'No crossed fills in window'}</span></div>
    </div>

    <div className="study-workspace">
      <div className="study-chart-cell"><StudyChart view={view} /></div>
      <div className="study-depth-cell"><StudyDepth view={view} /></div>
      <div className="study-tape-cell"><StudyTape view={view} /></div>
      <div className="study-flow-cell"><StudyFlow view={view} /></div>
      <div className="study-liquidity-cell"><StudyLiquidity view={view} /></div>
    </div>

    <footer className="study-footer">Not live; no account/funding/index/mark · Data: <a href="https://hydromancer.xyz/" target="_blank" rel="noopener noreferrer">Hydromancer B.V.</a> · <a href="https://reservoir.hydromancer.xyz/" target="_blank" rel="noopener noreferrer">Hydromancer Reservoir (reservoir.hydromancer.xyz)</a> · <a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noopener noreferrer">CC BY 4.0</a> · <a href="https://huggingface.co/datasets/Hydromancer/hyperliquid-reservoir/tree/6b40203b4363771c26d4b1ecfda7dca92263e3d4" target="_blank" rel="noopener noreferrer" aria-label={`Official HF mirror revision ${study.revision}`} title={study.revision}>HF rev {study.revision.slice(0, 8)}</a> · Modified: six perps, UTC window; 1m publisher candles/top-20 L2 samples, crossed fills.</footer>
  </main>;
}

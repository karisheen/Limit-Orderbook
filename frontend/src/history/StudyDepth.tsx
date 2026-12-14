import { useLayoutEffect, useMemo, useRef } from 'react';
import type { CSSProperties, Ref } from 'react';
import { depthFraction, depthMaximum } from '../depth-ladder-model';
import { exact } from '../format';
import type { StudyLevel, StudyTrade, StudyView } from './study-model';
import './study-depth.css';

const RECENT_EXECUTIONS = 240;

function utcTime(ms: number) {
  const iso = new Date(ms).toISOString();
  return { iso, clock: `${iso.slice(11, 23)} UTC` };
}

function BookSide({ side, levels, maximum, scrollRef }: {
  side: 'ask' | 'bid';
  levels: readonly StudyLevel[];
  maximum: string | null;
  scrollRef?: Ref<HTMLDivElement>;
}) {
  return <div className={`history-book-side history-book-${side}`} ref={scrollRef} role="region"
    aria-label={side === 'ask' ? 'Ask levels, highest price to best ask' : 'Bid levels, best bid to lowest price'} tabIndex={0}>
    {levels.length ? <table>
      <caption className="history-sr-only">{side === 'ask' ? 'Sampled asks' : 'Sampled bids'} · price, resting size and order count</caption>
      <thead className="history-sr-only"><tr><th scope="col">Price</th><th scope="col">Size</th><th scope="col">Orders</th></tr></thead>
      <tbody>{levels.map((level, index) => {
        const [price, size, orders] = level;
        const fraction = maximum === null ? null : depthFraction(size, maximum);
        return <tr key={`${price}:${index}`} className={index === (side === 'ask' ? levels.length - 1 : 0) ? 'history-book-best' : undefined}>
          <td className="history-book-price" title={price}>{price}</td>
          <td className="history-book-size" title={size} style={{ '--rest-width': `${(fraction ?? 0) * 100}%` } as CSSProperties}>
            {fraction !== null && <span className="history-book-bar" aria-hidden="true" />}
            <span>{size}</span>
          </td>
          <td className="history-book-orders" title={String(orders)}>{orders}</td>
        </tr>;
      })}</tbody>
    </table> : <p className="history-book-empty">No {side} levels in this sample</p>}
  </div>;
}

/** Minute-sampled, top-20 resting book. The two scroll regions retain the touch in view. */
export function StudyDepth({ view }: { view: StudyView }) {
  const askScroll = useRef<HTMLDivElement>(null);
  const book = view.book;
  const { bids, asks, maximum } = useMemo(() => {
    if (!book) return { bids: [] as readonly StudyLevel[], asks: [] as readonly StudyLevel[], maximum: null };
    const bids = book[2];
    const asks = [...book[3]].reverse();
    return { bids, asks, maximum: depthMaximum([...bids, ...asks].map(level => level[1])) };
  }, [book]);
  useLayoutEffect(() => {
    const scroll = askScroll.current;
    if (scroll) scroll.scrollTop = scroll.scrollHeight;
  }, [book, view.market.symbol]);
  useLayoutEffect(() => {
    const scroll = askScroll.current;
    if (!scroll) return;
    const observer = new ResizeObserver(() => { scroll.scrollTop = scroll.scrollHeight; });
    observer.observe(scroll);
    return () => observer.disconnect();
  }, []);
  const sampled = book ? utcTime(book[0]) : null;
  const bestBid = bids[0]?.[0] ?? null;
  const bestAsk = asks[asks.length - 1]?.[0] ?? null;

  return <section className="history-book" aria-label="Sampled L2" data-book-ms={book?.[0]}>
    <header className="history-book-heading">
      <div className="history-book-title"><h2>Sampled L2</h2><span>1m</span></div>
      <div className="history-book-provenance">{book && sampled
        ? <><time dateTime={sampled.iso}>{sampled.clock}</time><span title={book[1]}>Block {book[1]}</span></>
        : <span>No sample at cursor</span>}</div>
    </header>
    <div className="history-book-columns" aria-hidden="true"><span>PRICE {view.market.quote}</span><span>SIZE {view.market.symbol}</span><span>ORD</span></div>
    <BookSide side="ask" levels={asks} maximum={maximum} scrollRef={askScroll} />
    <div className="history-book-touch" aria-label={`Sampled touch: bid ${exact(bestBid)}, ask ${exact(bestAsk)}, spread ${exact(view.spread)} ${view.market.quote}`}>
      <span><small>BID</small><strong className="history-book-bid-value" title={bestBid ?? undefined}>{exact(bestBid)}</strong></span>
      <span className="history-book-spread"><small>SPREAD</small><strong title={view.spread ?? undefined}>{exact(view.spread)}</strong></span>
      <span><small>ASK</small><strong className="history-book-ask-value" title={bestAsk ?? undefined}>{exact(bestAsk)}</strong></span>
    </div>
    <BookSide side="bid" levels={bids} maximum={maximum} />
  </section>;
}

/** Only source-selected crossed executions; ties remain in source order reversed for latest-first display. */
export function StudyTape({ view }: { view: StudyView }) {
  const trades = view.trades;
  const recent = useMemo(() => {
    const rows: { trade: StudyTrade; index: number }[] = [];
    for (let index = trades.length - 1; index >= Math.max(0, trades.length - RECENT_EXECUTIONS); index--) {
      rows.push({ trade: trades[index]!, index });
    }
    return rows;
  }, [trades]);

  return <section className="history-tape" aria-label="Crossed executions">
    <header className="history-tape-heading">
      <h2>Crossed executions</h2>
      <span title={trades.length ? `Latest ${recent.length} of ${trades.length} crossed rows; equal timestamps unsequenced` : undefined}>
        {trades.length ? `Latest ${recent.length} / ${trades.length} · ties unsequenced` : 'No crossed executions by cursor'}
      </span>
    </header>
    <div className="history-tape-scroll" role="region" aria-label="Recent crossed executions, newest timestamp first" tabIndex={0}>
      <table>
        <thead><tr><th scope="col">TIME UTC</th><th scope="col">PRICE {view.market.quote}</th><th scope="col">SIZE {view.market.symbol}</th><th scope="col">SIDE</th></tr></thead>
        <tbody>{recent.map(({ trade, index }, position) => {
          const [timeMs, side, price, size] = trade;
          const time = utcTime(timeMs);
          return <tr key={index} data-trade-ms={timeMs} data-side={side}
            className={position === 0 || recent[position - 1]?.trade[0] !== timeMs ? 'history-tape-time-boundary' : undefined}>
            <td><time dateTime={time.iso}>{time.clock}</time></td>
            <td title={price}>{price}</td>
            <td title={size}>{size}</td>
            <td className="history-tape-side">{side}</td>
          </tr>;
        })}</tbody>
      </table>
    </div>
  </section>;
}

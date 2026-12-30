// Shared trade-history analytics.
//
// Mirrors the aggregation used on the Trade History page so the Dashboard
// shows identical numbers. Computes Realized P&L via FIFO buy/sell matching
// per symbol — naive sellValue − buyValue is wrong whenever BUY qty != SELL qty.

export const computeDaySummary = (orders) => {
  const filled = (orders || []).filter((o) => o.status === 'COMPLETE');

  let totalBuyValue = 0, totalSellValue = 0, totalBuyQty = 0, totalSellQty = 0;
  let realizedPnl = 0;
  let openQty = 0;

  const bySymbol = {};
  filled.forEach((o) => {
    const sym = o.tradingsymbol || 'UNKNOWN';
    if (!bySymbol[sym]) bySymbol[sym] = [];
    bySymbol[sym].push(o);

    const price = Number(o.average_price) || Number(o.price) || 0;
    const qty = Number(o.quantity) || 0;
    const value = price * qty;
    if (o.transaction_type === 'BUY') { totalBuyValue += value; totalBuyQty += qty; }
    else { totalSellValue += value; totalSellQty += qty; }
  });

  Object.values(bySymbol).forEach((arr) => {
    const sorted = [...arr].sort((a, b) => String(a.time || '').localeCompare(String(b.time || '')));
    const buyQueue = [];
    const sellQueue = [];
    sorted.forEach((o) => {
      let qty = Number(o.quantity) || 0;
      const price = Number(o.average_price) || Number(o.price) || 0;
      if (qty <= 0) return;
      if (o.transaction_type === 'BUY') {
        while (qty > 0 && sellQueue.length > 0) {
          const head = sellQueue[0];
          const matched = Math.min(qty, head.qty);
          realizedPnl += (head.price - price) * matched;
          head.qty -= matched; qty -= matched;
          if (head.qty === 0) sellQueue.shift();
        }
        if (qty > 0) buyQueue.push({ qty, price });
      } else {
        while (qty > 0 && buyQueue.length > 0) {
          const head = buyQueue[0];
          const matched = Math.min(qty, head.qty);
          realizedPnl += (price - head.price) * matched;
          head.qty -= matched; qty -= matched;
          if (head.qty === 0) buyQueue.shift();
        }
        if (qty > 0) sellQueue.push({ qty, price });
      }
    });
    openQty += buyQueue.reduce((s, x) => s + x.qty, 0);
    openQty += sellQueue.reduce((s, x) => s + x.qty, 0);
  });

  return {
    totalBuyValue, totalSellValue, totalBuyQty, totalSellQty,
    pnl: realizedPnl,
    openQty,
    totalTraded: totalBuyValue + totalSellValue,
    filledCount: filled.length,
  };
};

// Compute full-history analytics (same shape as TradeHistory.jsx `analytics`).
// history is the array returned by api.strategy1TradeHistory() — newest first.
export const computeHistoryAnalytics = (history) => {
  let days = 0, filled = 0, buyVal = 0, sellVal = 0, winDays = 0, lossDays = 0;
  // Best is the biggest winning day, worst the biggest losing day; null when there is none.
  let bestDay = null, worstDay = null, totalPnl = 0;
  const perDay = [];
  for (const d of (history || [])) {
    const s = computeDaySummary(d.orders || []);
    if (s.filledCount === 0) continue;
    days += 1;
    filled += s.filledCount;
    buyVal += s.totalBuyValue;
    sellVal += s.totalSellValue;
    totalPnl += s.pnl;
    if (s.pnl > 0) winDays += 1;
    else if (s.pnl < 0) lossDays += 1;
    perDay.push({ date: d.date, pnl: s.pnl, filledCount: s.filledCount });
    if (s.pnl > (bestDay?.pnl ?? 0)) bestDay = { date: d.date, pnl: s.pnl };
    if (s.pnl < (worstDay?.pnl ?? 0)) worstDay = { date: d.date, pnl: s.pnl };
  }
  const winRate = days > 0 ? (winDays / days) * 100 : null;
  const avgDayPnl = days > 0 ? totalPnl / days : null;
  const wins = perDay.filter((d) => d.pnl > 0).map((d) => d.pnl);
  const losses = perDay.filter((d) => d.pnl < 0).map((d) => d.pnl);
  const avgWin = wins.length ? wins.reduce((s, v) => s + v, 0) / wins.length : null;
  const avgLoss = losses.length ? losses.reduce((s, v) => s + v, 0) / losses.length : null;
  const expectancy = (avgWin != null && avgLoss != null && days > 0)
    ? (avgWin * (winDays / days)) + (avgLoss * (lossDays / days))
    : avgDayPnl;
  const profitFactor = (losses.length && avgLoss !== 0)
    ? Math.abs(wins.reduce((s, v) => s + v, 0) / losses.reduce((s, v) => s + v, 0))
    : null;
  // Current streak (perDay newest-first)
  let currentStreakLen = 0, currentStreakSign = 0;
  for (const d of perDay) {
    const sign = d.pnl > 0 ? 1 : d.pnl < 0 ? -1 : 0;
    if (sign === 0) break;
    if (currentStreakLen === 0) { currentStreakSign = sign; currentStreakLen = 1; continue; }
    if (sign === currentStreakSign) currentStreakLen += 1; else break;
  }
  let longestWin = 0, longestLoss = 0, runW = 0, runL = 0;
  for (const d of [...perDay].reverse()) {
    if (d.pnl > 0) { runW += 1; runL = 0; longestWin = Math.max(longestWin, runW); }
    else if (d.pnl < 0) { runL += 1; runW = 0; longestLoss = Math.max(longestLoss, runL); }
    else { runW = 0; runL = 0; }
  }
  return {
    days, filled, buyVal, sellVal, totalPnl, winDays, lossDays, bestDay, worstDay,
    winRate, perDay, avgDayPnl, avgWin, avgLoss, expectancy, profitFactor,
    currentStreakLen, currentStreakSign, longestWin, longestLoss,
    totalTraded: buyVal + sellVal,
  };
};

// Filter history to a trailing window keyed by period id.
export const filterHistoryByPeriod = (history, period) => {
  if (!Array.isArray(history) || !history.length) return [];
  if (period === 'lifetime') return history;
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const start = new Date(today);
  if (period === 'today') {
    // No change — start=today
  } else if (period === 'week') {
    start.setDate(start.getDate() - 7);
  } else if (period === 'month') {
    start.setDate(start.getDate() - 30);
  } else if (period === 'year') {
    start.setDate(start.getDate() - 365);
  }
  // Local date parts: toISOString() is UTC, which in IST lands on the previous day.
  const startIso = [start.getFullYear(), start.getMonth() + 1, start.getDate()]
    .map((n) => String(n).padStart(2, '0')).join('-');
  return history.filter((d) => String(d.date || '') >= startIso);
};

export const fmtInr = (n, { signed = false, decimals = 0 } = {}) => {
  if (n == null || isNaN(n)) return '—';
  const sign = signed && n > 0 ? '+' : '';
  const neg = n < 0;
  const abs = Math.abs(n);
  const fixed = abs.toLocaleString('en-IN', { maximumFractionDigits: decimals, minimumFractionDigits: decimals });
  return `${neg ? '−' : sign}₹${fixed}`;
};

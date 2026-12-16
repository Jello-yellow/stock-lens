/* ChartKit: Lightweight Charts wrapper for daily candles (Stock Lens) and live 1-minute candles (Alpaca, Yahoo).
   Adds a crosshair read-out, a zoom range summary strip, and minute-gap filling for live data. */
(function () {
    'use strict';

    const LC = window.LightweightCharts;
    const COLORS = { sma20: '#4cc9f0', sma50: '#fbbf24', sma200: '#a78bfa', up: '#22c55e', down: '#ef4444' };
    const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
    const overlay = { sma20: true, sma50: true, sma200: true, volume: true };

    let chart = null;
    let mode = null;
    let container = null;
    let candleSeries = null;
    let volumeSeries = null;
    let smaSeries = {};
    let predLine = null;
    let dailyBars = [];
    let rangeBars = 252;

    // Bars of the series currently shown, plus lookup maps for the crosshair read-out.
    let seriesBars = [];
    let barMap = new Map();
    let barIndex = new Map();

    // live (1-minute) state
    let liveCandle = null;
    let liveVolume = null;
    let liveLastBar = null;
    let liveBarCount = 0;

    function isNum(v) { return typeof v === 'number' && Number.isFinite(v); }
    function messageEl() { return document.getElementById('chart-msg'); }
    function tipEl() { return document.getElementById('chart-tip'); }
    function rangeEl() { return document.getElementById('chart-range-info'); }
    function pad2(n) { return n < 10 ? '0' + n : String(n); }

    function fmtPrice(v) {
        if (!isNum(v)) return '—';
        return Math.abs(v) >= 1 ? '$' + v.toFixed(2) : '$' + v.toFixed(4);
    }
    function fmtVol(v) {
        const n = Number(v);
        if (!Number.isFinite(n)) return '—';
        if (n >= 1e9) return (n / 1e9).toFixed(2) + 'B';
        if (n >= 1e6) return (n / 1e6).toFixed(2) + 'M';
        if (n >= 1e3) return (n / 1e3).toFixed(1) + 'K';
        return String(Math.round(n));
    }
    function fmtSignedPct(cur, base) {
        if (!isNum(cur) || !isNum(base) || base === 0) return '—';
        const p = (cur / base - 1) * 100;
        return (p >= 0 ? '+' : '') + p.toFixed(2) + '%';
    }
    function fmtLongDate(dateStr) {
        const y = Number(dateStr.slice(0, 4));
        const m = Number(dateStr.slice(5, 7));
        const d = Number(dateStr.slice(8, 10));
        if (!isNum(y) || !isNum(m) || !isNum(d)) return dateStr;
        const dt = new Date(y, m - 1, d);
        return DAYS[dt.getDay()] + ', ' + MONTHS[m - 1] + ' ' + d + ', ' + y;
    }
    function fmtLocalDateTime(unix) {
        const d = new Date(unix * 1000);
        return MONTHS[d.getMonth()] + ' ' + d.getDate() + ' ' + pad2(d.getHours()) + ':' + pad2(d.getMinutes());
    }
    function fmtLocalShort(unix) {
        const d = new Date(unix * 1000);
        return MONTHS[d.getMonth()] + ' ' + d.getDate() + ', ' + pad2(d.getHours()) + ':' + pad2(d.getMinutes());
    }

    function showMessage(text) {
        const m = messageEl();
        if (!m) return;
        m.textContent = text || '';
        m.style.display = text ? 'block' : 'none';
    }

    function hideTip() {
        const tip = tipEl();
        if (tip) {
            tip.hidden = true;
            tip.innerHTML = '';
        }
    }

    function hideRangeInfo() {
        const el = rangeEl();
        if (el) {
            el.hidden = true;
            el.textContent = '';
        }
    }

    function destroy() {
        hideTip();
        hideRangeInfo();
        if (chart) {
            try { chart.remove(); } catch (_) { /* ignore */ }
        }
        chart = null;
        candleSeries = null;
        volumeSeries = null;
        smaSeries = {};
        predLine = null;
        liveCandle = null;
        liveVolume = null;
        liveLastBar = null;
        liveBarCount = 0;
        seriesBars = [];
        barMap = new Map();
        barIndex = new Map();
        mode = null;
    }

    function baseOptions(intraday) {
        const opts = {
            autoSize: true,
            layout: {
                background: { type: LC.ColorType.Solid, color: '#101b2d' },
                textColor: '#8fa3bf',
                fontSize: 11,
                fontFamily: 'Segoe UI, Arial, sans-serif'
            },
            grid: {
                vertLines: { color: 'rgba(143,163,191,0.07)' },
                horzLines: { color: 'rgba(143,163,191,0.07)' }
            },
            crosshair: { mode: LC.CrosshairMode.Normal },
            rightPriceScale: { borderColor: 'rgba(143,163,191,0.2)' },
            timeScale: {
                borderColor: 'rgba(143,163,191,0.2)',
                timeVisible: !!intraday,
                secondsVisible: false,
                rightOffset: 6,
                barSpacing: 6,
                minBarSpacing: 0.001
            }
        };
        if (intraday) {
            // Show intraday times in the user's local clock and make them readable when zoomed in.
            opts.localization = {
                timeFormatter: function (time) { return fmtLocalDateTime(Number(time)); }
            };
            opts.timeScale.tickMarkFormatter = function (time, tickMarkType) {
                const t = Number(time);
                if (!Number.isFinite(t)) return String(time);
                const d = new Date(t * 1000);
                if (tickMarkType === 0) return String(d.getFullYear());
                if (tickMarkType === 1) return MONTHS[d.getMonth()];
                if (tickMarkType === 2) return MONTHS[d.getMonth()] + ' ' + d.getDate();
                return pad2(d.getHours()) + ':' + pad2(d.getMinutes());
            };
        }
        return opts;
    }

    function rebuildBarMaps() {
        barMap = new Map();
        barIndex = new Map();
        for (let i = 0; i < seriesBars.length; i++) {
            const b = seriesBars[i];
            if (!b) continue;
            barMap.set(b.time, b);
            barIndex.set(b.time, i);
        }
    }

    function tipRow(label, value, cls) {
        return '<span>' + label + '</span><b' + (cls ? ' class="' + cls + '"' : '') + '>' + value + '</b>';
    }

    function handleCrosshair(param) {
        const tip = tipEl();
        if (!tip) return;
        if (!param || param.time === undefined || param.time === null || !param.point ||
            param.point.x < 0 || param.point.y < 0 || !barMap.size) {
            hideTip();
            return;
        }
        const bar = barMap.get(param.time);
        if (!bar) {
            hideTip();
            return;
        }
        const idx = barIndex.get(param.time);
        const prev = (idx !== undefined && idx > 0) ? seriesBars[idx - 1] : null;
        const base = prev ? prev.close : bar.open;
        const chg = isNum(base) && base !== 0 ? (bar.close / base - 1) * 100 : null;
        const cls = chg === null ? '' : (chg >= 0 ? 'up' : 'down');
        const head = mode === 'daily' ? fmtLongDate(bar.time) : fmtLocalDateTime(bar.time);

        let html = '<div class="chart-tip-head">' + head + '</div><div class="chart-tip-grid">';
        html += tipRow('Open', fmtPrice(bar.open));
        html += tipRow('High', fmtPrice(bar.high));
        html += tipRow('Low', fmtPrice(bar.low));
        html += tipRow('Close', fmtPrice(bar.close));
        if (chg !== null) {
            html += tipRow('Change', (chg >= 0 ? '+' : '') + chg.toFixed(2) + '%', cls);
        }
        html += tipRow('Volume', fmtVol(bar.volume));
        if (mode === 'daily') {
            html += '<div class="sep"></div>';
            html += tipRow('SMA 20', isNum(bar.sma20) ? fmtPrice(bar.sma20) : '—');
            html += tipRow('SMA 50', isNum(bar.sma50) ? fmtPrice(bar.sma50) : '—');
            html += tipRow('SMA 200', isNum(bar.sma200) ? fmtPrice(bar.sma200) : '—');
        } else if (seriesBars.length) {
            html += '<div class="sep"></div>';
            html += tipRow('Bar', (idx + 1) + ' of ' + seriesBars.length);
            if (prev) {
                const diff = bar.close - prev.close;
                html += tipRow('Vs prev', (diff >= 0 ? '+' : '') + fmtPrice(Math.abs(diff)), cls);
            }
        }
        html += '</div>';
        tip.innerHTML = html;
        tip.hidden = false;
    }

    function updateRangeInfo() {
        const el = rangeEl();
        if (!el) return;
        if (!chart || !seriesBars.length) {
            hideRangeInfo();
            return;
        }
        const range = chart.timeScale().getVisibleLogicalRange();
        let from = 0;
        let to = seriesBars.length - 1;
        if (range) {
            from = Math.max(0, Math.ceil(range.from));
            to = Math.min(seriesBars.length - 1, Math.floor(range.to));
        }
        if (to < from) {
            hideRangeInfo();
            return;
        }
        let hi = -Infinity;
        let lo = Infinity;
        for (let i = from; i <= to; i++) {
            const b = seriesBars[i];
            if (!b) continue;
            if (b.high > hi) hi = b.high;
            if (b.low < lo) lo = b.low;
        }
        if (!Number.isFinite(hi) || !Number.isFinite(lo)) {
            hideRangeInfo();
            return;
        }
        const first = seriesBars[from];
        const last = seriesBars[to];
        const count = to - from + 1;
        const chg = isNum(first.open) && first.open !== 0 ? (last.close / first.open - 1) * 100 : null;
        const startLabel = mode === 'daily' ? first.time : fmtLocalDateTime(first.time);
        const endLabel = mode === 'daily' ? last.time : fmtLocalDateTime(last.time);
        const unit = mode === 'daily' ? 'days' : '1-min bars';
        el.textContent = 'Visible range: ' + startLabel + ' → ' + endLabel +
            ' · High ' + fmtPrice(hi) + ' · Low ' + fmtPrice(lo) +
            (chg !== null ? ' · Change ' + (chg >= 0 ? '+' : '') + chg.toFixed(2) + '%' : '') +
            ' · ' + count + ' ' + unit;
        el.hidden = false;
    }

    /* ---------------- daily mode ---------------- */

    function initDaily(el, bars, opts) {
        if (!el || !LC) return;
        destroy();
        container = el;
        mode = 'daily';
        dailyBars = Array.isArray(bars) ? bars : [];
        if (opts) {
            if (opts.overlays) Object.assign(overlay, opts.overlays);
            if (isNum(opts.rangeBars) || opts.rangeBars === Infinity) rangeBars = opts.rangeBars;
        }
        chart = LC.createChart(el, baseOptions(false));

        candleSeries = chart.addSeries(LC.CandlestickSeries, {
            upColor: COLORS.up,
            downColor: COLORS.down,
            wickUpColor: COLORS.up,
            wickDownColor: COLORS.down,
            borderVisible: false,
            priceFormat: { type: 'price', precision: 2, minMove: 0.01 }
        });

        volumeSeries = chart.addSeries(LC.HistogramSeries, {
            priceFormat: { type: 'volume' },
            priceScaleId: '',
            lastValueVisible: false,
            priceLineVisible: false,
            visible: overlay.volume !== false
        });
        volumeSeries.priceScale().applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });

        smaSeries = {};
        ['sma20', 'sma50', 'sma200'].forEach(function (key) {
            smaSeries[key] = chart.addSeries(LC.LineSeries, {
                color: COLORS[key],
                lineWidth: 2,
                priceLineVisible: false,
                lastValueVisible: false,
                crosshairMarkerVisible: false,
                visible: overlay[key] !== false
            });
        });

        chart.subscribeCrosshairMove(handleCrosshair);
        chart.timeScale().subscribeVisibleLogicalRangeChange(updateRangeInfo);

        renderDailySeries();
        if (!dailyBars.length) {
            showMessage("No price history yet. Click 'Refresh Data' in the sidebar to watch this stock.");
        } else {
            showMessage('');
        }
    }

    function renderDailySeries() {
        if (mode !== 'daily' || !chart) return;
        const candles = [];
        const volumes = [];
        const smaData = { sma20: [], sma50: [], sma200: [] };

        for (const b of dailyBars) {
            if (!b || typeof b.time !== 'string') continue;
            candles.push({ time: b.time, open: b.open, high: b.high, low: b.low, close: b.close });
            volumes.push({
                time: b.time,
                value: b.volume || 0,
                color: b.close >= b.open ? 'rgba(34,197,94,0.32)' : 'rgba(239,68,68,0.32)'
            });
            ['sma20', 'sma50', 'sma200'].forEach(function (key) {
                if (isNum(b[key])) smaData[key].push({ time: b.time, value: b[key] });
            });
        }

        candleSeries.setData(candles);
        volumeSeries.setData(volumes);
        ['sma20', 'sma50', 'sma200'].forEach(function (key) { smaSeries[key].setData(smaData[key]); });

        seriesBars = dailyBars.filter(function (b) { return b && typeof b.time === 'string'; });
        rebuildBarMaps();
        applyRange();
        updateRangeInfo();
    }

    function applyRange() {
        if (mode !== 'daily' || !chart || !seriesBars.length) return;
        const n = seriesBars.length;
        const count = rangeBars === Infinity ? n + 5 : Math.min(n, rangeBars);
        // Short ranges get less empty space on the right so the candles stay large.
        const padRight = rangeBars !== Infinity && rangeBars <= 22 ? 2 : 4;
        chart.timeScale().setVisibleLogicalRange({
            from: Math.max(0, n - count - 0.5),
            to: n + padRight
        });
        updateRangeInfo();
    }

    function setRange(count) {
        rangeBars = count;
        applyRange();
    }

    function setOverlay(name, on) {
        overlay[name] = !!on;
        if (mode !== 'daily' || !chart) return;
        ['sma20', 'sma50', 'sma200'].forEach(function (key) {
            if (smaSeries[key]) smaSeries[key].applyOptions({ visible: overlay[key] !== false });
        });
        if (volumeSeries) volumeSeries.applyOptions({ visible: overlay.volume !== false });
    }

    function setPrediction(pred) {
        if (mode !== 'daily' || !chart || !candleSeries) return;
        if (predLine) {
            try { candleSeries.removePriceLine(predLine); } catch (_) { /* ignore */ }
            predLine = null;
        }
        if (!pred || !isNum(pred.price)) return;
        const sig = pred.signal || 'NEUTRAL';
        const prob = isNum(pred.prob_up) ? Math.round(pred.prob_up * 100) + '%' : '';
        const color = sig === 'UP' ? COLORS.up : sig === 'DOWN' ? COLORS.down : '#8fa3bf';
        const arrow = sig === 'UP' ? '▲' : sig === 'DOWN' ? '▼' : '●';
        predLine = candleSeries.createPriceLine({
            price: pred.price,
            color: color,
            lineWidth: 1,
            lineStyle: (LC.LineStyle && LC.LineStyle.Dashed) || 2,
            axisLabelVisible: true,
            title: 'Next ' + arrow + ' ' + prob
        });
    }

    /* ---------------- live 1-minute mode ---------------- */

    function initLive(el, symbol, feed) {
        if (!el || !LC) return;
        destroy();
        container = el;
        mode = 'live';
        seriesBars = [];
        barMap = new Map();
        barIndex = new Map();
        chart = LC.createChart(el, baseOptions(true));

        liveCandle = chart.addSeries(LC.CandlestickSeries, {
            upColor: COLORS.up,
            downColor: COLORS.down,
            wickUpColor: COLORS.up,
            wickDownColor: COLORS.down,
            borderVisible: false,
            priceFormat: { type: 'price', precision: 2, minMove: 0.01 }
        });
        liveVolume = chart.addSeries(LC.HistogramSeries, {
            priceFormat: { type: 'volume' },
            priceScaleId: '',
            lastValueVisible: false,
            priceLineVisible: false
        });
        liveVolume.priceScale().applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
        chart.subscribeCrosshairMove(handleCrosshair);
        chart.timeScale().subscribeVisibleLogicalRangeChange(updateRangeInfo);
        liveLastBar = null;
        liveBarCount = 0;
    }

    function liveLoading(symbol, feed) {
        const el = container || document.getElementById('tvchart');
        initLive(el, symbol, feed);
        showMessage('Loading 1-minute history for ' + (symbol || '') + ' (' + (feed || 'IEX') + ')...');
    }

    function normBar(raw) {
        if (!raw) return null;
        const volume = Number(raw.volume);
        const bar = {
            time: Number(raw.time),
            open: Number(raw.open),
            high: Number(raw.high),
            low: Number(raw.low),
            close: Number(raw.close),
            volume: Number.isFinite(volume) ? volume : 0
        };
        if (!Number.isFinite(bar.time) || !Number.isFinite(bar.open) ||
            !Number.isFinite(bar.high) || !Number.isFinite(bar.low) || !Number.isFinite(bar.close)) {
            return null;
        }
        return bar;
    }

    function toCandle(bar) { return { time: bar.time, open: bar.open, high: bar.high, low: bar.low, close: bar.close }; }
    function toVolume(bar) {
        return {
            time: bar.time,
            value: bar.volume || 0,
            color: bar.close >= bar.open ? 'rgba(34,197,94,0.35)' : 'rgba(239,68,68,0.35)'
        };
    }

    function flatBar(time, price) {
        return { time: time, open: price, high: price, low: price, close: price, volume: 0 };
    }

    /* Fill missing minutes inside a session with flat bars at the last close.
       Overnight and weekend breaks (larger than 3 hours) are left as session breaks. */
    function fillMinuteGaps(bars) {
        if (!bars || bars.length < 2) return bars || [];
        const out = [];
        let prev = null;
        for (const bar of bars) {
            if (prev) {
                const gap = bar.time - prev.time;
                if (gap > 60 && gap <= 180 * 60 && gap % 60 === 0) {
                    for (let t = prev.time + 60; t < bar.time; t += 60) {
                        out.push(flatBar(t, prev.close));
                    }
                }
            }
            out.push(bar);
            prev = bar;
        }
        return out;
    }

    function isAtRightEdge() {
        if (!chart || liveBarCount === 0) return true;
        const range = chart.timeScale().getVisibleLogicalRange();
        if (!range) return true;
        return range.to >= liveBarCount - 2;
    }

    function cleanLiveBars(bars) {
        const clean = [];
        const seen = new Set();
        for (const raw of bars) {
            const bar = normBar(raw);
            if (!bar || seen.has(bar.time)) continue;
            seen.add(bar.time);
            clean.push(bar);
        }
        clean.sort(function (a, b) { return a.time - b.time; });
        return clean;
    }

    function applyLiveBar(raw) {
        const bar = normBar(raw);
        if (!bar || !liveCandle || !liveVolume) return;
        if (!liveLastBar || bar.time > liveLastBar.time) {
            const keepRight = isAtRightEdge();
            if (liveLastBar) {
                const gap = bar.time - liveLastBar.time;
                if (gap > 60 && gap <= 180 * 60 && gap % 60 === 0) {
                    for (let t = liveLastBar.time + 60; t < bar.time; t += 60) {
                        const flat = flatBar(t, liveLastBar.close);
                        liveCandle.update(toCandle(flat));
                        liveVolume.update(toVolume(flat));
                        seriesBars.push(flat);
                    }
                }
            }
            liveCandle.update(toCandle(bar));
            liveVolume.update(toVolume(bar));
            liveLastBar = bar;
            seriesBars.push(bar);
            liveBarCount = seriesBars.length;
            rebuildBarMaps();
            if (keepRight && chart) chart.timeScale().scrollToRealTime();
            updateRangeInfo();
        } else if (bar.time === liveLastBar.time) {
            const merged = {
                time: bar.time,
                open: bar.open,
                high: bar.high,
                low: bar.low,
                close: bar.close,
                volume: bar.volume
            };
            liveCandle.update(toCandle(merged));
            liveVolume.update(toVolume(merged));
            liveLastBar = merged;
            if (seriesBars.length && seriesBars[seriesBars.length - 1].time === merged.time) {
                seriesBars[seriesBars.length - 1] = merged;
                barMap.set(merged.time, merged);
            }
        }
    }

    function applyLiveTrade(raw) {
        if (!raw) return;
        const price = Number(raw.price);
        const size = Number(raw.size) || 0;
        const time = Number(raw.time);
        if (!Number.isFinite(price) || !Number.isFinite(time)) return;
        const minute = Math.floor(time / 60) * 60;
        if (!liveLastBar) {
            applyLiveBar({ time: minute, open: price, high: price, low: price, close: price, volume: size });
        } else if (minute > liveLastBar.time) {
            applyLiveBar({ time: minute, open: price, high: price, low: price, close: price, volume: size });
        } else if (minute === liveLastBar.time) {
            applyLiveBar({
                time: minute,
                open: liveLastBar.open,
                high: Math.max(liveLastBar.high, price),
                low: Math.min(liveLastBar.low, price),
                close: price,
                volume: (liveLastBar.volume || 0) + size
            });
        }
    }

    function setLiveHistory(payload) {
        const data = payload || {};
        const bars = Array.isArray(data.bars) ? data.bars : [];
        if (mode !== 'live' || !liveCandle || !chart) {
            initLive(container || document.getElementById('tvchart'), data.symbol || '', data.feed || '');
        }
        if (!liveCandle || !chart) return;
        const clean = cleanLiveBars(bars);
        const full = fillMinuteGaps(clean);
        liveCandle.setData(full.map(toCandle));
        liveVolume.setData(full.map(toVolume));
        liveLastBar = clean.length ? clean[clean.length - 1] : null;
        seriesBars = full;
        liveBarCount = full.length;
        rebuildBarMaps();
        if (full.length > 0) {
            chart.timeScale().setVisibleLogicalRange({
                from: Math.max(0, full.length - 120),
                to: full.length + 4
            });
        }
        updateRangeInfo();
        hideTip();
        showMessage(full.length === 0 ? 'No history was returned.' : '');
    }

    /* Replace the live history with a fresh list (for polled sources such as Yahoo).
       Keeps the user's current view unless they were already at the right edge. */
    function liveUpdateHistory(payload) {
        const data = payload || {};
        const bars = Array.isArray(data.bars) ? data.bars : [];
        if (mode !== 'live' || !liveCandle || !chart) {
            setLiveHistory(payload);
            return;
        }
        const clean = cleanLiveBars(bars);
        if (!clean.length) return;
        const full = fillMinuteGaps(clean);
        const keepRight = isAtRightEdge();
        liveCandle.setData(full.map(toCandle));
        liveVolume.setData(full.map(toVolume));
        liveLastBar = clean[clean.length - 1];
        seriesBars = full;
        liveBarCount = full.length;
        rebuildBarMaps();
        if (keepRight && chart) chart.timeScale().scrollToRealTime();
        updateRangeInfo();
    }

    window.ChartKit = {
        initDaily: initDaily,
        renderDailySeries: renderDailySeries,
        setRange: setRange,
        setOverlay: setOverlay,
        setPrediction: setPrediction,
        showMessage: showMessage,
        initLive: initLive,
        liveLoading: liveLoading,
        setLiveHistory: setLiveHistory,
        liveUpdateHistory: liveUpdateHistory,
        liveApplyBar: applyLiveBar,
        liveTrade: applyLiveTrade,
        destroy: destroy,
        getMode: function () { return mode; }
    };
})();

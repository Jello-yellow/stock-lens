/* Stock Lens unified UI logic: combines the interactive chart and the learning dashboard. */
(function () {
    'use strict';

    const POOLED = 'POOLED';
    const RANGE_BARS = { '1D': 1, '1W': 5, '1M': 22, '3M': 66, '6M': 132, '1Y': 252, '2Y': 504, 'ALL': Infinity };
    const TICKER_RE = /^[A-Z0-9.\-^]{1,10}$/;
    const MODEL_CHOICES = [
        { value: 'AUTO', label: 'Auto (best model)' },
        { value: 'Logistic Regression', label: 'Logistic Regression' },
        { value: 'Gradient Boosting', label: 'Gradient Boosting' },
        { value: 'Ensemble', label: 'Ensemble' }
    ];

    const TAB_INFO = {
        chart: ['Chart', 'Interactive daily candles with moving averages, volume and next-session prediction'],
        dashboard: ['Dashboard', 'All watched stocks, latest signals and model accuracy'],
        patterns: ['Patterns', 'Named conditions and how the next session behaved after them'],
        learn: ['Learn & Predict', 'How the algorithm learns, self-calibrates from outcomes and predicts the next session'],
        bots: ['Bots', 'One bot per row · add the same stock with different models · click a row to inspect that bot in Learn & Predict'],
        model: ['Model', 'Walk-forward validation results; older days train, later days test, no shuffling'],
        log: ['Activity Log', 'Every fetch, learn, predict and resolve step']
    };

    const state = {
        overview: null,
        selected: null,
        selectedBotId: null,
        detail: null,
        patterns: null,
        patternsTicker: POOLED,
        modelFocus: null,
        tab: 'chart',
        chartMode: 'daily',
        range: '1Y',
        hlPeriod: 'month',
        overlays: { sma20: true, sma50: true, sma200: true, volume: true },
        busy: false,
        hasData: false,
        alwaysLearn: false,
        nextLearnAt: null,
        sessionCycles: 0,
        lastRefresh: 0,
        logSeq: 0,
        hasBridge: false,
        liveSource: 'alpaca',
        live: { symbol: null, feed: 'iex', loaded: false, hasCreds: false, source: 'alpaca', timer: null, fetching: false },
        booted: false
    };

    let refreshInFlight = false;
    let refreshQueued = false;
    let selectionSeq = 0;
    let pollTimer = null;
    let searchTimer = null;

    function $(id) { return document.getElementById(id); }

    /* ---------------- formatting ---------------- */
    function esc(text) {
        return String(text == null ? '' : text).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }
    function isNum(v) { return typeof v === 'number' && Number.isFinite(v); }
    function fmtPrice(v) {
        if (!isNum(v)) return '—';
        return Math.abs(v) >= 1
            ? '$' + v.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
            : '$' + v.toFixed(4);
    }
    function fmtPct(v, digits) {
        if (!isNum(v)) return '—';
        return (v * 100).toFixed(digits == null ? 1 : digits) + '%';
    }
    function fmtSignedPct(v, digits) {
        if (!isNum(v)) return '—';
        const d = digits == null ? 1 : digits;
        return (v >= 0 ? '+' : '') + (v * 100).toFixed(d) + '%';
    }
    // Call band for P(up); must match SIGNAL_UP_AT / SIGNAL_DOWN_AT in backend/model.py.
    const SIGNAL_UP_PCT = 55;
    const SIGNAL_DOWN_PCT = 45;
    const NEUTRAL_BAND_TEXT = 'between ' + SIGNAL_DOWN_PCT + '% and ' + SIGNAL_UP_PCT + '%';

    function fmtNum(v, digits) {
        if (!isNum(v)) return '—';
        return Number(v).toFixed(digits == null ? 2 : digits);
    }
    function fmtMcap(v) {
        if (!isNum(v)) return '—';
        const a = Math.abs(v);
        if (a >= 1e12) return '$' + (v / 1e12).toFixed(2) + 'T';
        if (a >= 1e9) return '$' + (v / 1e9).toFixed(2) + 'B';
        if (a >= 1e6) return '$' + (v / 1e6).toFixed(2) + 'M';
        return '$' + v.toFixed(0);
    }
    function fmtNumPct(v, digits) {
        if (!isNum(v)) return '—';
        return Number(v).toFixed(digits == null ? 2 : digits) + '%';
    }
    function signalLabel(sig) {
        return sig === 'UP' ? '▲ UP' : sig === 'DOWN' ? '▼ DOWN' : sig === 'NEUTRAL' ? '● NEUTRAL' : '—';
    }
    function signalClass(sig) {
        return sig === 'UP' ? 'up' : sig === 'DOWN' ? 'down' : 'neutral';
    }
    function modelShort(name) {
        if (name === 'Logistic Regression') return 'Logistic';
        if (name === 'Gradient Boosting') return 'Boosting';
        if (name === 'Ensemble') return 'Ensemble';
        return name || '—';
    }
    function modelChoiceLabel(choice) {
        return choice === 'AUTO' || !choice ? 'Auto (best model)' : modelShort(choice);
    }

    /* ---------------- api ---------------- */
    async function api(path, options) {
        const res = await fetch(path, options || {});
        let data = null;
        try { data = await res.json(); } catch (_) { /* not json */ }
        if (!res.ok) {
            const detail = data && (data.detail || data.error);
            throw new Error(typeof detail === 'string' && detail ? detail : 'Request failed (' + res.status + ')');
        }
        return data;
    }
    function post(path, body) {
        return api(path, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body || {})
        });
    }

    let toastTimer = null;
    function toast(message, kind) {
        const el = $('toast');
        if (!el) return;
        el.textContent = message;
        el.className = 'toast show' + (kind ? ' ' + kind : '');
        clearTimeout(toastTimer);
        toastTimer = setTimeout(function () { el.className = 'toast'; }, 3800);
    }
    function handleError(err) {
        const msg = err && err.message ? err.message : String(err);
        toast(msg, 'error');
        setStatus(msg);
    }
    function setStatus(text) { if ($('status-text')) $('status-text').textContent = text || ''; }

    /* ---------------- status / polling ---------------- */
    function updateModeBadge() {
        const el = $('mode-badge');
        if (!el) return;
        el.textContent = 'LIVE · Yahoo Finance';
        el.className = 'badge';
    }
    function updateBusyUi() {
        const ids = ['btn-refresh', 'btn-learn', 'btn-learn-tab', 'btn-rescan', 'add-btn', 'btn-live-load', 'btn-add-bot'];
        ids.forEach(function (id) {
            const el = $(id);
            if (el) el.disabled = !!state.busy;
        });
        const botStock = $('bot-stock-select');
        const botModel = $('bot-model-select');
        if (botStock) botStock.disabled = !!state.busy || !botStock.options.length;
        if (botModel) botModel.disabled = !!state.busy || !botModel.options.length;
        if ($('btn-add-bot') && (!botModel || !botModel.options.length)) $('btn-add-bot').disabled = true;
        document.querySelectorAll('.model-choice-select').forEach(function (el) {
            el.disabled = !!state.busy;
        });
    }
    function fmtEta(seconds) {
        if (!isNum(seconds)) return 'soon';
        if (seconds <= 0) return 'due now';
        if (seconds < 60) return 'in ' + Math.ceil(seconds) + 's';
        return 'in ' + Math.ceil(seconds / 60) + ' min';
    }

    function updateAutoBadge() {
        const badge = $('auto-badge');
        const nextEl = $('auto-next');
        const on = !!state.alwaysLearn;
        if (badge) {
            if (!on) {
                badge.textContent = 'ALWAYS LEARNING · OFF';
                badge.className = 'badge auto-badge off';
            } else if (state.busy) {
                badge.textContent = 'ALWAYS LEARNING · RUNNING';
                badge.className = 'badge auto-badge on';
            } else {
                const eta = isNum(state.nextLearnAt) ? state.nextLearnAt - Date.now() / 1000 : null;
                badge.textContent = 'ALWAYS LEARNING · ' + (eta != null && eta <= 0 ? 'NEXT CYCLE DUE' : 'ON · ' + fmtEta(eta).toUpperCase());
                badge.className = 'badge auto-badge on';
            }
        }
        if (nextEl) {
            if (!on) nextEl.textContent = 'Turn on to keep learning while the app stays open';
            else if (state.busy) nextEl.textContent = 'Cycle running: fetch, resolve, retrain, calibrate...';
            else {
                const eta = isNum(state.nextLearnAt) ? state.nextLearnAt - Date.now() / 1000 : null;
                nextEl.textContent = 'Next cycle ' + fmtEta(eta) + ' · ' + state.sessionCycles + ' cycle(s) this session';
            }
        }
    }

    function applyStatusBits(s, syncControls) {
        if (!s) return;
        state.busy = !!s.busy;
        state.hasData = !!s.has_data;
        state.alwaysLearn = !!(s.always_learn !== undefined ? s.always_learn : s.auto_watch);
        state.nextLearnAt = isNum(s.next_learn_at) ? s.next_learn_at : null;
        state.sessionCycles = isNum(s.session_cycles) ? s.session_cycles : 0;
        if (s.status) setStatus(s.status);
        if (isNum(s.last_refresh) && s.last_refresh > 0) {
            state.lastRefresh = s.last_refresh;
            $('last-refresh').textContent = 'Last refresh: ' + new Date(s.last_refresh * 1000).toLocaleString();
        }
        if (syncControls) {
            const autoBox = $('chk-always');
            const intervalSel = $('sel-interval');
            if (autoBox) autoBox.checked = state.alwaysLearn;
            if (intervalSel) intervalSel.value = String(s.interval_min || 15);
        }
        updateModeBadge();
        updateAutoBadge();
        updateBusyUi();
    }

    function appendLogs(entries) {
        if (!entries || !entries.length) return;
        const box = $('log-box');
        if (!box) return;
        const atBottom = box.scrollTop + box.clientHeight >= box.scrollHeight - 30;
        const frag = document.createDocumentFragment();
        for (const e of entries) {
            const div = document.createElement('div');
            div.className = 'log-line';
            div.textContent = e.line;
            frag.appendChild(div);
        }
        box.appendChild(frag);
        while (box.children.length > 500) box.removeChild(box.firstChild);
        if (atBottom) box.scrollTop = box.scrollHeight;
        state.logSeq = entries[entries.length - 1].seq;
    }

    async function pollStatus() {
        clearTimeout(pollTimer);
        try {
            const s = await api('/api/status?since=' + state.logSeq);
            const prevBusy = state.busy;
            applyStatusBits(s, false);
            appendLogs(s.logs || []);
            if (prevBusy && !s.busy) {
                state.booted = true;
                await refreshAll();
                toast('Job finished', 'ok');
            } else if (!state.booted) {
                state.booted = true;
                await refreshAll();
            }
        } catch (_) {
            /* backend may still be starting */
        }
        pollTimer = setTimeout(pollStatus, 1000);
    }

    /* ---------------- highs & lows (month / quarter / year) ---------------- */
    const MONTH_NAMES = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

    function aggregatePeriods(bars, period) {
        const map = new Map();
        for (const b of bars || []) {
            if (!b || typeof b.time !== 'string' || b.time.length < 10) continue;
            const y = Number(b.time.slice(0, 4));
            const m = Number(b.time.slice(5, 7));
            const hi = Number(b.high);
            const lo = Number(b.low);
            const cl = Number(b.close);
            if (!Number.isFinite(y) || !Number.isFinite(m) || !isNum(hi) || !isNum(lo) || !isNum(cl)) continue;
            let key, label, sort;
            if (period === 'month') {
                key = b.time.slice(0, 7);
                label = MONTH_NAMES[m - 1] + ' ' + y;
                sort = y * 100 + m;
            } else if (period === 'quarter') {
                const q = Math.floor((m - 1) / 3) + 1;
                key = y + '-Q' + q;
                label = 'Q' + q + ' ' + y;
                sort = y * 10 + q;
            } else {
                key = String(y);
                label = String(y);
                sort = y;
            }
            let g = map.get(key);
            if (!g) {
                g = { key: key, label: label, sort: sort, high: hi, low: lo, highDate: b.time, lowDate: b.time, close: cl };
                map.set(key, g);
            }
            if (hi > g.high) { g.high = hi; g.highDate = b.time; }
            if (lo < g.low) { g.low = lo; g.lowDate = b.time; }
            g.close = cl;
        }
        return Array.from(map.values()).sort(function (a, b) { return b.sort - a.sort; });
    }

    function renderHighs() {
        const body = $('hl-body');
        const summary = $('hl-summary');
        if (!body || !summary) return;
        document.querySelectorAll('#hl-period .seg-btn').forEach(function (b) {
            b.classList.toggle('active', b.dataset.period === state.hlPeriod);
        });
        const bars = (state.detail && state.detail.bars) || [];
        body.innerHTML = '';
        if (!bars.length) {
            summary.innerHTML = '<div class="muted tiny">No price history yet. Click Refresh Data to load prices.</div>';
            body.innerHTML = '<tr><td colspan="4" class="muted">No daily prices yet.</td></tr>';
            return;
        }
        const monthly = aggregatePeriods(bars, 'month');
        const quarterly = aggregatePeriods(bars, 'quarter');
        const yearly = aggregatePeriods(bars, 'year');
        if (!monthly.length) {
            summary.innerHTML = '<div class="muted tiny">No daily prices yet.</div>';
            return;
        }
        const now = [
            { title: 'THIS MONTH', g: monthly[0] },
            { title: 'THIS QUARTER', g: quarterly[0] },
            { title: 'THIS YEAR', g: yearly[0] }
        ];
        summary.innerHTML = now.map(function (n) {
            const range = n.g.low > 0 ? (n.g.high / n.g.low - 1) * 100 : null;
            return '<div class="hl-now">' +
                '<div class="hl-now-title">' + esc(n.title) + '</div>' +
                '<div class="hl-now-period">' + esc(n.g.label) + '</div>' +
                '<div class="hl-now-row"><span class="muted tiny">High</span><span class="num up" title="' + esc(n.g.highDate) + '">' + fmtPrice(n.g.high) + '</span></div>' +
                '<div class="hl-now-row"><span class="muted tiny">Low</span><span class="num down" title="' + esc(n.g.lowDate) + '">' + fmtPrice(n.g.low) + '</span></div>' +
                (range != null ? '<div class="hl-now-range muted tiny">Range ' + range.toFixed(1) + '%</div>' : '') +
                '</div>';
        }).join('');

        const rows = state.hlPeriod === 'quarter' ? quarterly : state.hlPeriod === 'year' ? yearly : monthly;
        const maxRows = state.hlPeriod === 'month' ? 24 : state.hlPeriod === 'quarter' ? 16 : 100;
        rows.slice(0, maxRows).forEach(function (g, idx) {
            const range = g.low > 0 ? (g.high / g.low - 1) * 100 : null;
            const tr = document.createElement('tr');
            tr.innerHTML = '<td>' + esc(g.label) + (idx === 0 ? '<span class="hl-now-tag">now</span>' : '') + '</td>' +
                '<td class="num up" title="' + esc(g.highDate) + '">' + fmtPrice(g.high) + '</td>' +
                '<td class="num down" title="' + esc(g.lowDate) + '">' + fmtPrice(g.low) + '</td>' +
                '<td class="num">' + (range != null ? range.toFixed(1) + '%' : '—') + '</td>';
            body.appendChild(tr);
        });
    }

    /* ---------------- learn & predict tab ---------------- */
    const FEATURE_LABELS = {
        ret_1d: '1-day return',
        ret_5d: '5-day return',
        ret_20d: '20-day return',
        ret_60d: '60-day return',
        price_sma20: 'Price vs 20-day average',
        price_sma50: 'Price vs 50-day average',
        sma10_sma50: '10-day vs 50-day average',
        sma50_sma200: '50-day vs 200-day average',
        rsi_14: 'RSI (14-day)',
        macd_hist: 'MACD histogram (scaled)',
        bb_pos: 'Bollinger band position',
        bb_width: 'Bollinger band width',
        vol_20: '20-day volatility (annualized)',
        vol_ratio_5_20: 'Short vs long volatility',
        volume_ratio: 'Volume vs 20-day average',
        volume_change: '1-day volume change',
        gap_ret: 'Overnight gap (open vs prior close)',
        intraday_ret: 'Intraday move (close vs open)',
        range_pct: 'High-low range vs close',
        close_pos: "Close position in day's range",
        high_52w: 'Price vs 52-week high',
        drawdown_60: 'Drawdown from 60-day high',
        up_days_5: 'Up days in last 5 days',
        mkt_ret_1d: 'S&P 500 1-day return',
        mkt_ret_5d: 'S&P 500 5-day return',
        mkt_ret_20d: 'S&P 500 20-day return',
        beta_60: '60-day beta vs S&P 500',
        rel_strength_20: '20-day strength vs S&P 500',
        vix_level: 'VIX level',
        vix_change_5d: 'VIX 5-day change'
    };

    function classBarRow(name, color, pct, valueText) {
        const width = Math.max(0, Math.min(100, pct)).toFixed(1);
        return '<div class="class-bar-row"><span class="class-bar-label" style="color:' + color + '">' + name + '</span>' +
            '<span class="class-bar-track"><span class="class-bar-fill" style="width:' + width + '%;background:' + color + '"></span></span>' +
            '<span class="class-bar-val">' + esc(valueText) + '</span></div>';
    }

    function fmtFeatureValue(v) {
        if (!isNum(v)) return '—';
        const a = Math.abs(v);
        if (a !== 0 && a < 0.001) return v.toExponential(2);
        return a < 1 ? v.toFixed(3) : v.toFixed(2);
    }

    function populateModelSelect(sel) {
        if (!sel) return;
        sel.innerHTML = '';
        for (const opt of MODEL_CHOICES) {
            const o = document.createElement('option');
            o.value = opt.value;
            o.textContent = opt.label;
            sel.appendChild(o);
        }
    }

    function makeModelSelect(value, ticker, botId) {
        const sel = document.createElement('select');
        sel.className = 'select small model-choice-select';
        sel.dataset.modelChoice = ticker;
        if (botId != null) sel.dataset.botId = String(botId);
        sel.title = 'Pick the model for this ' + ticker + ' bot, or let Auto choose the best one.';
        populateModelSelect(sel);
        sel.value = value || 'AUTO';
        sel.addEventListener('click', function (ev) { ev.stopPropagation(); });
        sel.addEventListener('change', function (ev) {
            ev.stopPropagation();
            changeModelChoice(ticker, sel.value, botId);
        });
        return sel;
    }

    async function changeModelChoice(ticker, choice, botId) {
        if (!ticker) return;
        if (state.busy) {
            toast('A job is running. Wait for it to finish, then change the model.', 'error');
            await refreshAll();
            return;
        }
        try {
            const res = botId != null
                ? await post('/api/bot-choice', { bot_id: botId, choice: choice })
                : await post('/api/model-choice', { ticker: ticker, choice: choice });
            const label = modelChoiceLabel(choice);
            const who = ticker + (botId != null ? ' bot #' + botId : '');
            if (res && res.started) {
                state.busy = true;
                state.booted = true;
                updateBusyUi();
                setStatus('Retraining ' + who + ' with ' + label + '...');
                setTimeout(pollStatus, 200);
                toast('Model for ' + who + ' set to ' + label + '. Retraining...', 'ok');
            } else {
                toast('Model for ' + who + ' set to ' + label + '.', 'ok');
                await refreshAll();
            }
        } catch (err) {
            handleError(err);
            await refreshAll();
        }
    }

    async function addBot() {
        const stockSel = $('bot-stock-select');
        const modelSel = $('bot-model-select');
        if (!stockSel || !modelSel) return;
        const ticker = stockSel.value;
        const choice = modelSel.value;
        if (!ticker || !choice) return;
        if (state.busy) {
            toast('A job is running. Wait for it to finish, then add a bot.', 'error');
            return;
        }
        try {
            const res = await post('/api/bots', { action: 'add', ticker: ticker, choice: choice });
            const label = modelChoiceLabel(choice);
            if (res && res.started) {
                state.busy = true;
                state.booted = true;
                updateBusyUi();
                setStatus('Adding ' + ticker + ' bot (' + label + ')...');
                setTimeout(pollStatus, 200);
                toast('Added ' + ticker + ' bot with ' + label + '. Retraining...', 'ok');
            } else {
                toast('Added ' + ticker + ' bot with ' + label + '.', 'ok');
                await refreshAll();
            }
        } catch (err) {
            handleError(err);
            await refreshAll();
        }
    }

    async function changeBotOverwrite(botId, enabled) {
        const bot = ((state.overview && state.overview.bots) || []).find(function (b) { return b.id === botId; });
        if (!bot) return;
        if (state.busy) {
            toast('A job is running. Wait for it to finish, then change this bot.', 'error');
            await refreshAll();
            return;
        }
        try {
            const res = await post('/api/bots', { action: 'set-overwrite', bot_id: botId, enabled: enabled });
            const who = bot.ticker + ' bot #' + botId;
            bot.overwrite_training = enabled;
            if (res && res.started) {
                state.busy = true;
                state.booted = true;
                updateBusyUi();
                setStatus('Updating training data for ' + who + '...');
                setTimeout(pollStatus, 200);
                toast('Training data overwrite on for ' + who + '. Retraining...', 'ok');
            } else {
                toast('Training data overwrite ' + (enabled ? 'on' : 'off') + ' for ' + who + '.', 'ok');
                await refreshAll();
            }
        } catch (err) {
            handleError(err);
            await refreshAll();
        }
    }

    async function removeBot(botId) {
        const bot = ((state.overview && state.overview.bots) || []).find(function (b) { return b.id === botId; });
        if (!bot) return;
        if (state.busy) {
            toast('A job is running. Wait for it to finish, then remove a bot.', 'error');
            return;
        }
        if (!window.confirm('Remove the ' + modelChoiceLabel(bot.model_choice) + ' bot for ' + bot.ticker + '?')) return;
        try {
            await post('/api/bots', { action: 'remove', bot_id: botId });
            if (state.selectedBotId === botId) {
                const rest = ((state.overview && state.overview.bots) || []).filter(function (b) {
                    return b.ticker === bot.ticker && b.id !== botId;
                });
                state.selectedBotId = rest.length ? rest[0].id : null;
            }
            await refreshAll();
            toast('Removed ' + bot.ticker + ' bot with ' + modelChoiceLabel(bot.model_choice) + '.', 'ok');
        } catch (err) {
            handleError(err);
            await refreshAll();
        }
    }

    function renderLearn() {
        const wl = (state.overview && state.overview.watchlist) || [];
        const ticker = state.selected;
        const item = wl.find(function (w) { return w.ticker === ticker; }) || wl[0] || null;

        const selEl = $('learn-select');
        if (selEl) {
            selEl.innerHTML = '';
            for (const w of wl) {
                const o = document.createElement('option');
                o.value = w.ticker;
                o.textContent = w.ticker;
                selEl.appendChild(o);
            }
            if (ticker) selEl.value = ticker;
        }

        const allBots = (state.overview && state.overview.bots) || [];
        const selectedBot = allBots.find(function (b) { return b.id === state.selectedBotId && b.ticker === ticker; }) ||
            allBots.find(function (b) { return b.ticker === ticker; }) || null;
        const d = (state.detail && state.detail.ticker === ticker) ? state.detail : null;
        const stats = d && d.stats;
        const pred = d && d.prediction;
        const currentChoice = (selectedBot && selectedBot.model_choice) || (stats && stats.model_choice) || (item && item.model_choice) || 'AUTO';
        const modelSelEl = $('model-select');
        if (modelSelEl) modelSelEl.value = currentChoice;

        /* current prediction card */
        const botLabel = selectedBot && selectedBot.model_choice && selectedBot.model_choice !== 'AUTO'
            ? ' · ' + modelShort(selectedBot.model_choice) : '';
        $('learn-pred-title').textContent = 'CURRENT PREDICTION' + (ticker ? ' — ' + ticker + botLabel : '');
        const sigEl = $('learn-signal');
        if (!pred) {
            sigEl.textContent = '—';
            sigEl.className = 'big-sig neutral';
            $('learn-prob').textContent = '—';
            $('learn-pred-asof').textContent = 'no prediction yet';
            $('learn-conv-fill').style.width = '0%';
            $('learn-conv').textContent = 'Conviction —';
            $('learn-pred-note').textContent = 'No prediction yet for this stock. Click Learn & Predict to train the model and predict the next session.';
        } else {
            const sig = pred.signal || 'NEUTRAL';
            sigEl.textContent = signalLabel(sig);
            sigEl.className = 'big-sig ' + signalClass(sig);
            $('learn-prob').textContent = fmtPct(pred.prob_up);
            $('learn-pred-asof').textContent = 'as of ' + (pred.as_of_date || '—') + ' close · next session';
            const conv = isNum(pred.conviction) ? pred.conviction : 0;
            const color = sig === 'UP' ? '#34d399' : sig === 'DOWN' ? '#f87171' : '#8fa3bf';
            $('learn-conv-fill').style.width = Math.max(0, Math.min(100, conv * 100)) + '%';
            $('learn-conv-fill').style.background = color;
            $('learn-conv').textContent = 'Conviction ' + Math.round(conv * 100) + '% · neutral when P(up) is ' + NEUTRAL_BAND_TEXT;
            const lines = [];
            const labInfo = (stats && stats.label) || null;
            lines.push('Latest close ' + fmtPrice(pred.price) + ' · model ' + (pred.model_name || '—'));
            lines.push('Next-session call: ' + signalLabel(sig) + ' (' + fmtPct(pred.prob_up) + ' chance the next real move is up' +
                (labInfo && isNum(labInfo.threshold_at) ? '; a real move is more than ±' + fmtPct(labInfo.threshold_at, 2) : '') + ').');
            const calNow = stats && stats.calibration;
            if (calNow && calNow.applied) {
                lines.push('Self-calibrated from ' + calNow.directional_n + ' resolved outcomes (raw P(up) ' +
                    fmtPct(calNow.raw_prob_up) + ' → ' + fmtPct(calNow.prob_after) + ').');
            }
            lines.push('A statistical estimate, not advice.');
            $('learn-pred-note').innerHTML = lines.map(esc).join('<br>');
        }

        /* how this model learned */
        const m = (stats && stats.metrics) || {};
        const comp = (stats && stats.comparison) || {};
        const metrics = [];
        metrics.push(['Model chosen', stats ? modelShort(stats.model_name) : '—']);
        metrics.push(['Model mode', currentChoice === 'AUTO' ? 'Auto · picks the best' : 'Manual · ' + modelShort(currentChoice)]);
        if (stats && stats.auto_model && currentChoice !== 'AUTO' && stats.auto_model !== stats.model_name) {
            metrics.push(['Auto would pick', modelShort(stats.auto_model)]);
        }
        metrics.push(['Days learned', stats && stats.rows != null ? String(stats.rows) : '—']);
        metrics.push(['History used from', stats && stats.history_start ? stats.history_start : '—']);
        metrics.push(['Trained at', stats && stats.trained_at ? String(stats.trained_at).slice(0, 16).replace('T', ' ') : '—']);
        metrics.push(['Validation accuracy', fmtPct(m.accuracy)]);
        metrics.push(['Baseline accuracy', fmtPct(m.baseline_accuracy)]);
        metrics.push(['Vs baseline', isNum(m.accuracy_change) ? (m.accuracy_change >= 0 ? '+' : '') + (m.accuracy_change * 100).toFixed(1) + ' pts' : '—']);
        metrics.push(['AUC', fmtNum(m.auc, 3)]);
        metrics.push(['Precision', fmtPct(m.precision)]);
        metrics.push(['Recall', fmtPct(m.recall)]);
        metrics.push(['F1', fmtNum(m.f1, 2)]);
        metrics.push(['Log loss', fmtNum(m.log_loss, 3)]);
        const lab = (stats && stats.label) || null;
        if (lab) {
            const rp = lab.raw_probs || {};
            metrics.push(['Move cutoff today', '±' + fmtPct(lab.threshold_at, 2)]);
            metrics.push(['P(UP) raw', fmtPct(rp.UP)]);
            metrics.push(['P(FLAT) raw', fmtPct(rp.FLAT)]);
            metrics.push(['P(DOWN) raw', fmtPct(rp.DOWN)]);
        }
        if (comp['Logistic Regression'] && comp['Gradient Boosting']) {
            metrics.push(['Logistic AUC', fmtNum(comp['Logistic Regression'].auc, 3)]);
            metrics.push(['Boosting AUC', fmtNum(comp['Gradient Boosting'].auc, 3)]);
            if (comp['Ensemble']) metrics.push(['Ensemble AUC', fmtNum(comp['Ensemble'].auc, 3)]);
        }
        const cal = stats && stats.calibration;
        if (cal) {
            const calN = cal.directional_n || 0;
            metrics.push(['Self-calibration', cal.applied
                ? 'Active · ' + calN + ' outcomes'
                : 'Warm-up · ' + calN + '/' + (cal.min_samples || 30) + ' outcomes']);
            if (cal.applied) {
                metrics.push(['Calibration curve', 'slope ' + fmtNum(cal.slope, 2) + ' · shift ' + fmtNum(cal.intercept, 2)]);
            }
        }
        const imp = stats && stats.improvement;
        if (imp) {
            if (isNum(imp.accuracy_delta)) {
                metrics.push(['Accuracy vs last cycle', (imp.accuracy_delta >= 0 ? '+' : '') + (imp.accuracy_delta * 100).toFixed(1) + ' pts']);
            }
            if (isNum(imp.auc_delta)) {
                metrics.push(['AUC vs last cycle', (imp.auc_delta >= 0 ? '+' : '') + fmtNum(imp.auc_delta, 3)]);
            }
        }
        $('learn-metrics-sub').textContent = ticker ? ticker + ' · ' + (stats ? modelShort(stats.model_name) : 'not learned yet') : '';
        $('learn-metrics').innerHTML = metrics.map(function (r) {
            return '<div class="metric"><span>' + esc(r[0]) + '</span><b>' + esc(r[1]) + '</b></div>';
        }).join('');

        /* this stock's label details */
        const labTitle = $('label-stock-title');
        if (labTitle) {
            labTitle.textContent = ticker ? "THIS STOCK'S LABELS — " + ticker : "THIS STOCK'S LABELS";
            const labSub = $('label-stock-sub');
            const labNums = $('label-numbers');
            const labBars = $('label-bars');
            if (!lab) {
                labSub.textContent = '';
                labNums.innerHTML = '<div class="muted tiny">The label details appear after the model learns.</div>';
                labBars.innerHTML = '';
            } else {
                labSub.textContent = ticker ? modelShort(stats.model_name) : '';
                labNums.innerHTML =
                    '<div class="label-num"><span class="muted tiny">Move cutoff today</span><b>±' + fmtPct(lab.threshold_at, 2) + '</b></div>' +
                    '<div class="label-num"><span class="muted tiny">Typical daily move</span><b>' + fmtPct(lab.daily_sigma_at, 2) + '</b></div>' +
                    '<div class="label-num"><span class="muted tiny">Rule</span><b>' + Math.round((lab.vol_mult || 0.25) * 100) + '% of daily move</b></div>' +
                    '<div class="label-num"><span class="muted tiny">Floor / cap</span><b>' + fmtPct(lab.threshold_min, 2) + ' / ' + fmtPct(lab.threshold_max, 2) + '</b></div>';
                const counts = lab.counts || {};
                const total = (counts.UP || 0) + (counts.FLAT || 0) + (counts.DOWN || 0);
                const classColors = [['UP', '#34d399'], ['FLAT', '#fbbf24'], ['DOWN', '#f87171']];
                let html = '<div class="muted tiny" style="margin:6px 0 2px">Training days by class</div>';
                for (const c of classColors) {
                    const n = counts[c[0]] || 0;
                    const pct = total ? n / total * 100 : 0;
                    html += classBarRow(c[0], c[1], pct, n.toLocaleString() + ' · ' + pct.toFixed(1) + '%');
                }
                const rp = lab.raw_probs || {};
                if (isNum(rp.UP) || isNum(rp.FLAT) || isNum(rp.DOWN)) {
                    html += '<div class="muted tiny" style="margin:8px 0 2px">Model probabilities for the next session</div>';
                    for (const c of classColors) {
                        const p = rp[c[0]];
                        html += classBarRow(c[0], c[1], isNum(p) ? p * 100 : 0, isNum(p) ? (p * 100).toFixed(1) + '%' : '—');
                    }
                }
                labBars.innerHTML = html;
            }
        }

        /* what the model sees today */
        const fbody = $('learn-features-body');
        fbody.innerHTML = '';
        const lf = (stats && stats.latest_features) || null;
        if (!lf) {
            $('learn-features-sub').textContent = '';
            fbody.innerHTML = '<tr><td colspan="3" class="muted">No learned model yet for this stock. Click Learn & Predict.</td></tr>';
        } else {
            const keys = Object.keys(FEATURE_LABELS).filter(function (k) { return k in lf; })
                .concat(Object.keys(lf).filter(function (k) { return !(k in FEATURE_LABELS); }));
            for (const k of keys) {
                const tr = document.createElement('tr');
                tr.innerHTML = '<td><b>' + esc(FEATURE_LABELS[k] || k) + '</b></td>' +
                    '<td class="muted tiny">' + esc(k) + '</td>' +
                    '<td class="num">' + esc(fmtFeatureValue(lf[k])) + '</td>';
                fbody.appendChild(tr);
            }
            $('learn-features-sub').textContent = keys.length + ' features from the ' + ((stats && stats.as_of_date) || 'latest') + ' close';
        }

        /* what pushes the prediction */
        const dbody = $('learn-drivers-body');
        dbody.innerHTML = '';
        const drivers = (stats && stats.drivers) || [];
        $('learn-drivers-title').textContent = ticker ? 'WHAT PUSHES THE PREDICTION — ' + ticker : 'WHAT PUSHES THE PREDICTION';
        if (!drivers.length) {
            $('learn-drivers-note').textContent = 'Drivers appear after the model learns.';
            dbody.innerHTML = '<tr><td colspan="3" class="muted">No model yet.</td></tr>';
        } else {
            $('learn-drivers-note').textContent = stats.model_name === 'Logistic Regression'
                ? "Logistic Regression weights: each feature's share of influence and which way it pushes the odds, UP versus DOWN."
                : stats.model_name === 'Ensemble'
                    ? 'Ensemble averages Logistic and Boosting probabilities. Weights shown are from the Logistic component.'
                    : 'Gradient Boosting importances: how much each feature lifts the UP-class score, measured on the last validation block.';
            for (const dr of drivers) {
                const tr = document.createElement('tr');
                const dirCls = /up/i.test(dr.direction || '') ? 'up' : 'down';
                tr.innerHTML = '<td>' + esc(dr.label || dr.feature || '') + '</td>' +
                    '<td class="' + dirCls + '">' + esc(dr.direction || '—') + '</td>' +
                    '<td class="num">' + (isNum(dr.importance) ? dr.importance.toFixed(1) + '%' : '—') + '</td>';
                dbody.appendChild(tr);
            }
        }

        /* walk-forward blocks */
        const folds = (stats && stats.folds) || (item && item.folds) || [];
        const foldBody = $('learn-folds-body');
        foldBody.innerHTML = '';
        const foldModel = (stats && stats.model_name) || (item && item.model_name) || '';
        $('learn-folds-title').textContent = 'WALK-FORWARD BLOCKS' + (ticker ? ' — ' + ticker + ' (' + modelShort(foldModel) + ')' : '');
        if (!folds.length) {
            foldBody.innerHTML = '<tr><td colspan="7" class="muted">No learned model yet.</td></tr>';
        } else {
            for (const f of folds) {
                const tr = document.createElement('tr');
                tr.innerHTML = '<td>' + esc(f.fold) + '</td>' +
                    '<td class="num">' + esc(f.train_days) + '</td>' +
                    '<td class="num">' + esc(f.test_days) + '</td>' +
                    '<td>' + esc(f.test_start) + ' → ' + esc(f.test_end) + '</td>' +
                    '<td class="num">' + fmtPct(f.accuracy) + '</td>' +
                    '<td class="num">' + fmtPct(f.baseline_accuracy) + '</td>' +
                    '<td class="num">' + fmtNum(f.auc, 3) + '</td>';
                foldBody.appendChild(tr);
            }
        }

        /* recent predictions and outcomes */
        const recentBody = $('learn-recent-body');
        recentBody.innerHTML = '';
        const recent = (d && d.recent) || [];
        if (!recent.length) {
            recentBody.innerHTML = '<tr><td colspan="4" class="muted">No predictions recorded yet.</td></tr>';
        } else {
            for (const p of recent.slice(0, 8)) {
                let outcome = 'pending';
                let cls = 'muted';
                if (p.actual_direction) {
                    const ret = isNum(p.actual_return) ? ' ' + (p.actual_return >= 0 ? '+' : '') + (p.actual_return * 100).toFixed(2) + '%' : '';
                    if (p.correct === 1) { outcome = 'right' + ret; cls = 'up'; }
                    else if (p.correct === 0) { outcome = 'wrong' + ret; cls = 'down'; }
                    else { outcome = 'neutral' + ret; cls = 'muted'; }
                }
                const tr = document.createElement('tr');
                tr.innerHTML = '<td>' + esc(p.as_of_date || '—') + '</td>' +
                    '<td><span class="sig ' + signalClass(p.signal) + '">' + signalLabel(p.signal) + '</span></td>' +
                    '<td class="num">' + fmtPct(p.prob_up) + '</td>' +
                    '<td class="' + cls + '">' + esc(outcome) + '</td>';
                recentBody.appendChild(tr);
            }
        }

    }

    /* ---------------- bots page ---------------- */
    function populateBotForm() {
        const stockSel = $('bot-stock-select');
        const modelSel = $('bot-model-select');
        const addBtn = $('btn-add-bot');
        if (!stockSel || !modelSel || !addBtn) return;
        const wl = (state.overview && state.overview.watchlist) || [];
        const prevStock = stockSel.value;
        stockSel.innerHTML = '';
        for (const w of wl) {
            const o = document.createElement('option');
            o.value = w.ticker;
            o.textContent = w.ticker;
            stockSel.appendChild(o);
        }
        const stock = wl.some(function (w) { return w.ticker === prevStock; })
            ? prevStock
            : (wl.some(function (w) { return w.ticker === state.selected; }) ? state.selected : (wl.length ? wl[0].ticker : ''));
        if (stock) stockSel.value = stock;
        const used = {};
        for (const b of ((state.overview && state.overview.bots) || [])) {
            if (b.ticker === stock) used[b.model_choice] = true;
        }
        const prevModel = modelSel.value;
        modelSel.innerHTML = '';
        const avail = MODEL_CHOICES.filter(function (o) { return !used[o.value]; });
        for (const o of avail) {
            const opt = document.createElement('option');
            opt.value = o.value;
            opt.textContent = o.label;
            modelSel.appendChild(opt);
        }
        if (avail.some(function (o) { return o.value === prevModel; })) modelSel.value = prevModel;
        else if (avail.length) modelSel.value = avail[0].value;
        const noStock = !stock;
        const allUsed = !noStock && !avail.length;
        stockSel.disabled = !!state.busy || !wl.length;
        modelSel.disabled = !!state.busy || noStock || allUsed;
        addBtn.disabled = !!state.busy || noStock || allUsed;
        addBtn.textContent = allUsed ? 'All models added' : 'Add bot';
        addBtn.title = allUsed
            ? 'This stock already has a bot for every model.'
            : 'Add another bot for this stock with a different model.';
    }

    function renderBots() {
        populateBotForm();
        const stocksBody = $('learn-stocks-body');
        if (!stocksBody) return;
        const bots = (state.overview && state.overview.bots) || [];
        const counts = {};
        for (const b of bots) counts[b.ticker] = (counts[b.ticker] || 0) + 1;
        stocksBody.innerHTML = '';
        for (const bot of bots) {
            const bm = bot.metrics || {};
            const selected = bot.id === state.selectedBotId && bot.ticker === state.selected;
            const cal = bot.calibration || {};
            const resolvedN = bot.resolved_count != null ? bot.resolved_count : 0;
            let calHtml;
            if (!cal || cal.directional_n == null) {
                calHtml = '<span class="muted">Not trained</span>';
            } else {
                const calN = Number(cal.directional_n || 0);
                const need = Number(cal.min_samples || 30);
                if (cal.applied) {
                    calHtml = '<span class="up">Active</span> <span class="muted">· ' + esc(String(calN)) + ' directional</span>';
                } else if (calN < need) {
                    calHtml = '<span class="muted">Warm-up · ' + esc(String(calN)) + '/' + esc(String(need)) + '</span>';
                } else {
                    calHtml = '<span class="muted">Off · class mix</span>';
                }
            }
            const overwriteCell = bot.is_created
                ? '<label class="bot-overwrite-label" title="Let only this bot overwrite its own saved training data on later learning cycles."><input type="checkbox" data-overwrite-bot="' + bot.id + '"' + (bot.overwrite_training ? ' checked' : '') + (state.busy ? ' disabled' : '') + '></label>'
                : '<span class="muted" title="Only added bots can overwrite their own training data.">—</span>';
            const tr = document.createElement('tr');
            tr.className = 'clickable' + (selected ? ' selected' : '');
            tr.innerHTML = '<td><b>' + esc(bot.ticker) + '</b></td>' +
                '<td class="model-choice-cell"></td>' +
                '<td>' + esc(modelShort(bot.model_name)) + '</td>' +
                '<td class="num">' + (bot.rows != null ? esc(String(bot.rows)) : '—') + '</td>' +
                '<td>' + esc(bot.history_start || '—') + '</td>' +
                '<td class="num">' + fmtPct(bm.accuracy) + '</td>' +
                '<td class="num">' + fmtPct(bm.baseline_accuracy) + '</td>' +
                '<td class="num">' + fmtNum(bm.auc, 3) + '</td>' +
                '<td class="num">' + esc(String(resolvedN)) + '</td>' +
                '<td>' + calHtml + '</td>' +
                '<td>' + (bot.signal ? '<span class="sig ' + signalClass(bot.signal) + '">' + signalLabel(bot.signal) + '</span>' : '<span class="muted">—</span>') + '</td>' +
                '<td class="num">' + (bot.prob_up != null ? fmtPct(bot.prob_up) : '—') + '</td>' +
                '<td class="num">' + (isNum(bot.conviction) ? Math.round(bot.conviction * 100) + '%' : '—') + '</td>' +
                '<td class="num">' + esc(String(bot.trained_at || '—').slice(0, 16).replace('T', ' ')) + '</td>' +
                '<td class="overwrite-cell">' + overwriteCell + '</td>' +
                '<td>' + (counts[bot.ticker] > 1
                    ? '<button class="row-x" data-remove-bot="' + bot.id + '" title="Remove bot">×</button>'
                    : '<span class="muted">—</span>') + '</td>';
            const choiceCell = tr.querySelector('.model-choice-cell');
            if (choiceCell) choiceCell.appendChild(makeModelSelect(bot.model_choice || 'AUTO', bot.ticker, bot.id));
            tr.addEventListener('click', async function (ev) {
                if (ev.target.closest('select, option, input, label, [data-remove], [data-remove-bot], [data-overwrite-bot]')) return;
                let ok = true;
                if (bot.ticker !== state.selected || bot.id !== state.selectedBotId || !state.detail || state.detail.ticker !== bot.ticker) {
                    ok = await selectTicker(bot.ticker, false, bot.id);
                }
                if (ok) showTab('learn');
            });
            stocksBody.appendChild(tr);
        }
        stocksBody.querySelectorAll('[data-remove-bot]').forEach(function (btn) {
            btn.addEventListener('click', function (ev) {
                ev.stopPropagation();
                removeBot(Number(btn.dataset.removeBot));
            });
        });
        stocksBody.querySelectorAll('[data-overwrite-bot]').forEach(function (box) {
            box.addEventListener('click', function (ev) { ev.stopPropagation(); });
            box.addEventListener('change', function (ev) {
                ev.stopPropagation();
                changeBotOverwrite(Number(box.dataset.overwriteBot), box.checked);
            });
        });
        if (!bots.length) {
            stocksBody.innerHTML = '<tr><td colspan="16" class="muted">No bots yet. Add a stock to the watchlist first.</td></tr>';
        }
    }

    /* ---------------- chart header / rendering ---------------- */
    function chartOpts() {
        return { overlays: state.overlays, rangeBars: RANGE_BARS[state.range] };
    }

    function renderChartHeader() {
        const d = state.detail;
        const wl = (state.overview && state.overview.watchlist) || [];
        const item = wl.find(function (w) { return w.ticker === state.selected; });
        $('chart-symbol').textContent = state.selected || '—';
        const f = (d && d.fundamentals) || {};
        const nameParts = [f.name || (item && item.name) || ''];
        if (f.sector && f.sector !== '—') nameParts.push(f.sector);
        if (f.industry && f.industry !== '—') nameParts.push(f.industry);
        $('chart-name').textContent = nameParts.filter(Boolean).join(' · ');
        const price = d && isNum(d.price) ? d.price : (item ? item.price : null);
        const chg = d && isNum(d.day_change) ? d.day_change : (item ? item.day_change : null);
        $('chart-price').textContent = fmtPrice(price);
        const chgEl = $('chart-change');
        chgEl.textContent = fmtSignedPct(chg);
        chgEl.className = 'small ' + (chg > 0 ? 'up' : chg < 0 ? 'down' : 'muted');
        renderHighs();
        renderLearn();
    }

    function applyChartData() {
        if (state.chartMode !== 'daily') return;
        if (state.tab !== 'chart') return;
        const el = $('tvchart');
        if (!el || !window.ChartKit) return;
        const bars = (state.detail && state.detail.bars) || [];
        window.ChartKit.initDaily(el, bars, chartOpts());
        window.ChartKit.setPrediction(state.detail ? state.detail.prediction : null);
        if (!bars.length) {
            window.ChartKit.showMessage("No price history yet. Click 'Refresh Data' in the sidebar to watch this stock.");
        }
    }

    function renderPredictionCard() {
        const d = state.detail;
        const pred = d && d.prediction;
        const chip = $('chart-pred');
        if (!pred) {
            $('pred-signal').textContent = '—';
            $('pred-signal').className = 'big-sig neutral';
            $('pred-prob').textContent = '—';
            $('pred-asof').textContent = 'no prediction yet';
            $('pred-bar-fill').style.width = '0%';
            $('pred-conv').textContent = 'Conviction —';
            $('pred-detail').textContent = 'No prediction yet. Click Refresh Data to watch, record, learn and predict.';
            $('pred-note').textContent = '';
            chip.classList.add('hidden');
            return;
        }
        const sig = pred.signal || 'NEUTRAL';
        const cls = signalClass(sig);
        $('pred-signal').textContent = signalLabel(sig);
        $('pred-signal').className = 'big-sig ' + cls;
        $('pred-prob').textContent = fmtPct(pred.prob_up);
        $('pred-asof').textContent = 'as of ' + (pred.as_of_date || '—') + ' close · next session';
        const conv = isNum(pred.conviction) ? pred.conviction : 0;
        const color = sig === 'UP' ? '#34d399' : sig === 'DOWN' ? '#f87171' : '#8fa3bf';
        $('pred-bar-fill').style.width = Math.max(0, Math.min(100, conv * 100)) + '%';
        $('pred-bar-fill').style.background = color;
        $('pred-conv').textContent = 'Conviction ' + Math.round(conv * 100) + '% · neutral when P(up) is ' + NEUTRAL_BAND_TEXT;
        const m = pred.metrics || {};
        const stats = (d.stats) || {};
        const lines = [];
        if (isNum(m.accuracy)) {
            const change = isNum(m.accuracy_change)
                ? ' (' + (m.accuracy_change >= 0 ? '+' : '') + (m.accuracy_change * 100).toFixed(1) + ' pts vs baseline)'
                : '';
            lines.push('Model: ' + (pred.model_name || '—') + ' · Validation accuracy ' +
                (m.accuracy * 100).toFixed(1) + '% vs baseline ' + fmtPct(m.baseline_accuracy) + change);
            lines.push('AUC ' + fmtNum(m.auc, 3) + ' · learned from ' + (stats.rows != null ? stats.rows : '—') +
                ' days of history' + (stats.history_start ? ' (' + stats.history_start + ' onward)' : ''));
            lines.push('Signal: ' + signalLabel(sig) + ' for the next session (next close vs latest close)');
        } else {
            lines.push('Model metrics unavailable for this prediction.');
        }
        $('pred-detail').innerHTML = lines.map(esc).join('<br>');
        $('pred-note').textContent = 'Latest close ' + fmtPrice(pred.price) + '. A statistical estimate, not advice.';
        chip.classList.remove('hidden');
        chip.className = 'pred-chip ' + cls;
        chip.textContent = 'Next session: ' + signalLabel(sig) + ' · P(up) ' + fmtPct(pred.prob_up);
    }

    function renderContext() {
        const f = (state.detail && state.detail.fundamentals) || {};
        const rows = [
            ['Sector', f.sector || '—'],
            ['Industry', f.industry || '—'],
            ['Market cap', fmtMcap(f.marketCap)],
            ['P/E trailing', fmtNum(f.trailingPE)],
            ['P/E forward', fmtNum(f.forwardPE)],
            ['EPS (TTM)', fmtNum(f.trailingEps)],
            ['Dividend yield', fmtNumPct(f.dividendYield)],
            ['Beta', fmtNum(f.beta)],
            ['Profit margin', fmtPct(f.profitMargins)],
            ['Return on equity', fmtPct(f.returnOnEquity)],
            ['52-week range', (isNum(f.fiftyTwoWeekLow) && isNum(f.fiftyTwoWeekHigh))
                ? fmtPrice(f.fiftyTwoWeekLow) + ' – ' + fmtPrice(f.fiftyTwoWeekHigh) : '—']
        ];
        $('context-grid').innerHTML = rows.map(function (r) {
            return '<div class="ctx-key">' + esc(r[0]) + '</div><div class="ctx-val" title="' + esc(r[1]) + '">' + esc(r[1]) + '</div>';
        }).join('');
    }

    function renderRecent() {
        const rows = (state.detail && state.detail.recent) || [];
        const body = $('recent-body');
        body.innerHTML = '';
        if (!rows.length) {
            body.innerHTML = '<tr><td colspan="5" class="muted">No predictions recorded yet.</td></tr>';
            return;
        }
        for (const p of rows) {
            let outcome = 'pending (next session)';
            let cls = 'muted';
            if (p.actual_direction) {
                const ret = isNum(p.actual_return) ? (p.actual_return >= 0 ? '+' : '') + (p.actual_return * 100).toFixed(2) + '%' : '';
                if (p.correct === null || p.correct === undefined) {
                    outcome = 'neutral · ' + p.actual_direction + ' ' + ret;
                    cls = 'muted';
                } else if (p.correct === 1) {
                    outcome = 'right · ' + p.actual_direction + ' ' + ret;
                    cls = 'up';
                } else {
                    outcome = 'wrong · ' + p.actual_direction + ' ' + ret;
                    cls = 'down';
                }
            }
            const tr = document.createElement('tr');
            tr.innerHTML = '<td>' + esc(p.as_of_date || '—') + '</td>' +
                '<td><span class="sig ' + signalClass(p.signal) + '">' + signalLabel(p.signal) + '</span></td>' +
                '<td class="num">' + fmtPct(p.prob_up) + '</td>' +
                '<td class="num">' + fmtPrice(p.price) + '</td>' +
                '<td class="' + cls + '">' + esc(outcome) + '</td>';
            body.appendChild(tr);
        }
    }

    /* ---------------- sidebar / dashboard ---------------- */
    function renderSidebar() {
        const ov = state.overview;
        if (!ov) return;
        const wl = ov.watchlist || [];
        $('wl-count').textContent = String(wl.length);
        const list = $('watch-list');
        list.innerHTML = '';
        for (const item of wl) {
            const btn = document.createElement('button');
            btn.className = 'wl-item' + (item.ticker === state.selected ? ' active' : '');
            btn.dataset.ticker = item.ticker;
            const sigCls = signalClass(item.signal);
            const sigTxt = item.signal === 'UP' ? '▲' : item.signal === 'DOWN' ? '▼' : item.signal === 'NEUTRAL' ? '●' : '·';
            const chgCls = item.day_change > 0 ? 'up' : item.day_change < 0 ? 'down' : 'muted';
            btn.innerHTML = '<span class="wl-sym">' + esc(item.ticker) + '</span>' +
                '<span class="wl-price">' + fmtPrice(item.price) +
                ' <span class="' + chgCls + '">' + fmtSignedPct(item.day_change) + '</span></span>' +
                '<span class="wl-sig ' + sigCls + '">' + sigTxt + '</span>';
            btn.addEventListener('click', function () { selectTicker(item.ticker, true); });
            list.appendChild(btn);
        }
        if (!wl.length) {
            list.innerHTML = '<div class="muted small" style="padding:8px">No stocks yet. Add one above.</div>';
        }
    }

    function renderDashboard() {
        const ov = state.overview;
        if (!ov) return;
        const wl = ov.watchlist || [];
        let up = 0, down = 0, neutral = 0, accSum = 0, baseSum = 0, accN = 0;
        const body = $('dash-body');
        body.innerHTML = '';
        for (const item of wl) {
            if (item.signal === 'UP') up++;
            else if (item.signal === 'DOWN') down++;
            else if (item.signal === 'NEUTRAL') neutral++;
            const m = item.metrics || {};
            const acc = m.accuracy, base = m.baseline_accuracy;
            if (isNum(acc)) {
                accSum += acc;
                if (isNum(base)) baseSum += base;
                accN++;
            }
            const tr = document.createElement('tr');
            tr.className = 'clickable';
            const dayCls = item.day_change > 0 ? 'up' : item.day_change < 0 ? 'down' : 'muted';
            const vsBase = isNum(acc) && isNum(base)
                ? ((acc - base) >= 0 ? '+' : '') + ((acc - base) * 100).toFixed(1) + ' pts'
                : '—';
            tr.innerHTML = '<td><b>' + esc(item.ticker) + '</b></td>' +
                '<td class="muted">' + esc(item.name || '') + '</td>' +
                '<td class="num">' + fmtPrice(item.price) + '</td>' +
                '<td class="num ' + dayCls + '">' + fmtSignedPct(item.day_change) + '</td>' +
                '<td><span class="sig ' + signalClass(item.signal) + '">' + signalLabel(item.signal) + '</span></td>' +
                '<td class="num">' + fmtPct(item.prob_up) + '</td>' +
                '<td class="num">' + (isNum(item.conviction) ? Math.round(item.conviction * 100) + '%' : '—') + '</td>' +
                '<td class="num">' + fmtPct(acc) + '</td>' +
                '<td class="num">' + vsBase + '</td>' +
                '<td>' + esc(modelShort(item.model_name)) + '</td>' +
                '<td class="num">' + esc(item.pred_as_of || '—') + '</td>' +
                '<td><button class="row-x" data-remove="' + esc(item.ticker) + '" title="Remove from watchlist">×</button></td>';
            tr.addEventListener('click', function (ev) {
                if (ev.target.closest('[data-remove]')) return;
                selectTicker(item.ticker, true);
            });
            body.appendChild(tr);
        }
        body.querySelectorAll('[data-remove]').forEach(function (btn) {
            btn.addEventListener('click', function (ev) {
                ev.stopPropagation();
                removeTicker(btn.dataset.remove);
            });
        });

        $('card-watch').textContent = String(wl.length);
        $('card-signals').textContent = (up + down + neutral) ? (up + ' UP · ' + down + ' DOWN') : '—';
        $('card-signals-sub').textContent = neutral + ' neutral (probability ' + NEUTRAL_BAND_TEXT + ')';
        if (accN) {
            const ma = accSum / accN;
            const mb = accN ? baseSum / accN : 0;
            $('card-acc').textContent = (ma * 100).toFixed(1) + '%';
            $('card-acc-sub').textContent = 'avg walk-forward accuracy · baseline ' + (mb * 100).toFixed(1) + '% · ' + accN + ' stock(s)';
        } else {
            $('card-acc').textContent = '—';
            $('card-acc-sub').textContent = 'No learned models yet';
        }
        const st = ov.stats || {};
        if (st.calls > 0) {
            $('card-hits').textContent = st.hits + '/' + st.calls + ' (' + Math.round(st.hits / st.calls * 100) + '%)';
            $('card-hits-sub').textContent = 'directional calls right · ' + st.resolved + ' predictions resolved so far';
        } else {
            $('card-hits').textContent = '—';
            $('card-hits-sub').textContent = 'No directional calls resolved yet. Calls resolve after the next session closes.';
        }
    }

    /* ---------------- stock selection ---------------- */
    async function selectTicker(ticker, openChart, botId) {
        if (!ticker) return false;
        const seq = ++selectionSeq;
        const requestedBotId = botId != null ? Number(botId) : null;
        const changingSymbol = ticker !== state.selected;
        if (changingSymbol) stopLiveStreams();
        state.selected = ticker;
        state.selectedBotId = requestedBotId;
        state.modelFocus = ticker;
        renderSidebar();
        let loaded = false;
        try {
            const url = '/api/stock/' + encodeURIComponent(ticker) + (requestedBotId != null ? '?bot_id=' + encodeURIComponent(requestedBotId) : '');
            const detail = await api(url);
            if (seq !== selectionSeq || state.selected !== ticker) return false;
            state.detail = detail;
            state.selectedBotId = detail.bot_id != null ? detail.bot_id : requestedBotId;
            loaded = true;
        } catch (err) {
            if (seq !== selectionSeq || state.selected !== ticker) return false;
            state.detail = null;
            toast(err.message, 'error');
        }
        renderChartHeader();
        renderBots();
        renderPredictionCard();
        renderContext();
        renderRecent();
        renderDrivers();
        renderModelTab();
        if (openChart) showTab('chart');
        if (state.tab === 'chart') {
            if (state.chartMode === 'daily') applyChartData();
            else if (changingSymbol || !state.live.loaded) startLiveLoad();
        }
        return loaded;
    }

    async function refreshAllCore() {
        const ov = await api('/api/overview');
        state.overview = ov;
        applyStatusBits(ov.settings, true);
        const wl = ov.watchlist || [];
        if (!state.selected || !wl.some(function (w) { return w.ticker === state.selected; })) {
            state.selected = wl.length ? wl[0].ticker : null;
        }
        if (!state.modelFocus || !wl.some(function (w) { return w.ticker === state.modelFocus; })) {
            state.modelFocus = state.selected;
        }
        renderSidebar();
        renderDashboard();
        populatePatternsSelect();
        if (state.selected) {
            const detailTicker = state.selected;
            const seqAtFetch = selectionSeq;
            const botsForTicker = (ov.bots || []).filter(function (b) { return b.ticker === detailTicker; });
            let wantBotId = state.selectedBotId;
            if (wantBotId == null || !botsForTicker.some(function (b) { return b.id === wantBotId; })) {
                wantBotId = botsForTicker.length ? botsForTicker[0].id : null;
                state.selectedBotId = wantBotId;
            }
            try {
                const url = '/api/stock/' + encodeURIComponent(detailTicker) + (wantBotId != null ? '?bot_id=' + encodeURIComponent(wantBotId) : '');
                const detail = await api(url);
                if (state.selected === detailTicker && selectionSeq === seqAtFetch && state.selectedBotId === wantBotId) {
                    state.detail = detail;
                    if (detail.bot_id != null && wantBotId == null) state.selectedBotId = detail.bot_id;
                }
            } catch (err) {
                if (state.selected === detailTicker && selectionSeq === seqAtFetch && state.selectedBotId === wantBotId) {
                    state.detail = null;
                }
            }
        } else {
            state.detail = null;
            state.selectedBotId = null;
        }
        renderChartHeader();
        renderBots();
        renderPredictionCard();
        renderContext();
        renderRecent();
        renderDrivers();
        renderModelTab();
        if (state.tab === 'chart' && state.chartMode === 'daily') applyChartData();
        await loadPatterns();
    }

    async function refreshAll() {
        if (refreshInFlight) {
            refreshQueued = true;
            return;
        }
        refreshInFlight = true;
        try {
            await refreshAllCore();
        } catch (err) {
            handleError(err);
        } finally {
            refreshInFlight = false;
            if (refreshQueued) {
                refreshQueued = false;
                refreshAll();
            }
        }
    }

    /* ---------------- tabs ---------------- */
    function showTab(name) {
        state.tab = name;
        document.querySelectorAll('.nav-btn').forEach(function (b) {
            b.classList.toggle('active', b.dataset.tab === name);
        });
        document.querySelectorAll('.tab').forEach(function (p) {
            p.classList.toggle('active', p.id === 'tab-' + name);
        });
        $('page-title').textContent = TAB_INFO[name][0];
        $('page-sub').textContent = TAB_INFO[name][1];
        if (name === 'chart') {
            if (state.chartMode === 'daily') applyChartData();
            else if (window.ChartKit && window.ChartKit.getMode() !== 'live') startLiveLoad();
        } else if (name === 'dashboard') {
            renderDashboard();
        } else if (name === 'patterns') {
            loadPatterns();
        } else if (name === 'learn') {
            renderLearn();
        } else if (name === 'bots') {
            renderBots();
        } else if (name === 'model') {
            renderModelTab();
        } else if (name === 'log') {
            const box = $('log-box');
            if (box) box.scrollTop = box.scrollHeight;
        }
    }

    /* ---------------- patterns ---------------- */
    function populatePatternsSelect() {
        const sel = $('patterns-select');
        const wl = (state.overview && state.overview.watchlist) || [];
        const values = [POOLED].concat(wl.map(function (w) { return w.ticker; }));
        if (values.indexOf(state.patternsTicker) === -1) state.patternsTicker = POOLED;
        sel.innerHTML = '';
        const pooled = document.createElement('option');
        pooled.value = POOLED;
        pooled.textContent = 'All watched (pooled)';
        sel.appendChild(pooled);
        for (const w of wl) {
            const o = document.createElement('option');
            o.value = w.ticker;
            o.textContent = w.ticker;
            sel.appendChild(o);
        }
        sel.value = state.patternsTicker;
    }

    async function loadPatterns() {
        if (!state.overview) return;
        try {
            state.patterns = await api('/api/patterns?ticker=' + encodeURIComponent(state.patternsTicker));
        } catch (err) {
            state.patterns = null;
        }
        renderPatterns();
    }

    function renderPatterns() {
        const d = state.patterns;
        const body = $('patterns-body');
        body.innerHTML = '';
        if (!d) {
            $('patterns-note').textContent = '';
            return;
        }
        $('patterns-note').textContent = d.note || '';
        const recs = d.patterns || [];
        if (!recs.length) {
            body.innerHTML = '<tr><td colspan="8" class="muted">No patterns yet.</td></tr>';
            return;
        }
        for (const r of recs.slice(0, 28)) {
            const edgeCls = r.edge > 0 ? 'up' : 'down';
            const tr = document.createElement('tr');
            tr.innerHTML = '<td class="pattern-name">' + esc(r.name) + '</td>' +
                '<td class="num">' + esc(r.n) + (r.n < 30 ? '*' : '') + '</td>' +
                '<td class="num">' + fmtPct(r.up_rate) + '</td>' +
                '<td class="num">' + fmtPct(r.baseline) + '</td>' +
                '<td class="num ' + edgeCls + '"><b>' + (isNum(r.edge) ? (r.edge >= 0 ? '+' : '') + (r.edge * 100).toFixed(1) + ' pts' : '—') + '</b></td>' +
                '<td class="num ' + (r.avg_next_ret > 0 ? 'up' : r.avg_next_ret < 0 ? 'down' : '') + '">' +
                (isNum(r.avg_next_ret) ? (r.avg_next_ret >= 0 ? '+' : '') + (r.avg_next_ret * 100).toFixed(2) + '%' : '—') + '</td>' +
                '<td class="num">' + esc(r.last_seen || '—') + '</td>' +
                '<td>' + (r.active ? '<span class="sig up">● NOW</span>' : '<span class="muted">—</span>') + '</td>';
            body.appendChild(tr);
        }
    }

    function renderDrivers() {
        const body = $('drivers-body');
        if (!body) return;
        body.innerHTML = '';
        const stats = state.detail && state.detail.stats;
        const t = state.selected;
        if (!stats) {
            $('drivers-title').textContent = 'WHAT THE MODEL WATCHES';
            $('drivers-note').textContent = 'No learned model for the selected stock yet. Drivers appear after learning.';
            return;
        }
        const pretty = stats.model_name === 'Logistic Regression' ? 'Logistic Regression'
            : stats.model_name === 'Gradient Boosting' ? 'Gradient Boosting' : (stats.model_name || '');
        $('drivers-title').textContent = 'WHAT THE MODEL WATCHES — ' + t + ' (' + pretty + ')';
        $('drivers-note').textContent = 'Features with the most influence on the prediction. Weight is the relative share of influence.';
        for (const dr of (stats.drivers || [])) {
            const tr = document.createElement('tr');
            const dirCls = /up/i.test(dr.direction || '') ? 'up' : 'down';
            tr.innerHTML = '<td>' + esc(dr.label || dr.feature || '') + '</td>' +
                '<td class="' + dirCls + '">' + esc(dr.direction || '—') + '</td>' +
                '<td class="num">' + (isNum(dr.importance) ? dr.importance.toFixed(1) + '%' : '—') + '</td>';
            body.appendChild(tr);
        }
    }

    async function rescanPatterns() {
        if (state.busy) { toast('Busy - wait for the current job to finish.', 'error'); return; }
        if (!state.hasData) { toast('No data yet. Click Refresh Data first.', 'error'); return; }
        try {
            await post('/api/rescan', { ticker: state.patternsTicker });
            await loadPatterns();
            toast('Patterns rescanned', 'ok');
        } catch (err) {
            handleError(err);
        }
    }

    /* ---------------- model tab ---------------- */
    function renderModelTab() {
        const body = $('model-body');
        if (!body) return;
        body.innerHTML = '';
        const wl = (state.overview && state.overview.watchlist) || [];
        for (const item of wl) {
            const m = item.metrics || {};
            const tr = document.createElement('tr');
            tr.className = 'clickable' + (item.ticker === state.modelFocus ? ' selected' : '');
            tr.innerHTML = '<td><b>' + esc(item.ticker) + '</b></td>' +
                '<td>' + esc(modelShort(item.model_name)) + '</td>' +
                '<td class="num">' + (item.rows != null ? esc(item.rows) : '—') + '</td>' +
                '<td class="num">' + fmtPct(m.accuracy) + '</td>' +
                '<td class="num">' + fmtPct(m.baseline_accuracy) + '</td>' +
                '<td class="num">' + (isNum(m.accuracy_change) ? (m.accuracy_change >= 0 ? '+' : '') + (m.accuracy_change * 100).toFixed(1) + ' pts' : '—') + '</td>' +
                '<td class="num">' + fmtNum(m.auc, 3) + '</td>' +
                '<td class="num">' + fmtPct(m.precision) + '</td>' +
                '<td class="num">' + fmtPct(m.recall) + '</td>' +
                '<td class="num">' + fmtNum(m.f1, 2) + '</td>' +
                '<td class="num">' + fmtNum(m.log_loss, 3) + '</td>' +
                '<td class="num">' + esc(String(item.trained_at || '—').slice(0, 16).replace('T', ' ')) + '</td>';
            tr.addEventListener('click', function () {
                state.modelFocus = item.ticker;
                renderModelTab();
            });
            body.appendChild(tr);
        }
        renderModelDetail();
    }

    function renderModelDetail() {
        const wl = (state.overview && state.overview.watchlist) || [];
        const item = wl.find(function (w) { return w.ticker === state.modelFocus; }) || wl[0];
        const body = $('folds-body');
        if (!body) return;
        body.innerHTML = '';
        if (!item || !(item.folds || []).length) {
            $('folds-title').textContent = 'WALK-FORWARD BLOCKS';
            body.innerHTML = '<tr><td colspan="7" class="muted">No learned models yet.</td></tr>';
            return;
        }
        const pretty = item.model_name === 'Logistic Regression' ? 'Logistic Regression'
            : item.model_name === 'Gradient Boosting' ? 'Gradient Boosting' : (item.model_name || '');
        $('folds-title').textContent = 'WALK-FORWARD BLOCKS — ' + item.ticker + ' (' + pretty + ')';
        for (const f of item.folds) {
            const tr = document.createElement('tr');
            tr.innerHTML = '<td>' + esc(f.fold) + '</td>' +
                '<td class="num">' + esc(f.train_days) + '</td>' +
                '<td class="num">' + esc(f.test_days) + '</td>' +
                '<td>' + esc(f.test_start) + ' → ' + esc(f.test_end) + '</td>' +
                '<td class="num">' + fmtPct(f.accuracy) + '</td>' +
                '<td class="num">' + fmtPct(f.baseline_accuracy) + '</td>' +
                '<td class="num">' + fmtNum(f.auc, 3) + '</td>';
            body.appendChild(tr);
        }
    }

    /* ---------------- actions ---------------- */
    async function startTask(kind) {
        if (state.busy) {
            setStatus('Busy - wait for the current job to finish.');
            return;
        }
        try {
            const res = await post(kind === 'refresh' ? '/api/refresh' : '/api/learn', {});
            if (res && res.started) {
                state.busy = true;
                state.booted = true;
                updateBusyUi();
                setStatus((kind === 'refresh' ? 'Refresh data & learn' : 'Learn & predict') + '...');
                setTimeout(pollStatus, 200);
            }
        } catch (err) {
            handleError(err);
        }
    }

    async function addTicker(ticker) {
        const sym = String(ticker || '').trim().toUpperCase();
        if (!TICKER_RE.test(sym)) {
            toast('Invalid ticker. Use letters, numbers or . - ^ only.', 'error');
            return;
        }
        if (state.busy) {
            toast('A job is running. Wait for it to finish, then add the stock.', 'error');
            return;
        }
        try {
            const res = await post('/api/watchlist', { action: 'add', ticker: sym });
            state.selected = sym;
            state.modelFocus = sym;
            if (res && res.started) {
                state.busy = true;
                state.booted = true;
                updateBusyUi();
                setStatus('Fetching ' + sym + ' and learning...');
                setTimeout(pollStatus, 200);
            }
            await refreshAll();
            showTab('chart');
        } catch (err) {
            handleError(err);
        }
    }

    async function removeTicker(ticker) {
        if (state.busy) {
            toast('A job is running. Wait for it to finish, then remove the stock.', 'error');
            return;
        }
        if (!window.confirm('Remove ' + ticker + ' from the watchlist?\n\nRecorded data for ' + ticker + ' stays in the local database.')) {
            return;
        }
        try {
            await post('/api/watchlist', { action: 'remove', ticker: ticker });
            if (state.selected === ticker) {
                const wl = (state.overview && state.overview.watchlist) || [];
                const next = wl.find(function (w) { return w.ticker !== ticker; });
                state.selected = next ? next.ticker : null;
                state.modelFocus = state.selected;
            }
            await refreshAll();
        } catch (err) {
            handleError(err);
        }
    }

    function hideSearch() {
        const box = $('search-results');
        if (box) {
            box.classList.add('hidden');
            box.innerHTML = '';
        }
    }

    function renderSearchResults(results, q) {
        const box = $('search-results');
        const items = results || [];
        const sym = q.trim().toUpperCase();
        const canDirect = TICKER_RE.test(sym);
        if (!items.length && !canDirect) {
            hideSearch();
            return;
        }
        box.innerHTML = '';
        if (canDirect) {
            const btn = document.createElement('button');
            btn.className = 'search-item';
            btn.innerHTML = '<b>' + esc(sym) + '</b><span class="muted">Add ticker directly</span>';
            btn.addEventListener('click', function () { hideSearch(); addTicker(sym); });
            box.appendChild(btn);
        }
        for (const it of items) {
            if (canDirect && it.ticker === sym) continue;
            const btn = document.createElement('button');
            btn.className = 'search-item';
            btn.innerHTML = '<b>' + esc(it.ticker) + '</b><span class="muted">' + esc(it.name || '') + '</span>';
            btn.addEventListener('click', function () { hideSearch(); addTicker(it.ticker); });
            box.appendChild(btn);
        }
        box.classList.remove('hidden');
    }

    function onAddInput() {
        clearTimeout(searchTimer);
        const q = $('add-input').value.trim();
        if (!q) {
            hideSearch();
            return;
        }
        searchTimer = setTimeout(async function () {
            let results = [];
            try {
                const r = await api('/api/search?q=' + encodeURIComponent(q));
                results = r.results || [];
            } catch (_) { /* offline search error ignored */ }
            if ($('add-input').value.trim() === q) renderSearchResults(results, q);
        }, 280);
    }

    function onAddButton() {
        const raw = $('add-input').value.trim();
        if (!raw) return;
        const upper = raw.toUpperCase();
        if (TICKER_RE.test(upper)) {
            hideSearch();
            $('add-input').value = '';
            addTicker(upper);
        } else {
            toast('Type a ticker symbol (for example AAPL), or pick a search result.', 'error');
        }
    }

    /* ---------------- settings ---------------- */
    async function onAutoToggle(e) {
        const on = !!e.target.checked;
        try {
            await post('/api/settings', { always_learn: on });
            state.alwaysLearn = on;
            updateAutoBadge();
            toast(on ? 'Always learning ON - cycles run while the app stays open' : 'Always learning OFF', 'ok');
            pollStatus();
        } catch (err) {
            e.target.checked = !on;
            handleError(err);
        }
    }
    async function onIntervalChange(e) {
        try {
            await post('/api/settings', { interval_min: Number(e.target.value) });
            toast('Learning interval set to ' + e.target.value + ' min', 'ok');
            pollStatus();
        } catch (err) { handleError(err); }
    }

    async function clearLog() {
        try {
            await post('/api/log/clear', {});
            $('log-box').innerHTML = '';
        } catch (err) { handleError(err); }
    }

    /* ---------------- live Alpaca chart ---------------- */
    function postBridge(msg) {
        try {
            if (window.chrome && window.chrome.webview) window.chrome.webview.postMessage(msg);
        } catch (_) { /* ignore */ }
    }

    function updateLiveStatus(msg) {
        const el = $('live-status');
        if (el) el.textContent = msg || '';
    }
    function updateLivePrice(price, label) {
        if (!isNum(price)) return;
        $('chart-price').textContent = fmtPrice(price);
        const chgEl = $('chart-change');
        chgEl.textContent = label || 'live 1-min';
        chgEl.className = 'small muted';
    }

    function updateLiveCard(source) {
        const isAlpaca = source !== 'yahoo';
        if ($('live-card-title')) $('live-card-title').textContent = isAlpaca ? 'LIVE 1-MIN CHART (ALPACA)' : 'LIVE 1-MIN CHART (YAHOO)';
        if ($('live-alpaca-fields')) $('live-alpaca-fields').hidden = !isAlpaca;
        if ($('live-yahoo-fields')) $('live-yahoo-fields').hidden = isAlpaca;
        if ($('btn-live-stop')) $('btn-live-stop').textContent = isAlpaca ? 'Stop stream' : 'Stop polling';
    }

    function stopLiveStreams() {
        if (state.live.timer) {
            clearInterval(state.live.timer);
            state.live.timer = null;
        }
        state.live.fetching = false;
        state.live.loaded = false;
        state.live.symbol = null;
        postBridge({ type: 'alpaca-stop' });
    }

    async function fetchYahooLive(initial) {
        if (state.live.fetching) return;
        const symbol = state.live.symbol;
        if (!symbol || state.live.source !== 'yahoo') return;
        state.live.fetching = true;
        const ext = !!($('live-ext') && $('live-ext').checked);
        try {
            const res = await api('/api/live/yahoo?ticker=' + encodeURIComponent(symbol) + (ext ? '&ext=1' : ''));
            if (state.live.source !== 'yahoo' || state.live.symbol !== symbol || state.chartMode !== 'live') return;
            const bars = (res && res.bars) || [];
            if (!bars.length) {
                if (initial) window.ChartKit.showMessage('No 1-minute bars returned for ' + symbol + ' from Yahoo.');
                updateLiveStatus('No 1-minute bars returned for ' + symbol + ' from Yahoo.');
                return;
            }
            const payload = { symbol: res.symbol || symbol, feed: 'YAHOO', bars: bars };
            if (initial) window.ChartKit.setLiveHistory(payload);
            else window.ChartKit.liveUpdateHistory(payload);
            state.live.loaded = true;
            updateLivePrice(Number(bars[bars.length - 1].close), 'live 1-min · Yahoo');
            updateLiveStatus('Yahoo 1-min data: ' + bars.length + ' bars' + (ext ? ' (with pre-market and after-hours)' : '') + '. Checked at ' + new Date().toLocaleTimeString() + '. Next check in 15 seconds.');
        } catch (err) {
            if (state.live.source === 'yahoo' && state.live.symbol === symbol) {
                const msg = err && err.message ? err.message : String(err);
                updateLiveStatus('Yahoo error: ' + msg);
                if (initial) {
                    window.ChartKit.showMessage('Could not load Yahoo 1-minute bars: ' + msg);
                    toast(msg, 'error');
                }
            }
        } finally {
            state.live.fetching = false;
        }
    }

    function startLiveLoad() {
        const symbol = state.selected;
        if (!symbol) {
            toast('Select a stock first', 'error');
            return;
        }
        stopLiveStreams();
        const source = state.liveSource === 'yahoo' ? 'yahoo' : 'alpaca';
        state.live.source = source;
        state.live.symbol = symbol;
        updateLiveCard(source);

        if (source === 'yahoo') {
            state.live.feed = 'yahoo';
            window.ChartKit.liveLoading(symbol, 'YAHOO');
            updateLiveStatus('Loading ' + symbol + ' 1-minute bars from Yahoo...');
            fetchYahooLive(true);
            state.live.timer = setInterval(function () { fetchYahooLive(false); }, 15000);
            return;
        }

        if (!state.hasBridge) {
            window.ChartKit.showMessage('The live Alpaca chart works inside the Stock Lens desktop app.');
            updateLiveStatus('Open the Stock Lens desktop app to use the live Alpaca chart.');
            return;
        }
        const feed = $('live-sip').checked ? 'sip' : 'iex';
        const apiKey = $('live-key').value.trim();
        const apiSecret = $('live-secret').value.trim();
        state.live.feed = feed;
        window.ChartKit.liveLoading(symbol, feed.toUpperCase());
        updateLiveStatus('Loading ' + symbol + ' 1-minute history (' + feed.toUpperCase() + ')...');
        postBridge({ type: 'alpaca-load', symbol: symbol, feed: feed, apiKey: apiKey, apiSecret: apiSecret });
    }

    function stopLive() {
        stopLiveStreams();
        updateLiveStatus('Live stream stopped.');
        window.ChartKit.showMessage('Live stream stopped. Click "Load live chart" to start again.');
    }

    function setChartMode(mode, force) {
        if (state.chartMode === mode && !force) return;
        state.chartMode = mode;
        document.querySelectorAll('#mode-switch .seg-btn').forEach(function (b) {
            b.classList.toggle('active', b.dataset.mode === mode);
        });
        if ($('live-source')) $('live-source').classList.toggle('active', mode === 'live');
        $('daily-toolbar').style.display = mode === 'daily' ? '' : 'none';
        $('live-card').hidden = mode !== 'live';
        $('context-card').hidden = mode !== 'daily';
        $('recent-card').hidden = mode !== 'daily';
        if (mode === 'live') {
            updateLiveCard(state.liveSource);
            postBridge({ type: 'alpaca-has-creds' });
            startLiveLoad();
        } else {
            stopLiveStreams();
            window.ChartKit.showMessage('');
            renderChartHeader();
            applyChartData();
        }
    }

    function initBridge() {
        if (!(window.chrome && window.chrome.webview)) {
            state.hasBridge = false;
            return;
        }
        state.hasBridge = true;
        postBridge({ type: 'alpaca-has-creds' });
    }

    /* Callbacks called from the C# shell through ExecuteScriptAsync */
    window.app = {
        onAlpacaHasCreds: function (has) {
            state.live.hasCreds = !!has;
            const hint = $('live-creds-hint');
            if (hint) {
                hint.textContent = has
                    ? 'Saved Alpaca keys found. Leave the fields blank to use them.'
                    : 'No saved keys yet. Enter your Alpaca API key and secret; they are saved safely in Windows Credential Manager after a successful load.';
            }
        },
        onLiveStatus: function (msg) {
            if (state.live.source !== 'alpaca') return;
            updateLiveStatus(msg);
        },
        onLiveError: function (msg) {
            if (state.live.source !== 'alpaca') return;
            updateLiveStatus(msg);
            toast(String(msg || 'Live chart error'), 'error');
            if (state.chartMode === 'live') {
                window.ChartKit.showMessage(String(msg || 'Live chart error'));
            }
        },
        onLiveHistory: function (payload) {
            if (state.live.source !== 'alpaca') return;
            if (state.chartMode !== 'live') return;
            if (!payload) return;
            state.live.loaded = true;
            state.live.symbol = payload.symbol || state.live.symbol;
            state.live.feed = (payload.feed || 'IEX').toLowerCase();
            window.ChartKit.setLiveHistory(payload);
            const bars = Array.isArray(payload.bars) ? payload.bars : [];
            if (bars.length) updateLivePrice(Number(bars[bars.length - 1].close), 'live 1-min · Alpaca');
            updateLiveStatus('Loaded ' + bars.length + ' bars (' + (payload.feed || 'IEX') + '). Connecting to live stream...');
        },
        onLiveBar: function (bar) {
            if (state.live.source !== 'alpaca' || state.chartMode !== 'live' || !state.live.loaded) return;
            window.ChartKit.liveApplyBar(bar);
            if (bar) updateLivePrice(Number(bar.close), 'live 1-min · Alpaca');
        },
        onLiveTrade: function (trade) {
            if (state.live.source !== 'alpaca' || state.chartMode !== 'live' || !state.live.loaded) return;
            window.ChartKit.liveTrade(trade);
            if (trade) updateLivePrice(Number(trade.price), 'live 1-min · Alpaca');
        }
    };

    /* ---------------- events ---------------- */
    function bindEvents() {
        document.querySelectorAll('.nav-btn').forEach(function (b) {
            b.addEventListener('click', function () { showTab(b.dataset.tab); });
        });
        document.querySelectorAll('#mode-switch .seg-btn').forEach(function (b) {
            b.addEventListener('click', function () { setChartMode(b.dataset.mode); });
        });
        $('live-source').addEventListener('change', function (e) {
            state.liveSource = e.target.value === 'yahoo' ? 'yahoo' : 'alpaca';
            try { localStorage.setItem('stocklens.liveSource', state.liveSource); } catch (_) { /* ignore */ }
            updateLiveCard(state.liveSource);
            setChartMode('live', true);
        });
        document.querySelectorAll('#hl-period .seg-btn').forEach(function (b) {
            b.addEventListener('click', function () {
                state.hlPeriod = b.dataset.period;
                renderHighs();
            });
        });
        if ($('live-ext')) {
            $('live-ext').addEventListener('change', function () {
                if (state.chartMode === 'live' && state.liveSource === 'yahoo' && state.tab === 'chart') startLiveLoad();
            });
        }
        if ($('learn-select')) {
            $('learn-select').addEventListener('change', function (e) {
                if (e.target.value && e.target.value !== state.selected) selectTicker(e.target.value, false);
            });
        }
        if ($('model-select')) {
            populateModelSelect($('model-select'));
            $('model-select').addEventListener('change', function (e) {
                if (state.selected) changeModelChoice(state.selected, e.target.value, state.selectedBotId);
            });
        }
        if ($('btn-add-bot')) $('btn-add-bot').addEventListener('click', addBot);
        if ($('bot-stock-select')) {
            $('bot-stock-select').addEventListener('change', populateBotForm);
        }
        if ($('btn-learn-tab')) {
            $('btn-learn-tab').addEventListener('click', function () { startTask('learn'); });
        }
        document.querySelectorAll('#range-group .seg-btn').forEach(function (b) {
            b.addEventListener('click', function () {
                state.range = b.dataset.range;
                document.querySelectorAll('#range-group .seg-btn').forEach(function (x) {
                    x.classList.toggle('active', x === b);
                });
                if (window.ChartKit) window.ChartKit.setRange(RANGE_BARS[state.range]);
            });
        });
        const overlayMap = { 'ov-sma20': 'sma20', 'ov-sma50': 'sma50', 'ov-sma200': 'sma200', 'ov-volume': 'volume' };
        Object.keys(overlayMap).forEach(function (id) {
            $(id).addEventListener('change', function (e) {
                state.overlays[overlayMap[id]] = e.target.checked;
                if (window.ChartKit) window.ChartKit.setOverlay(overlayMap[id], e.target.checked);
            });
        });
        $('btn-refresh').addEventListener('click', function () { startTask('refresh'); });
        $('btn-learn').addEventListener('click', function () { startTask('learn'); });
        $('btn-rescan').addEventListener('click', rescanPatterns);
        $('patterns-select').addEventListener('change', function (e) {
            state.patternsTicker = e.target.value;
            loadPatterns();
        });
        $('btn-clear-log').addEventListener('click', clearLog);
        $('chk-always').addEventListener('change', onAutoToggle);
        $('sel-interval').addEventListener('change', onIntervalChange);
        $('add-btn').addEventListener('click', onAddButton);
        $('add-input').addEventListener('input', onAddInput);
        $('add-input').addEventListener('keydown', function (e) {
            if (e.key === 'Enter') {
                e.preventDefault();
                onAddButton();
            } else if (e.key === 'Escape') {
                hideSearch();
            }
        });
        $('btn-live-load').addEventListener('click', startLiveLoad);
        $('btn-live-stop').addEventListener('click', stopLive);
        document.addEventListener('click', function (e) {
            const box = $('search-results');
            if (!box || box.classList.contains('hidden')) return;
            if (!e.target.closest('.add-box') && !e.target.closest('#search-results')) hideSearch();
        });
    }

    document.addEventListener('DOMContentLoaded', function () {
        try {
            const saved = localStorage.getItem('stocklens.liveSource');
            if (saved === 'yahoo' || saved === 'alpaca') state.liveSource = saved;
        } catch (_) { /* ignore */ }
        bindEvents();
        $('live-source').value = state.liveSource;
        updateLiveCard(state.liveSource);
        initBridge();
        state.booted = true;
        /* initial load: try immediately, then let polling pick up busy jobs */
        refreshAll().catch(handleError);
        pollStatus();
    });
})();

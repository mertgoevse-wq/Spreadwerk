"use strict";

const byId = (id) => document.getElementById(id);
const priceChart = byId("price-chart");
const chartContext = priceChart.getContext("2d");
const equityChart = byId("equity-chart");
const equityContext = equityChart.getContext("2d");
const symbolPicker = byId("symbol-picker");
const tickerTrack = byId("ticker-track");
const historyKey = "spreadwerk.market-history.v1";
const historySeconds = 900;
const defaultFreshSeconds = 4;
const lineColors = ["#0f6b5c", "#b45309", "#1d4ed8", "#a21caf", "#4d7c0f", "#475569"];
const namedColors = { coinbase: 0, bitstamp: 1, kraken: 2, bitvavo: 3, binance: 4 };
const venueNames = { kraken: "Kraken", bitstamp: "Bitstamp", coinbase: "Coinbase", bitvavo: "Bitvavo", binance: "Binance" };
const money = new Intl.NumberFormat("de-DE", { style: "currency", currency: "EUR" });
const signedMoney = new Intl.NumberFormat("de-DE", { style: "currency", currency: "EUR", signDisplay: "exceptZero" });
const preciseMoney = new Intl.NumberFormat("de-DE", { style: "currency", currency: "EUR", minimumFractionDigits: 2, maximumFractionDigits: 4, signDisplay: "exceptZero" });
const price = new Intl.NumberFormat("de-DE", { style: "currency", currency: "EUR", minimumFractionDigits: 2, maximumFractionDigits: 6 });
const decimal = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 2 });
const signedDecimal = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 2, signDisplay: "exceptZero" });
const percent = new Intl.NumberFormat("de-DE", { style: "percent", maximumFractionDigits: 3, signDisplay: "exceptZero" });
const units = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 9 });
const clock = new Intl.DateTimeFormat("de-DE", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const minuteClock = new Intl.DateTimeFormat("de-DE", { hour: "2-digit", minute: "2-digit" });
const usualAssets = ["BTC", "ETH", "SOL", "XRP", "LINK", "BNB", "DOGE", "ADA", "AVAX", "DOT", "LTC", "BCH"];
const marketHistory = readHistory();
let activeSymbol = "";
let activeMinutes = 5;
let chartPause = null;
let chartCursor = null;
let chartLayout = null;
let chartSeries = [];
let legendKey = "";
const hiddenVenues = new Set();
let tickerKeys = "";
let tickerPrices = [];
let tickerSource = [];
let state = null;
let connected = false;
let busy = false;
let requesting = false;
let lastSave = 0;
let feedbackTimer;

function node(tag, text, className) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
}

function setText(id, value) {
    const element = byId(id);
    if (element && element.textContent !== value) element.textContent = value;
}

function present(id, text, tone) {
    setText(id, text);
    const element = byId(id);
    if (element) element.dataset.tone = tone;
}

function nowSeconds() {
    return Date.now() / 1000;
}

function formatNumber(value, formatter) {
    return Number.isFinite(value) ? formatter.format(value) : "–";
}

function formatTime(timestamp) {
    return Number.isFinite(timestamp) ? clock.format(timestamp * 1000) : "–";
}

function formatPrice(value) {
    return formatNumber(value, value >= 20 ? money : price);
}

function movementTone(value) {
    if (value > 0) return "good";
    return value < 0 ? "bad" : "muted";
}

function pair(symbol) {
    return symbol.replace(/(?:[-/]?EUR)$/i, "") + "/EUR";
}

function venueName(venue) {
    return String(venueNames[venue.toLowerCase()] || venue);
}

function venueColor(venue) {
    const name = venue.toLowerCase();
    const index = namedColors[name] ?? Array.from(name).reduce((sum, item) => sum + item.charCodeAt(0), 0);
    return lineColors[index % lineColors.length];
}

function validQuote(quote) {
    return quote && typeof quote.venue === "string" && typeof quote.symbol === "string"
        && Number.isFinite(quote.ts) && Number.isFinite(quote.ask) && Number.isFinite(quote.bid)
        && quote.bid > 0 && quote.ask >= quote.bid;
}

function quoteIsFresh(quote, now) {
    return connected && quote.ts >= now - (state.fresh_seconds || defaultFreshSeconds) && quote.ts <= now + 1;
}

function midprice(quote) {
    return (quote.bid + quote.ask) / 2;
}

function readHistory() {
    const history = new Map();
    try {
        const saved = JSON.parse(localStorage.getItem(historyKey));
        if (!Array.isArray(saved)) return history;
        const now = nowSeconds();
        for (const series of saved.slice(0, 80)) {
            if (!series || typeof series.symbol !== "string" || typeof series.venue !== "string" || !Array.isArray(series.points)) continue;
            const points = series.points.slice(-500).filter((point) => point
                && Number.isFinite(point.ts) && point.ts > now - historySeconds && point.ts <= now + 1
                && Number.isFinite(point.price) && point.price > 0);
            if (points.length) history.set(seriesKey(series), { venue: series.venue, symbol: series.symbol, points });
        }
    } catch {
        // The chart still works when browser storage is unavailable.
    }
    return history;
}

function writeHistory() {
    try {
        localStorage.setItem(historyKey, JSON.stringify([...marketHistory.values()].slice(-36)));
    } catch {
        // Storage limits do not interrupt market display.
    }
}

function seriesKey({ symbol, venue }) {
    return JSON.stringify([symbol, venue]);
}

function recordQuotes(quotes, now) {
    for (const [key, series] of marketHistory) {
        series.points = series.points.filter((point) => point.ts >= now - historySeconds);
        if (!series.points.length) marketHistory.delete(key);
    }
    for (const quote of quotes) {
        if (quote.symbol !== activeSymbol && !usualAssets.includes(quote.symbol)) continue;
        const key = seriesKey(quote);
        const series = marketHistory.get(key) || { symbol: quote.symbol, venue: quote.venue, points: [] };
        const last = series.points.at(-1);
        if (!last || quote.ts - last.ts >= 1.8) {
            series.points.push({ ts: quote.ts, price: midprice(quote) });
            marketHistory.set(key, series);
        }
    }
    if (now - lastSave > 15) {
        lastSave = now;
        writeHistory();
    }
}

function setTicker(quotes) {
    tickerSource = quotes;
    const limit = window.innerWidth < 1380 ? 5 : window.innerWidth < 1600 ? 6 : 7;
    const ranked = [...quotes].sort((a, b) => assetRank(a.symbol) - assetRank(b.symbol)
        || a.symbol.localeCompare(b.symbol) || a.venue.localeCompare(b.venue));
    const primary = new Map();
    for (const quote of ranked) {
        if (!primary.has(quote.symbol)) primary.set(quote.symbol, quote);
    }
    const ordered = [...primary.values()].slice(0, limit);
    for (const quote of ranked) {
        if (ordered.length >= limit) break;
        if (!ordered.includes(quote)) ordered.push(quote);
    }
    const keys = JSON.stringify(ordered.map(seriesKey));
    if (keys !== tickerKeys) {
        tickerKeys = keys;
        tickerPrices = [];
        tickerTrack.replaceChildren();
        if (ordered.length) {
            for (const quote of ordered) {
                const item = node("span", undefined, "ticker-item");
                item.style.setProperty("--line-color", venueColor(quote.venue));
                const value = node("span", undefined, "ticker-price");
                item.append(node("span", undefined, "ticker-dot"),
                    node("span", pair(quote.symbol), "ticker-pair"),
                    node("span", venueName(quote.venue), "ticker-venue"), value);
                tickerTrack.append(item);
                tickerPrices.push({ value, quote });
            }
        } else {
            tickerTrack.append(node("span", "Warte auf Euro-Kurse der Börsen …", "ticker-placeholder"));
        }
    }
    setText("ticker-meta", ordered.length ? ordered.length + " Kurse · EUR" : "–");
    for (const { value, quote } of tickerPrices) {
        const text = formatPrice(midprice(quote));
        if (value.textContent !== text) value.textContent = text;
    }
}

function assetRank(symbol) {
    const position = usualAssets.indexOf(pair(symbol).split("/")[0]);
    return position === -1 ? usualAssets.length : position;
}

function updateSymbols(quotes) {
    const venuesBySymbol = new Map();
    for (const { symbol, venue } of [...quotes, ...marketHistory.values()]) {
        if (!symbol || !venue) continue;
        const venues = venuesBySymbol.get(symbol) || new Set();
        venues.add(venue);
        venuesBySymbol.set(symbol, venues);
    }
    const symbols = [...venuesBySymbol.keys()]
        .filter((symbol) => symbol === activeSymbol || venuesBySymbol.get(symbol).size > 1)
        .sort((a, b) => assetRank(a) - assetRank(b) || a.localeCompare(b))
        .slice(0, 30);
    if (activeSymbol && !symbols.includes(activeSymbol)) symbols.push(activeSymbol);
    const existing = Array.from(symbolPicker.options, (option) => option.value);
    if (symbols.length && existing.join("|") !== symbols.join("|")) {
        symbolPicker.replaceChildren(...symbols.map((symbol) => {
            const option = node("option", pair(symbol));
            option.value = symbol;
            return option;
        }));
    } else if (!symbols.length && !symbolPicker.disabled) {
        symbolPicker.replaceChildren(node("option", "Warte auf Daten"));
    }
    symbolPicker.disabled = !symbols.length;
    if (!symbols.includes(activeSymbol)) activeSymbol = symbols[0] || "";
    if (activeSymbol) symbolPicker.value = activeSymbol;
}

function makePill(text, tone) {
    const pill = node("span", text, "pill");
    pill.dataset.tone = tone;
    return pill;
}

function renderVenues(quotes, freshQuotes, account) {
    const venues = Object.entries(state.venues || {});
    const balances = new Map((account.balances || []).map((row) => [row.venue, row]));
    const rows = venues.map(([venue, status]) => {
        const available = freshQuotes.filter((quote) => quote.venue === venue);
        const latest = Math.max(...quotes.filter((quote) => quote.venue === venue).map((quote) => quote.ts));
        const row = node("div", undefined, "venue-row");
        const id = node("div", undefined, "venue-id");
        const badge = node("span", venueName(venue).charAt(0).toUpperCase(), "venue-icon");
        badge.style.setProperty("--line-color", venueColor(venue));
        badge.setAttribute("aria-hidden", "true");
        const info = node("div", undefined, "venue-details");
        const balance = balances.get(venue);
        const cash = balance && Number.isFinite(balance.cash_eur) ? formatNumber(balance.cash_eur, money) + " frei" : "";
        const instruments = available.length ? available.length + " EUR-" + (available.length === 1 ? "Paar" : "Paare") : "";
        const listed = state.coverage?.[venue]?.listed;
        const detail = [Number.isFinite(listed) ? available.length + " aktuell · " + listed + " gelistet" : instruments,
            cash || (listed ? "Beobachtung" : "")].filter(Boolean).join(" · ");
        const assets = Object.entries(balance?.assets || {}).filter(([, quantity]) => Number.isFinite(quantity) && quantity > 0);
        info.append(node("strong", venueName(venue)), node("span", detail || (Number.isFinite(latest) ? "Letzter Kurs " + formatTime(latest) : "Warte auf Kurse")));
        if (assets.length) info.append(node("span", assets.map(([symbol, quantity]) => formatNumber(quantity, units) + " " + pair(symbol).split("/")[0]).join(" · ")));
        id.append(badge, info);
        const upstream = typeof status === "string" ? status : "";
        let label = upstream || "Verbindet";
        if (!connected) label = "Unterbrochen";
        else if (!available.length && label.startsWith("Live")) label = "Keine frischen Kurse";
        const tone = available.length ? "good" : label === "Verbindet" ? "muted" : "warn";
        const shortened = label.startsWith("Nicht verfügbar") ? "Nicht verfügbar" : label;
        const pill = makePill(shortened, tone);
        pill.title = label;
        row.append(id, pill);
        return row;
    });
    byId("venue-list").replaceChildren(...(rows.length ? rows : [node("p", "Keine Börsen in der lokalen Konfiguration.", "empty-note")]));
    const count = new Set(freshQuotes.map((quote) => quote.venue)).size;
    setText("venue-count", count + " / " + venues.length);
    setText("venue-count-note", count ? "Kurse aus den letzten " + (state.fresh_seconds || defaultFreshSeconds) + " Sekunden" : "Warte auf aktuelle Kurse");
}

function cell(text, className) {
    return node("td", text, className);
}

function emptyRow(columns, text) {
    const row = node("tr");
    const message = cell(text, "table-empty");
    message.colSpan = columns;
    row.append(message);
    return row;
}

function ageText(timestamp, now) {
    const age = Math.max(0, Math.floor(now - timestamp));
    if (age >= 60) return Math.floor(age / 60) + " min";
    return age + " s";
}

function renderQuotes(quotes, now, indications = []) {
    setText("book-symbol", activeSymbol ? pair(activeSymbol) + " · beste verfügbare Preise je Börse" : "Euro-Kurse des gewählten Paars");
    const books = quotes.filter((quote) => quote.symbol === activeSymbol).sort((a, b) => a.venue.localeCompare(b.venue));
    const rows = books.map((quote) => {
        const row = node("tr");
        const fresh = quoteIsFresh(quote, now);
        const age = cell(ageText(quote.ts, now) + (fresh ? "" : " · veraltet"));
        age.dataset.tone = fresh ? "good" : "warn";
        age.title = new Date(quote.ts * 1000).toLocaleString("de-DE");
        row.append(cell(venueName(quote.venue)), cell(formatPrice(quote.ask), "number"), cell(formatPrice(quote.bid), "number"), age);
        return row;
    });
    for (const quote of indications.filter((item) => item.symbol === activeSymbol)) {
        const row = node("tr");
        const age = cell(ageText(quote.received_at, now) + " · Referenz");
        age.title = "Zeitpunkt des Abrufs. Der Börsenzeitstempel fehlt.";
        row.append(cell(venueName(quote.venue)), cell(formatPrice(quote.ask), "number"),
            cell(formatPrice(quote.bid), "number"), age);
        rows.push(row);
    }
    byId("quotes").replaceChildren(...(rows.length ? rows : [emptyRow(4, "Für dieses Paar liegt derzeit kein Börsenkurs vor.")]));
}

function renderOpportunities(opportunities) {
    const ranked = [...opportunities].sort((a, b) => Number(b.eligible) - Number(a.eligible) || (b.net_eur ?? -Infinity) - (a.net_eur ?? -Infinity));
    const rows = ranked.slice(0, 10).map((opportunity) => {
        const row = node("tr");
        const verdict = cell();
        const badge = makePill(opportunity.eligible ? "Ausführbar" : "Blockiert", opportunity.eligible ? "good" : "muted");
        verdict.append(badge);
        if (opportunity.reason) {
            badge.title = opportunity.reason;
            if (!opportunity.eligible) verdict.append(node("small", opportunity.reason, "table-subline"));
        }
        const net = cell(opportunity.quantity > 0 ? formatNumber(opportunity.net_eur, preciseMoney) : "–", "number");
        net.dataset.tone = movementTone(opportunity.net_eur);
        if (Number.isFinite(opportunity.net_bps)) {
            const basisPoints = node("small", signedDecimal.format(opportunity.net_bps) + " Bp.", "table-subline");
            basisPoints.title = "Basispunkte: 100 Basispunkte entsprechen 1 Prozentpunkt.";
            net.append(basisPoints);
        }
        const asset = cell(pair(opportunity.symbol));
        if (opportunity.quantity > 0) asset.append(node("small", units.format(opportunity.quantity), "table-subline"));
        row.append(asset, cell(venueName(opportunity.buy) + " → " + venueName(opportunity.sell)), net, verdict);
        return row;
    });
    byId("opportunities").replaceChildren(...(rows.length ? rows : [emptyRow(4, "Warte auf gleichzeitig aktuelle Kurse von mehreren Börsen.")]));
    const best = [...opportunities].filter((entry) => Number.isFinite(entry.net_bps)).sort((a, b) => b.net_bps - a.net_bps)[0];
    present("best-spread", best ? percent.format(best.net_bps / 10000) : "–", movementTone(best?.net_bps));
    const blockedCount = state?.account?.blocked_by_cost_count;
    const bestContext = best
        ? pair(best.symbol) + " · " + venueName(best.buy) + " → " + venueName(best.sell)
        : Number.isFinite(blockedCount) && blockedCount > 0
            ? decimal.format(blockedCount) + " Routen nach Kosten/Puffer blockiert"
            : "Warte auf vergleichbare Kurse";
    setText("best-note", bestContext);
}

function headlineBook() {
    // One paper account. The legacy arbitrage ledger is only a market scanner;
    // its balance is deliberately not mixed into this headline.
    const raw = state?.account || {};
    const live = state?.paper_live || {};
    if (Number.isFinite(live.equity_eur) && Number.isFinite(live.start_capital_eur)) {
        return { ...raw, live: true, equity_eur: live.equity_eur, pnl_eur: live.pnl_eur,
            cash_eur: live.cash_eur, initial_eur: live.start_capital_eur,
            trade_count: live.closed_total, max_drawdown_pct: live.drawdown_pct,
            trades: live.trades || [], history: live.history || [] };
    }
    return { ...raw, live: false, history: [] };
}

function tradeTime(trade) {
    if (Number.isFinite(trade.ts)) return formatTime(trade.ts);
    if (typeof trade.created_at !== "string") return "–";
    const moment = Date.parse(trade.created_at.replace(" ", "T") + "Z");
    return Number.isFinite(moment) ? clock.format(moment) : trade.created_at;
}

function renderAccount(account) {
    const book = headlineBook();
    setText("equity", formatNumber(book.equity_eur, money));
    const initial = formatNumber(book.initial_eur, money);
    const seeded = !book.live && account.seeded && account.seed_symbol && account.seed_venue;
    const equityNote = book.live ? "Spielgeldkonto · Start " + initial
        : !Number.isFinite(book.equity_eur) && seeded ? "Kurs für Kontobewertung fehlt"
        : seeded ? "Start " + initial + " · " + pair(account.seed_symbol).split("/")[0]
            : "Startkapital " + initial;
    setText("equity-note", equityNote);
    present("pnl", formatNumber(book.pnl_eur, signedMoney), movementTone(book.pnl_eur));
    const pnlParts = book.live ? ["Spielgeldkonto seit Start"]
        : ["Realisiert " + formatNumber(account.realized_eur, preciseMoney)];
    if (Number.isFinite(book.max_drawdown_pct)) {
        pnlParts.push("Max. DD " + decimal.format(book.max_drawdown_pct) + " %");
    }
    if (Number.isFinite(account.blocked_by_cost_count) && account.blocked_by_cost_count > 0) {
        pnlParts.push(decimal.format(account.blocked_by_cost_count) + " durch Kosten blockiert");
    }
    setText("pnl-note", pnlParts.join(" · "));
    setText("cash", formatNumber(book.cash_eur, money));
    const trades = Array.isArray(book.trades) ? book.trades : [];
    setText("trade-count", String(book.trade_count ?? trades.length));
    const rows = [...trades].sort((a, b) => (b.ts ?? Date.parse(b.created_at || 0)) - (a.ts ?? Date.parse(a.created_at || 0)))
        .slice(0, 12).map((trade) => {
        const row = node("tr");
        if (trade.side === "BUY" || trade.side === "SELL") {
            const side = cell(trade.side === "BUY" ? "Kauf" : "Verkauf");
            side.dataset.tone = trade.side === "BUY" ? "good" : "bad";
            row.append(cell(tradeTime(trade)), cell(pair(trade.symbol)), side,
                cell(formatNumber(trade.quantity, units), "number"),
                cell(formatPrice(trade.price_quote), "number"));
            return row;
        }
        const net = cell(formatNumber(trade.net_eur, preciseMoney), "number");
        net.dataset.tone = movementTone(trade.net_eur);
        row.append(cell(formatTime(trade.ts)), cell(pair(trade.symbol)),
            cell(venueName(trade.buy) + " → " + venueName(trade.sell)),
            cell(formatNumber(trade.quantity, units), "number"), net);
        return row;
    });
    byId("trades").replaceChildren(...(rows.length ? rows : [emptyRow(5, "Noch keine Papierabschlüsse.")]));
    drawEquity(book);
}

function prepareCanvas(canvas, context) {
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (!context || !width || !height) return null;
    const scale = Math.min(2, window.devicePixelRatio || 1);
    const pixelWidth = Math.floor(width * scale);
    const pixelHeight = Math.floor(height * scale);
    if (canvas.width !== pixelWidth || canvas.height !== pixelHeight) {
        canvas.width = pixelWidth;
        canvas.height = pixelHeight;
    }
    context.setTransform(scale, 0, 0, scale, 0, 0);
    context.clearRect(0, 0, width, height);
    return { width, height };
}

function drawEquity(account) {
    const context = equityContext;
    const bounds = prepareCanvas(equityChart, context);
    if (!bounds) return;
    const { width, height } = bounds;
    const series = (account.history || []).filter((point) => Number.isFinite(point.equity_eur) && Number.isFinite(point.ts));
    setText("equity-history-from", series.length ? "Zuletzt " + formatTime(series.at(-1).ts) : "Warte auf Bewertung");
    if (!series.length) return;

    const initial = account.initial_eur;
    const values = series.map((point) => point.equity_eur);
    if (Number.isFinite(initial)) values.push(initial);
    const min = Math.min(...values);
    const max = Math.max(...values);
    const padding = Math.max(0.015, (max - min) * 0.1);
    const start = series[0].ts;
    const end = series.at(-1).ts;
    const x = (timestamp) => end > start ? 4 + (timestamp - start) / (end - start) * (width - 8) : width - 4;
    const y = (value) => height - 8 - (value - min + padding) / (max - min + padding * 2) * (height - 16);
    if (Number.isFinite(initial)) {
        context.lineWidth = 1;
        context.strokeStyle = "#cfc5b4";
        context.setLineDash([3, 4]);
        context.beginPath();
        context.moveTo(0, y(initial));
        context.lineTo(width, y(initial));
        context.stroke();
        context.setLineDash([]);
    }
    context.lineWidth = 1.6;
    context.strokeStyle = "#0d5c52";
    context.fillStyle = "#0d5c52";
    context.beginPath();
    let last;
    for (const point of series) {
        const method = !last || point.ts - last.ts > 25 ? "moveTo" : "lineTo";
        context[method](x(point.ts), y(point.equity_eur));
        last = point;
    }
    context.stroke();
    context.beginPath();
    context.arc(x(last.ts), y(last.equity_eur), 3, 0, Math.PI * 2);
    context.fill();
}

function drawChart(now, series) {
    const context = chartContext;
    const bounds = prepareCanvas(priceChart, context);
    if (!bounds) return;
    const { width, height } = bounds;

    const observations = series.flatMap((line) => line.points.map((point) => point.price));
    const min = Math.min(...observations);
    const max = Math.max(...observations);
    const padding = Math.max((max - min) * 0.16, max * 0.00004);
    const axisMin = min - padding;
    const axisMax = max + padding;
    const axisPrice = new Intl.NumberFormat("de-DE", {
        minimumFractionDigits: 0,
        maximumFractionDigits: max >= 10 ? 2 : 6,
    });
    const firstSample = series.length
        ? Math.min(...series.map((line) => line.points[0].ts)) : now;
    const start = Math.max(now - activeMinutes * 60, firstSample - 2);
    const left = 12;
    const right = width - (observations.length ? (width < 500 ? 74 : 91) : 13);
    const top = 17;
    const bottom = height - 28;
    const x = (timestamp) => left + (timestamp - start) / (now - start) * (right - left);
    const y = (value) => bottom - (value - axisMin) / (axisMax - axisMin) * (bottom - top);
    chartLayout = { start, end: now, left, right };

    context.font = "10px 'Cascadia Mono', Consolas, monospace";
    context.textBaseline = "middle";
    context.lineWidth = 1;
    context.strokeStyle = "#e8e0d2";
    context.fillStyle = "#7c7364";
    for (let index = 0; index <= 4; index += 1) {
        const ordinate = top + (bottom - top) * index / 4;
        context.beginPath();
        context.moveTo(left, ordinate);
        context.lineTo(right, ordinate);
        context.stroke();
        if (observations.length) context.fillText(axisPrice.format(axisMax - (axisMax - axisMin) * index / 4) + " €", right + 7, ordinate, width - right - 10);
    }

    const intervals = width < 480 ? 3 : 5;
    for (let index = 0; index <= intervals; index += 1) {
        const abscissa = left + (right - left) * index / intervals;
        const timestamp = start + (now - start) * index / intervals;
        context.beginPath();
        context.moveTo(abscissa, top);
        context.lineTo(abscissa, bottom);
        context.stroke();
        if (observations.length) {
            const labels = now - start < 120 ? clock : minuteClock;
            const text = labels.format(timestamp * 1000);
            const labelX = Math.max(5, abscissa - context.measureText(text).width / 2);
            context.fillText(text, labelX, height - 11);
        }
    }

    context.save();
    context.beginPath();
    context.rect(left - 3, top - 4, right - left + 7, bottom - top + 8);
    context.clip();
    for (const line of series) {
        const color = venueColor(line.venue);
        context.strokeStyle = color;
        context.fillStyle = color;
        context.lineWidth = 1.8;
        context.lineJoin = "round";
        context.beginPath();
        let previous;
        for (const point of line.points) {
            if (!previous || point.ts - previous.ts > 8) context.moveTo(x(point.ts), y(point.price));
            else context.lineTo(x(point.ts), y(point.price));
            previous = point;
        }
        context.stroke();
        const last = line.points.at(-1);
        context.beginPath();
        context.arc(x(last.ts), y(last.price), 3.2, 0, Math.PI * 2);
        context.fill();
        context.lineWidth = 1.4;
        context.strokeStyle = "#fbf8f1";
        context.stroke();
    }
    const cursor = Math.max(start, Math.min(now, chartCursor));
    const inspector = byId("chart-inspector");
    inspector.hidden = chartCursor === null || !series.length;
    if (!inspector.hidden) {
        const position = x(cursor);
        context.strokeStyle = "#8a8172";
        context.lineWidth = 1;
        context.setLineDash([4, 4]);
        context.beginPath();
        context.moveTo(position, top);
        context.lineTo(position, bottom);
        context.stroke();
        context.setLineDash([]);
        const rows = [];
        for (const line of series) {
            const point = nearestChartPoint(line.points, cursor);
            if (Math.abs(point.ts - cursor) > 4) continue;
            const color = venueColor(line.venue);
            context.fillStyle = color;
            context.beginPath();
            context.arc(x(point.ts), y(point.price), 4.5, 0, Math.PI * 2);
            context.fill();
            const row = node("div", undefined, "legend-item");
            row.style.setProperty("--line-color", color);
            row.append(node("span", venueName(line.venue)), node("b", formatPrice(point.price)));
            rows.push(row);
        }
        inspector.style.left = position > width / 2 ? "12px" : "auto";
        inspector.style.right = position > width / 2 ? "auto" : "12px";
        inspector.replaceChildren(node("strong", formatTime(cursor)),
            ...(rows.length ? rows : [node("div", "Keine Messung")]));
    }
    context.restore();
}

function nearestChartPoint(points, timestamp) {
    let low = 0;
    let high = points.length - 1;
    while (low < high) {
        const mid = Math.floor((low + high) / 2);
        if (points[mid].ts < timestamp) low = mid + 1;
        else high = mid;
    }
    return low && timestamp - points[low - 1].ts < points[low].ts - timestamp
        ? points[low - 1] : points[low];
}

function chartLines(now) {
    return [...marketHistory.values()]
        .filter((line) => line.symbol === activeSymbol)
        .map((line) => {
            const points = line.points.filter((point) => point.ts >= now - activeMinutes * 60 && point.ts <= now);
            let first = 0;
            for (let index = points.length - 1; index > 0; index -= 1) {
                if (points[index].ts - points[index - 1].ts > 45) {
                    first = index;
                    break;
                }
            }
            return { venue: line.venue, points: points.slice(first) };
        })
        .filter((line) => line.points.length).sort((a, b) => a.venue.localeCompare(b.venue));
}

function resetChartPause() {
    chartPause = null;
    chartCursor = null;
    byId("chart-pause").setAttribute("aria-pressed", "false");
}

function renderChart(now, freshQuotes) {
    const lines = chartPause?.lines || chartLines(now);
    byId("chart-pause").disabled = !lines.length;
    chartSeries = lines.filter((line) => !hiddenVenues.has(line.venue));
    const quotes = freshQuotes.filter((quote) => quote.symbol === activeSymbol);
    const live = quotes.map(midprice).sort((a, b) => a - b);
    const median = live.length ? (live[Math.floor((live.length - 1) / 2)] + live[Math.floor(live.length / 2)]) / 2 : undefined;
    setText("chart-price", formatPrice(median));
    setText("chart-context", live.length > 1 ? "Median aus " + live.length + " Börsen" : live.length ? "Mittelkurs einer Börse" : "Kein aktueller Kurs");
    setText("chart-ask", quotes.length ? formatPrice(Math.min(...quotes.map((quote) => quote.ask))) : "–");
    setText("chart-bid", quotes.length ? formatPrice(Math.max(...quotes.map((quote) => quote.bid))) : "–");
    setText("chart-spread", live.length > 1 ? decimal.format(10000 * (live.at(-1) - live[0]) / median) + " Bp." : "–");
    const lastSample = Math.max(...chartSeries.map((line) => line.points.at(-1).ts));
    setText("chart-updated", chartPause ? "Verlauf gehalten · " + formatTime(chartPause.now)
        : Number.isFinite(lastSample) ? "Letzter Punkt " + formatTime(lastSample) : "");
    const key = JSON.stringify(lines.map((line) => line.venue));
    if (key !== legendKey) {
        legendKey = key;
        const legend = lines.map(({ venue }) => {
            const button = node("button", undefined, "legend-item");
            button.type = "button";
            button.dataset.venue = venue;
            button.style.setProperty("--line-color", venueColor(venue));
            button.append(node("i"), node("span", venueName(venue)));
            button.addEventListener("click", () => {
                if (hiddenVenues.has(venue)) hiddenVenues.delete(venue);
                else hiddenVenues.add(venue);
                render();
            });
            return button;
        });
        byId("chart-legend").replaceChildren(...legend);
    }
    for (const button of byId("chart-legend").querySelectorAll("button")) {
        button.setAttribute("aria-pressed", String(!hiddenVenues.has(button.dataset.venue)));
    }
    byId("chart-empty").hidden = Boolean(chartSeries.length);
    setText("chart-empty-title", lines.length ? "Börse in der Legende auswählen"
        : activeSymbol ? "Kein Messpunkt in diesem Zeitraum" : "Warte auf erste Live-Kurse");
    priceChart.setAttribute("aria-label", activeSymbol ? pair(activeSymbol) + " · mittlere Euro-Kurse je Börse · " + activeMinutes + " Minuten" : "Verlauf der mittleren Euro-Kurse je Börse");
    drawChart(chartPause?.now || now, chartSeries);
}

const toolStatuses = {
    idle: ["Bereit", "muted"],
    ready: ["Bereit", "muted"],
    running: ["Läuft", "good"],
    loading: ["Lädt", "warn"],
    queued: ["Wartet", "warn"],
    done: ["Fertig", "good"],
    complete: ["Fertig", "good"],
    completed: ["Fertig", "good"],
    ok: ["Fertig", "good"],
    error: ["Fehler", "bad"],
    unavailable: ["Nicht verfügbar", "warn"],
    off: ["Aus", "muted"],
    disabled: ["Aus", "muted"],
};

function renderToolStatus(id, value) {
    const status = typeof value === "string" ? value : "idle";
    present(id, ...(Object.hasOwn(toolStatuses, status) ? toolStatuses[status] : [status, "muted"]));
}

function renderTools() {
    const research = state.research || {};
    const ai = state.ai || {};
    const calibration = state.calibration || {};
    renderToolStatus("research-status", research.status);
    if (research.status === "complete" && research.report?.evidence === "quote_replay_unavailable") present("research-status", "Keine Daten", "warn");
    if (research.status === "complete" && research.report?.evidence === "quote_replay_partial") present("research-status", "Teildaten", "warn");
    setText("research-message", research.message || "Starte eine Auswertung historischer Euro-Marktdaten.");
    const report = research.report || {};
    const rows = [];
    for (const [key, label] of Object.entries({
        observations: "Zeitgleiche Kurse",
        processed_updates: "Verarbeitete Kursupdates",
        training_rows: "Kalibrierungspunkte",
        holdout_rows: "Prüfpunkte",
        holdout_dates: "Prüftag (UTC)",
        holdout_signals: "Prüfsignale",
        holdout_positive_after_delay: "Alle Routen nach Kosten positiv",
        paper_positive_after_delay: "Spielgeld-Börsen nach Kosten positiv",
    })) {
        const value = report[key];
        const display = Number.isFinite(value) ? decimal.format(value) : Array.isArray(value) ? value.join(", ") : value;
        if (typeof display === "string" && display) rows.push(node("dt", label), node("dd", display));
    }
    byId("research-report").replaceChildren(...rows);
    byId("research-report").hidden = !rows.length;
    const liveRows = [];
    if (Number.isFinite(calibration.samples)) {
        liveRows.push(node("dt", "Beobachtungen"), node("dd", decimal.format(calibration.samples)));
        if (Number.isFinite(calibration.routes)) liveRows.push(node("dt", "Routen"), node("dd", decimal.format(calibration.routes)));
        if (Number.isFinite(calibration.max_extra_bps)) liveRows.push(node("dt", "Maximaler Zusatzpuffer"), node("dd", decimal.format(calibration.max_extra_bps) + " Bp."));
    }
    byId("live-report").replaceChildren(...liveRows);
    byId("live-calibration").hidden = !liveRows.length;
    if (ai.configured) renderToolStatus("ai-status", ai.status);
    else present("ai-status", "Nicht eingerichtet", "muted");
    setText("ai-provider", ai.execution_role === "local_rules" ? "Lokale Regeln"
        : [ai.execution_provider || ai.provider, ai.execution_model || ai.model].filter(Boolean).join(" · ") || "Anbieter auswählen");
    setText("ai-message", ai.message || (ai.configured ? "Die KI kann den Marktstand einordnen." : "Lokalen oder externen KI-Anbieter in der Konfigurationsdatei aktivieren."));
    byId("auto-button").setAttribute("aria-pressed", String(Boolean(ai.automatic)));
    const active = ["running", "loading", "queued"];
    const researchButton = byId("research-button");
    if (researchButton) researchButton.disabled = busy || !connected || active.includes(research.status);
    byId("ai-button").disabled = busy || !connected || !(ai.configured || ai.analyst_configured) || active.includes(ai.status);
    byId("auto-button").disabled = busy || !connected || !ai.configured;
}

function toneForAutopilot(stateValue, enabled) {
    if (stateValue === "FAILED") return "bad";
    if (stateValue === "READY") return "good";
    if (!enabled) return "muted";
    if (stateValue === "RUNNING" || stateValue === "QUEUED") return "warn";
    return "muted";
}

function renderAutopilot() {
    const autopilot = state.autopilot || {};
    const account = headlineBook();
    const universe = (state.universe || {}).summary || {};
    const history = (state.strategy || {}).history || {};
    const live = (state.strategy || {}).live || {};
    const ai = state.ai || {};
    const enabled = Boolean(autopilot.enabled);
    const historyRunning = history.status === "running";
    const suite = (state.strategy || {}).suite || state.suite || {};
    const suiteRunning = suite.status === "running";
    const current = autopilot.current || {};
    const progress = autopilot.progress || {};
    const training = suiteRunning || enabled || historyRunning || autopilot.archive_running;
    const autopilotActive = Boolean(enabled || current.kind || historyRunning
        || autopilot.archive_running);
    const waitingForData = autopilot.waiting_for_data === true;
    const next = Number.isFinite(autopilot.next_cycle_at) && !current.kind && !historyRunning
        ? new Date(autopilot.next_cycle_at * 1000).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" }) : "";
    const cycleState = autopilot.cycle?.state === "STOPPED" ? "STOPPED" : autopilot.state;
    const button = byId("autopilot-button");
    button.dataset.running = String(training);
    button.disabled = busy || !connected;
    setText("autopilot-button-label", training ? "Training stoppen" : "Training starten");
    const statusLabels = { READY: "Abgeschlossen", FAILED: "Fehlgeschlagen", STOPPED: "Gestoppt" };
    const suiteStatus = ["complete", "stopped", "error"].includes(suite.status) ? suite.status : "";
    const suiteStatusText = suiteStatus === "complete" ? "Letzter Lauf abgeschlossen"
        : suiteStatus === "stopped" ? "Letzter Lauf gestoppt" : "Letzter Lauf fehlgeschlagen";
    const statusText = waitingForData ? "Wartet auf Marktdaten"
        : autopilotActive ? (autopilot.paused ? "Autopilot pausiert" : "Autopilot aktiv")
        : suiteRunning ? "Training aktiv" : suiteStatus ? suiteStatusText
        : autopilot.paused ? "Pausiert"
        : next && enabled ? "Automatik aktiv" : training ? "Training aktiv"
        : statusLabels[cycleState] || "Bereit";
    const statusTone = waitingForData ? "warn" : autopilotActive ? "warn"
        : suiteRunning ? "warn" : suiteStatus === "complete" ? "good"
        : suiteStatus === "stopped" ? "muted" : suiteStatus === "error" ? "bad"
        : toneForAutopilot(cycleState, training);
    present("autopilot-status", statusText, statusTone);
    setText("drawdown", Number.isFinite(account.max_drawdown_pct) ? decimal.format(account.max_drawdown_pct) + " %" : "–");
    setText("hero-trades", Number.isFinite(account.trade_count) ? decimal.format(account.trade_count) : "–");
    setText("active-markets", Number.isFinite(universe.active_markets) ? decimal.format(universe.active_markets) : "–");
    setText("data-quality", Number.isFinite(universe.data_quality_pct) ? decimal.format(universe.data_quality_pct) + " %" : "–");
    const modelText = [history.status || "idle", live.status || ""].filter(Boolean).join(" · ");
    setText("model-state", modelText || "–");
    setText("openclaw-state", ai.configured ? (ai.model || ai.provider || "bereit") : "nicht verbunden");
    const phases = {
        data_check: "Daten prüfen", research: "Marktarchive", train: "Modelle trainieren", train_core: "Kernmärkte trainieren",
        validate: "Backtest auswerten", swarm: "Strategien vergleichen", paper_evaluate: "Spielgeld auswerten",
        ai_review: "KI-Review", activate: "Papierhandel prüfen", cleanup: "Aufräumen",
        archive_tail: "Archiv vorbereiten", report: "Bericht erstellen",
    };
    const phase = current.kind ? phases[current.kind] || current.kind
        : historyRunning ? "Modelle trainieren" : autopilot.archive_running ? "Marktarchive"
            : next && !waitingForData ? "Nächster Lauf ab " + next : enabled && !waitingForData ? "Warte auf Job" : "";
    const stagePercent = suiteRunning ? Number(suite.percent)
        : current.progress ?? (autopilot.archive_running ? state.research?.progress?.percent
            : historyRunning ? history.progress?.percent : null);
    const stage = training && Number.isFinite(stagePercent) ? `${decimal.format(stagePercent)} % in dieser Phase` : "";
    setText("autopilot-phase", phase);
    setText("autopilot-counts", [stage, progress.total && training && !next && !waitingForData
        ? `${progress.done}/${progress.total} Phasen beendet` : ""].filter(Boolean).join(" · "));
    const failed = (autopilot.jobs || []).find((job) => job.state === "FAILED");
    const historyPhases = {
        starting: "Modelltraining wird vorbereitet.", discovering: "Börsen und Markthistorie werden ermittelt.",
        fetching: "Historische Kurse werden geladen.", archive: "Öffentliche Markthistorie wird geladen.",
        lightgbm: "LightGBM wird auf späteren Zeitfenstern geprüft.", lstm: "PyTorch LSTM wird trainiert.",
        ppo: "PPO wird trainiert und simuliert.", basket: "Das gemeinsame Budget wird im Backtest geprüft.",
        orderbook: "Das historische Orderbuch wird geprüft.",
        cleanup: "Temporäre Trainingsdateien werden aufgeräumt.",
    };
    const modelProgress = history.progress || {};
    const trainingMessage = historyRunning && historyPhases[modelProgress.phase];
    const suiteMessage = suite.message && ["running", "complete", "stopped", "error"].includes(suite.status)
        && (suiteRunning || !autopilot.cycle?.id) ? suite.message : "";
    const liveMessage = current.message
        || (trainingMessage && [trainingMessage, modelProgress.current_market].filter(Boolean).join(" · "))
        || (historyRunning && history.message)
        || (autopilot.archive_running && state.research?.message);
    const message = (autopilotActive && liveMessage)
        || suiteMessage || liveMessage
        || (waitingForData && "Automatischer Start, sobald frische Börsenkurse eintreffen.")
        || (cycleState === "FAILED" && (failed?.error || failed?.message))
        || (cycleState === "READY" ? "Trainingszyklus abgeschlossen." : cycleState === "STOPPED"
            ? "Trainingszyklus gestoppt." : enabled ? "Training eingeplant." : "Bereit für den nächsten Lauf.");
    setText("activity-message", message);
    const meter = byId("autopilot-meter");
    meter.hidden = !Number.isFinite(stagePercent);
    meter.value = training && Number.isFinite(stagePercent) ? Math.max(0, Math.min(100, stagePercent)) : 0;
    const candidate = autopilot.candidate;
    const candidateState = candidate && candidate.approved === true
        ? "freigegeben"
        : candidate && candidate.holdout_passed
            ? "Holdout bestanden · nicht freigegeben"
            : "nicht freigegeben";
    setText("candidate", candidate && candidate.symbol
        ? `${candidate.symbol} · ${decimal.format(Number(candidate.score_eur) || 0)} € · ${candidateState}`
        : "Kein freigegebener Kandidat");
    const log = byId("activity-log");
    if (log) {
        const events = (autopilot.events || []).slice(0, 6);
        log.replaceChildren(...events.map((event) => {
            const item = node("li");
            item.append(node("time", formatTime(event.ts)), node("span", event.message));
            return item;
        }));
    }
}

function renderSuite() {
    const suite = (state && (state.suite || (state.strategy || {}).suite)) || {};
    const status = suite.status || "idle";
    const running = status === "running";
    const percent = Math.max(0, Math.min(100, Number(suite.percent) || 0));
    const labels = {
        pending: "Wartet", running: "Läuft", trained: "Trainiert", reused: "Wiederverwendet",
        complete: "Fertig", error: "Fehler", failed: "Fehlgeschlagen",
        skipped: "Übersprungen", aborted: "Abgebrochen",
        probe_failed: "Adaption · Probe fehlgeschlagen",
    };
    const tones = { pending: "muted", running: "warn", trained: "good", reused: "good",
        complete: "good", error: "bad", failed: "bad", skipped: "muted",
        aborted: "muted", probe_failed: "warn" };
    const botKinds = {
        weights: "Gewichte", prompt_adapter: "Prompt-Adaption", parameter_search: "Parameter-Suche",
        online_calibration: "Online-Kalibrierung", fixed_rules: "Feste Regeln",
    };
    const botStatuses = {
        trained: "Trainiert", reused: "Wiederverwendet", skipped: "Übersprungen",
        failed: "Fehlgeschlagen", not_run: "Nicht gelaufen", not_in_suite: "Nicht in der Suite",
    };

    const dock = byId("train-dock");
    if (dock) {
        dock.hidden = !running;
        setText("train-dock-phase", percent > 0 ? `Training · ${Math.round(percent)} %` : "Training startet");
        const dockMeter = byId("train-dock-meter");
        if (dockMeter) dockMeter.value = percent;
        setText("train-dock-percent", `${Math.round(percent)} %`);
    }

    const statusEl = byId("suite-status");
    if (statusEl) {
        const text = running ? "Läuft" : status === "complete" ? "Abgeschlossen"
            : status === "error" ? "Fehler" : status === "stopped" ? "Gestoppt" : "Bereit";
        present("suite-status", text, running ? "warn" : status === "complete" ? "good" : status === "error" ? "bad" : "muted");
    }
    const meter = byId("suite-meter");
    if (meter) meter.value = percent;
    setText("suite-percent", `${Math.round(percent)} %`);
    const runLabel = suite.run_id ? " · Lauf " + suite.run_id : "";
    setText("suite-message", (suite.message || (running ? "Training läuft." : "Noch kein Lauf in dieser Sitzung.")) + runLabel);

    const start = byId("suite-start");
    if (start) start.disabled = busy || !connected || running;
    const stop = byId("suite-stop");
    if (stop) stop.hidden = !running;

    const list = byId("suite-models");
    if (list) {
        const models = Array.isArray(suite.models) ? suite.models : [];
        if (!models.length) {
            list.replaceChildren(node("li", "Die Suite trainiert FinBERT, LightGBM, LSTM, PPO, das Orderbuch und Qwen nacheinander.", "suite-empty"));
        } else {
            list.replaceChildren(...models.map((item) => {
                const stateName = labels[item.status] ? item.status : "pending";
                const li = node("li", undefined, "suite-model");
                li.dataset.state = stateName;
                const text = node("span", undefined, "suite-model-text");
                const detail = [item.detail || item.reason || labels[stateName],
                    item.artifact_hash ? "#" + item.artifact_hash : ""].filter(Boolean).join(" · ");
                text.append(node("strong", item.label || item.key), node("small", detail));
                const pill = node("span", labels[stateName], "pill suite-model-pill");
                pill.dataset.tone = tones[stateName];
                li.append(text, pill);
                return li;
            }));
        }
    }

    const botList = byId("suite-bots");
    if (botList) {
        const bots = Array.isArray(suite.bots) ? suite.bots : [];
        if (!bots.length) {
            botList.replaceChildren(node("li", "Noch kein Bot-Inventar in diesem Lauf.", "suite-empty"));
        } else {
            botList.replaceChildren(...bots.map((bot) => {
                const li = node("li", undefined, "suite-model");
                const status = botStatuses[bot.training_status] ? bot.training_status : "not_run";
                li.dataset.state = status === "failed" ? "failed" : status === "trained" || status === "reused" ? "trained" : "pending";
                const text = node("span", undefined, "suite-model-text");
                text.append(node("strong", bot.label || bot.key),
                    node("small", [botKinds[bot.kind] || bot.kind, bot.reason || bot.training_kind].filter(Boolean).join(" · ")));
                const pill = node("span", botStatuses[status] || "Nicht gelaufen", "pill suite-model-pill");
                pill.dataset.tone = status === "failed" ? "bad" : status === "trained" || status === "reused"
                    ? "good" : "muted";
                li.append(text, pill);
                return li;
            }));
        }
    }
    const sizingBox = byId("suite-sizing");
    if (sizingBox) {
        const sizing = suite.sizing || null;
        sizingBox.hidden = !sizing;
        if (sizing) {
            const provenance = sizing.source === "committed_snapshot"
                ? ` · Momentaufnahme ${String(sizing.generated_at || "").slice(0, 10)} (committed)`
                : sizing.source === "recomputed_from_report"
                    ? " · aus dem anchored-Bericht neu berechnet"
                    : "";
            setText("suite-sizing-copy", `${sizing.optimal_count} von ${sizing.qualified_families} positiven Familien · Ø-Korrelation ${decimal.format(sizing.average_correlation)} · effektive Breite ${decimal.format(sizing.effective_breadth)} · ${money.format(sizing.budget_eur)} Budget, ${money.format(sizing.cash_eur)} Reserve${provenance}`);
            const wiring = sizing.model_wiring;
            const modelLabels = Object.fromEntries((wiring?.models || []).map((model) =>
                [model.key, `${model.label}${model.artifact_exists ? "" : " (fehlt)"}`]));
            byId("suite-sizing-list").replaceChildren(...(sizing.selected || []).map((row) => {
                const li = node("li", undefined, "suite-model");
                const text = node("span", undefined, "suite-model-text");
                const review = (row.review_models || []).map((key) => modelLabels[key] || key);
                const detail = [
                    `${money.format(row.amount_eur)} · Sharpe ${decimal.format(row.sharpe)} · CAGR ${decimal.format(row.cagr_pct)} % · DD ${decimal.format(row.max_drawdown_pct)} %`,
                    review.length ? `Prüfpfad ${review.join(" → ")} · kein Orderrecht` : "",
                ].filter(Boolean).join(" · ");
                text.append(node("strong", row.family), node("small", detail));
                const pill = node("span", `${decimal.format(row.weight_pct)} %`, "pill suite-model-pill");
                pill.dataset.tone = row.sharpe > 0 ? "good" : "muted";
                li.append(text, pill);
                return li;
            }));
            const wiringNode = byId("suite-sizing-models");
            if (wiringNode) {
                wiringNode.hidden = !wiring;
                if (wiring) {
                    setText("suite-sizing-models", "KI-Prüfpfad je Sleeve · Modelle nur Prüfung, kein Orderrecht");
                }
            }
        }
    }
}

const swarmFamilyLabels = {
    momentum: "Momentum",
    mean_reversion: "Mean Reversion",
    breakout: "Breakout",
    spot_grid: "Spot-Grid",
    atr_trend: "ATR-Trend",
};

function renderSwarmResults(candidates, run) {
    const tbody = byId("swarm-results");
    if (!tbody) return;
    const items = Array.isArray(candidates) ? candidates : [];
    if (!items.length) {
        const message = run?.id && !["QUEUED", "RUNNING", "CANCELLING"].includes(run.status)
            ? "Keine Holdout-Ergebnisse in diesem Schwarm-Lauf."
            : "Noch keine abgeschlossenen Schwarm-Ergebnisse.";
        tbody.replaceChildren(emptyRow(6, message));
        return;
    }
    const rows = items.map((item) => {
        const row = node("tr");
        const rawMarket = typeof item.market === "string" ? item.market
            : (item.venue && item.symbol ? `${item.venue}:${item.symbol}` : item.symbol || "");
        const [venuePart, symbolPart] = rawMarket.includes(":")
            ? rawMarket.split(":", 2)
            : [item.venue || "", rawMarket];
        const marketText = symbolPart ? (/EUR$/i.test(symbolPart) ? pair(symbolPart) : symbolPart) : "–";
        const marketCell = cell(marketText);
        if (venuePart) marketCell.append(node("small", venueName(venuePart), "table-subline"));

        const familyCell = cell(swarmFamilyLabels[item.family] || item.family || "–");
        if (item.parameters && typeof item.parameters === "object") {
            familyCell.title = Object.entries(item.parameters)
                .map(([key, value]) => `${key}: ${value}`)
                .join(" · ");
        }
        const familyMeta = [
            Number.isFinite(item.round_trips) ? `${decimal.format(item.round_trips)} Umläufe` : null,
            Number.isFinite(item.max_drawdown_pct) ? `DD ${decimal.format(item.max_drawdown_pct)} %` : null,
        ].filter(Boolean).join(" · ");
        if (familyMeta) familyCell.append(node("small", familyMeta, "table-subline"));

        const holdoutCell = cell(formatNumber(item.ending_eur, money), "number");
        if (Number.isFinite(item.ending_eur)) {
            holdoutCell.dataset.tone = movementTone(item.ending_eur - 25);
        }
        if (Number.isFinite(item.realized_net_pnl_eur)) {
            holdoutCell.append(node("small", "Netto " + formatNumber(item.realized_net_pnl_eur, preciseMoney), "table-subline"));
        }

        const stressCell = cell(formatNumber(item.stress_ending_eur, money), "number");
        if (Number.isFinite(item.stress_ending_eur)) {
            stressCell.dataset.tone = movementTone(item.stress_ending_eur - 25);
        }

        const passiveDelta = Number.isFinite(item.over_passive_eur) ? formatNumber(item.over_passive_eur, preciseMoney) : "–";
        const trendDelta = Number.isFinite(item.over_trend_eur) ? formatNumber(item.over_trend_eur, preciseMoney) : "–";
        const vsCell = cell(`${passiveDelta} / ${trendDelta}`, "number");
        vsCell.title = "Ergebnisdifferenz bei 25 € gegen passives Halten und 20/80-Trend";
        const deltas = [item.over_passive_eur, item.over_trend_eur].filter(Number.isFinite);
        if (deltas.length) vsCell.dataset.tone = movementTone(Math.min(...deltas));

        const passed = Boolean(item.passed_at_25);
        const aboveStart = Number.isFinite(item.ending_eur) && item.ending_eur > 25;
        const statusLabel = passed ? "Bestanden" : aboveStart ? "> 25 €" : "Geprüft";
        const statusTone = passed ? "good" : aboveStart ? "warn" : "muted";
        const statusCell = cell();
        statusCell.append(makePill(statusLabel, statusTone));

        row.append(marketCell, familyCell, holdoutCell, stressCell, vsCell, statusCell);
        return row;
    });
    tbody.replaceChildren(...rows);
}

function renderSwarm() {
    const run = state.swarm;
    const button = byId("swarm-run");
    const scopeSelect = byId("swarm-scope");
    const budgetSelect = byId("swarm-budget");
    if (!run) {
        if (button) button.disabled = true;
        if (scopeSelect) scopeSelect.disabled = true;
        if (budgetSelect) budgetSelect.disabled = true;
        setText("swarm-status", "Der laufende Dienst stellt das Schwarm-Labor noch nicht bereit.");
        renderSwarmResults([], null);
        return;
    }
    const active = ["QUEUED", "RUNNING", "CANCELLING"].includes(run.status);
    const progress = run.progress || {};
    const totals = run.totals || {};
    const total = progress.markets_total || 0;
    const marketProgress = (progress.evaluation?.percent || 0) / 100;
    if (button) {
        button.disabled = busy || !connected || run.status === "CANCELLING";
        button.textContent = active ? "Schwarm anhalten" : "Schwarm starten";
    }
    if (scopeSelect) scopeSelect.disabled = busy || !connected || active;
    if (budgetSelect) budgetSelect.disabled = busy || !connected || active;
    const swarmMeter = byId("swarm-meter");
    if (swarmMeter) swarmMeter.value = total ? 100 * ((progress.markets_completed || 0) + marketProgress) / total : 0;
    const phases = { IDLE: `${decimal.format(run.candidate_budget_default)} Varianten eingeplant pro Lauf`,
        QUEUED: "Eingeplant", RUNNING: "Läuft", CANCELLING: "Wird angehalten",
        COMPLETE: "Abgeschlossen", PARTIAL: "Teilweise abgeschlossen", NO_EVIDENCE: "Keine auswertbaren Ergebnisse",
        FAILED: "Fehlgeschlagen", CANCELLED: "Angehalten" };
    setText("swarm-status", [phases[run.status], active && progress.message, run.error].filter(Boolean).join(" · "));
    const detail = byId("swarm-data");
    detail.hidden = !run.id;
    const counts = progress.evaluation?.counts || {};
    const currentScreened = active && totals.markets === progress.markets_completed ? counts.screened || 0 : 0;
    const screened = (totals.screened || 0) + currentScreened;
    const coverage = active && progress.requested_start && progress.requested_end
        ? `${progress.requested_start} bis ${progress.requested_end} (exklusiv)`
        : run.observed_from && run.observed_until ? `${run.observed_from} bis ${run.observed_until} (exklusiv)` : "";
    setText("swarm-data", [active && progress.market, coverage,
        total && `${totals.markets || 0}/${total} Märkte bearbeitet`,
        ...(run.request ? [`${decimal.format(screened)}/${decimal.format(run.request.candidate_budget)} gesichtet`,
            `${totals.finalists || 0} Finalisten · ${totals.holdout_evaluated || 0} im Abschlusstest`] : []),
        totals.holdout_evaluated && `${totals.passed_at_25} bestehen bei 25 €`,
        totals.reused && `${totals.reused} frühere Ergebnisse wiederverwendet`].filter(Boolean).join(" · "));
    const report = byId("swarm-report");
    report.hidden = !run.id;
    if (run.id) report.href = `/api/swarm?run=${encodeURIComponent(run.id)}`;
    renderSwarmResults(run.top_candidates, run);
}

let newsSignature = "";

function renderNews() {
    const news = state?.news || {};
    const items = Array.isArray(news.items) ? news.items : [];
    const track = byId("news-track");
    if (!track) return;
    const signature = items.slice(0, 10).map((item) => `${item.published}|${item.text}`).join("|");
    if (signature !== newsSignature) {
        newsSignature = signature;
        if (!items.length) {
            track.replaceChildren(node("span", "Noch keine Schlagzeilen empfangen.", "ticker-placeholder"));
        } else {
            // Two full headlines are readable at a glance; ten clipped ones are not.
            const entries = items.slice(0, 2).map((item) => {
                const tone = !Number.isFinite(item.score) ? "muted" : item.score > 0.12 ? "good" : item.score < -0.12 ? "bad" : "muted";
                const text = String(item.text || "").trim();
                const entry = node("span", undefined, "news-item");
                entry.dataset.tone = tone;
                entry.title = [text, `${item.source} · ${formatTime(item.published)}`,
                    item.symbols?.length ? "Symbole: " + item.symbols.join(", ") : null,
                    Number.isFinite(item.score) ? "Stimmung " + item.score.toFixed(2) : null].filter(Boolean).join("\n");
                entry.append(node("span", undefined, "dot"), node("span", text, "news-headline"),
                    node("span", `${item.source} · ${formatTime(item.published)}`, "source"));
                return entry;
            });
            track.replaceChildren(...entries);
        }
    }
    const feeds = Number.isFinite(news.feeds) ? news.feeds : 0;
    const active = Number.isFinite(news.active) ? news.active : items.length;
    setText("news-meta", `${active} Meldungen · ${feeds} Quellen`);
}

function formatWorldPrice(value) {
    if (!Number.isFinite(value)) return "–";
    const digits = value >= 1000 ? 0 : value >= 10 ? 2 : value >= 1 ? 3 : 5;
    return new Intl.NumberFormat("de-DE", { maximumFractionDigits: digits, minimumFractionDigits: digits }).format(value);
}

function renderWorld() {
    const world = state?.world || {};
    const list = byId("world-list");
    if (!list) return;
    const rows = Array.isArray(world.highlights) && world.highlights.length
        ? world.highlights.slice(0, 14)
        : Array.isArray(world.markets) ? world.markets.slice(0, 12) : [];
    if (!rows.length) {
        if (list.dataset.empty !== "1") {
            list.dataset.empty = "1";
            list.replaceChildren(node("li", "Noch keine Weltmarktdaten. Der Abruf startet beim Dienststart.", "empty-note"));
        }
        setText("world-meta", "Warte auf Tagesdaten");
        return;
    }
    list.dataset.empty = "0";
    const fragment = document.createDocumentFragment();
    for (const item of rows) {
        const row = node("li", undefined, "world-row");
        const name = node("span", item.name || item.symbol, "name");
        name.append(node("em", item.symbol));
        const change = Number.isFinite(item.change_pct) ? item.change_pct : null;
        const tone = change === null ? "muted" : change > 0 ? "good" : change < 0 ? "bad" : "muted";
        row.append(name,
            node("span", formatWorldPrice(item.price), "px"),
            node("span", change === null ? "–" : `${change > 0 ? "+" : ""}${change.toFixed(2)} %`, "chg"));
        row.lastChild.dataset.tone = tone;
        row.title = `${item.category} · ${item.currency} · Trend ${item.trend || "–"} · 60 Tage ${Number.isFinite(item.change_60d_pct) ? item.change_60d_pct.toFixed(1) + " %" : "–"}`;
        fragment.append(row);
    }
    list.replaceChildren(fragment);
    setText("world-meta", `${world.count || rows.length} Märkte · ${world.rising || 0} im Plus`);
}

function render() {
    const now = nowSeconds();
    const quotes = (state?.quotes || []).filter(validQuote);
    const freshQuotes = quotes.filter((quote) => quoteIsFresh(quote, now));
    recordQuotes(freshQuotes, now);
    setTicker(freshQuotes);
    const indications = connected ? (state?.indications || []) : [];
    updateSymbols([...quotes, ...indications]);
    renderChart(now, freshQuotes);
    renderQuotes(quotes, now, indications);
    present("feed-status", !connected ? (state ? "Verbindung unterbrochen" : "Dienst nicht erreichbar") : freshQuotes.length ? "Live-Kurse" : "Warte auf Kurse", freshQuotes.length ? "good" : "warn");

    if (!state) return;
    const account = state.account || {};
    const running = Boolean(state.paper_live?.running ?? state.running);
    const canRun = state.mode === "PAPER_ONLY";
    const runLabel = !connected ? "Status unbekannt" : state.error ? "Störung" : running ? "Papierhandel aktiv" : "Papierhandel pausiert";
    present("run-status", runLabel, !connected ? "warn" : state.error ? "bad" : running ? "good" : "muted");
    byId("run-status").title = state.error || "";
    byId("run-button").dataset.running = String(running);
    setText("run-button-label", running ? "Handel pausieren" : "Handel starten");
    byId("run-button").disabled = busy || !connected || !canRun;
    renderAccount(account);
    renderPaperLive();
    renderMicrotrade();
    renderAutopilot();
    renderSuite();
    renderSwarm();
    renderVenues(quotes, freshQuotes, account);
    renderNews();
    renderWorld();
    renderOpportunities(new Set(freshQuotes.map((quote) => quote.venue)).size > 1 ? (state.opportunities || []) : []);
    renderTools();
    const newest = Math.max(...freshQuotes.map((quote) => quote.ts));
    setText("market-updated", Number.isFinite(newest) ? "Letzter Kurs " + formatTime(newest) : "Warte auf Marktdaten");
    window.dispatchEvent(new CustomEvent("spreadwerk:state", { detail: state }));
}

async function refresh() {
    if (requesting) return;
    requesting = true;
    try {
        const response = await fetch("/api/dashboard", { cache: "no-store", signal: AbortSignal.timeout(8000) });
        if (!response.ok) throw new Error("Status nicht verfügbar");
        state = await response.json();
        connected = true;
    } catch {
        connected = false;
    } finally {
        requesting = false;
    }
    render();
}

function showFeedback(message, tone) {
    const feedback = byId("action-feedback");
    feedback.textContent = message;
    feedback.dataset.tone = tone;
    feedback.hidden = false;
    clearTimeout(feedbackTimer);
    feedbackTimer = setTimeout(() => { feedback.hidden = true; }, 7000);
}

async function act(path, body, success) {
    if (busy || !connected) return;
    busy = true;
    render();
    try {
        const response = await fetch(path, {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-Bot-Request": "1" },
            body: JSON.stringify(body),
            signal: AbortSignal.timeout(8000),
        });
        const result = await response.json().catch(() => ({}));
        if (!response.ok || result.ok === false) throw new Error(result.error || result.message || "Aktion konnte nicht ausgeführt werden.");
        showFeedback(success, "good");
        await refresh();
    } catch (error) {
        showFeedback(error.message, "bad");
    } finally {
        busy = false;
        render();
    }
}

symbolPicker.addEventListener("change", () => {
    activeSymbol = symbolPicker.value;
    hiddenVenues.clear();
    resetChartPause();
    render();
});

for (const button of document.querySelectorAll(".range-control button")) {
    button.addEventListener("click", () => {
        for (const option of document.querySelectorAll(".range-control button")) {
            option.setAttribute("aria-pressed", String(option === button));
        }
        activeMinutes = Number(button.dataset.minutes);
        resetChartPause();
        render();
    });
}

byId("chart-pause").addEventListener("click", (event) => {
    if (chartPause) resetChartPause();
    else {
        const now = nowSeconds();
        chartPause = { now, lines: chartLines(now) };
        event.currentTarget.setAttribute("aria-pressed", "true");
    }
    render();
});

priceChart.addEventListener("pointermove", (event) => {
    if (!chartLayout || !chartSeries.length) return;
    const { start, end, left, right } = chartLayout;
    const position = (event.offsetX - left) / (right - left);
    chartCursor = start + Math.max(0, Math.min(1, position)) * (end - start);
    drawChart(end, chartSeries);
});
priceChart.addEventListener("pointerleave", () => {
    chartCursor = null;
    if (chartLayout) drawChart(chartLayout.end, chartSeries);
});
priceChart.addEventListener("keydown", (event) => {
    if (!chartLayout || !chartSeries.length || !["ArrowLeft", "ArrowRight", "Escape"].includes(event.key)) return;
    event.preventDefault();
    if (event.key === "Escape") chartCursor = null;
    else {
        const timestamps = [...new Set(chartSeries.flatMap(({ points }) => points.map(({ ts }) => ts)))].sort((a, b) => a - b);
        if (chartCursor === null) chartCursor = timestamps.at(-1);
        else if (event.key === "ArrowLeft") chartCursor = timestamps.findLast((ts) => ts < chartCursor - 0.5) ?? timestamps[0];
        else chartCursor = timestamps.find((ts) => ts > chartCursor + 0.5) ?? timestamps.at(-1);
    }
    drawChart(chartLayout.end, chartSeries);
});

function renderPaperLive() {
    const live = state?.paper_live || {};
    const running = Boolean(live.running);
    const count = Number(live.position_count || 0);
    present("paper-live-state", running ? count + " offen" : "aus", running ? "good" : "muted");
    const cash = live.cash_by_quote || {};
    const equity = Number(live.equity_eur);
    setText("paper-live-note", running
        ? `${Number.isFinite(equity) ? money.format(equity) : "–"} · EUR ${decimal.format(cash.EUR || 0)}`
        : "Bereit");
    // Configured target, audited start capital, cash, inventory and equity are
    // separate figures: a legacy account keeps its real balance.
    const configured = Number(live.configured_capital_eur ?? live.budget_eur);
    const start = Number(live.start_capital_eur);
    const available = Number(live.cash_eur);
    const reserved = Number(live.reserved_cash_eur);
    const positions = Number(live.positions_eur);
    setText("paper-config-capital", Number.isFinite(configured) ? money.format(configured) : "–");
    const reconstructed = live.start_capital_source === "reconstructed";
    setText("paper-start-capital", Number.isFinite(start) ? money.format(start) : "–");
    const startEl = byId("paper-start-capital");
    if (startEl) startEl.title = reconstructed
        ? "Kein gebuchter Einzahlungseintrag; Betrag aus dem eigenen Handelsjournal rekonstruiert."
        : "Gebuchtes Startkapital des Papierkontos.";
    setText("paper-cash", Number.isFinite(available) ? money.format(available) : "–");
    setText("paper-reserved", Number.isFinite(reserved) ? money.format(reserved) : "–");
    setText("paper-positions", Number.isFinite(positions) ? money.format(positions) : "–");
    setText("paper-equity", Number.isFinite(equity) ? money.format(equity) : "–");
    const unpriced = Number(live.unpriced_count || 0);
    setText("paper-equity-note", unpriced > 0
        ? unpriced + " ohne Kurs · zu Einstand"
        : "Vollständig bewertet");
    const closeButton = byId("paper-close-stables");
    if (closeButton) {
        const cashLike = Number(live.cash_like_count || 0);
        closeButton.hidden = cashLike <= 0;
        closeButton.disabled = busy || !connected;
        closeButton.textContent = cashLike
            ? `${cashLike} Stablecoins schließen`
            : "Stablecoins schließen";
    }
}

function renderMicrotrade() {
    // One autonomous policy on the shared paper ledger. Every figure here is
    // game money; order_permission stays false on the server.
    const micro = state?.paper_live?.microtrade || state?.microtrade || {};
    const active = Boolean(micro.active);
    const halted = Boolean(micro.halted);
    const stats = micro.stats || {};
    const day = micro.day || {};
    present("micro-title", active ? (halted ? "gesperrt" : "autonom") : "aus",
        halted ? "bad" : active ? "good" : "muted");
    present("micro-state", active ? (halted ? "gestoppt" : "läuft") : "aus",
        halted ? "bad" : active ? "good" : "muted");
    const realized = Number(stats.realized_eur);
    present("micro-pnl", Number.isFinite(realized) ? signedMoney.format(realized) : "–",
        realized > 0 ? "good" : realized < 0 ? "bad" : "muted");
    const trades = Number(stats.trades || 0);
    const open = Number((micro.counts || {}).open || 0);
    setText("micro-trades", `${trades} / ${open}`);
    setText("micro-winrate", trades
        ? `${percent.format(Number(stats.win_rate || 0))} Treffer · ${signedDecimal.format(Number(stats.expectancy_bps || 0))} bp Erwartung`
        : `${open} offen · keine Abschlüsse`);
    const dayPnl = Number(day.pnl_pct);
    const limit = Number(day.loss_limit_pct);
    setText("micro-day", Number.isFinite(dayPnl)
        ? `${signedDecimal.format(dayPnl)} % / −${decimal.format(Number.isFinite(limit) ? limit : 0)} %`
        : "–");
    const ready = Number((micro.signal_counts || {}).ready || 0);
    const heartbeat = Number(micro.heartbeat_age_s);
    const stale = active && Number.isFinite(heartbeat) && heartbeat > 120;
    const note = stale ? `kein Puls seit ${Math.round(heartbeat)} s`
        : micro.entries_blocked || micro.halt_reason || micro.last_error
        || (ready === 0 ? "sammelt Kurse" : micro.last_tick ? "wartet auf Signal" : "wartet auf Kurse");
    setText("micro-note", note);
    setText("micro-halt", micro.halt_reason || "keiner");
    const button = byId("micro-button");
    if (button) {
        button.disabled = busy || !connected;
        button.textContent = active ? "Mikrohandel stoppen" : "Mikrohandel starten";
    }
    const kill = byId("micro-kill");
    if (kill) kill.disabled = busy || !connected || !active || halted;
    const reset = byId("micro-reset");
    if (reset) reset.disabled = busy || !connected || !halted;
}

window.addEventListener("resize", () => setTicker(tickerSource));

// Version and last tick come from /api/health, the same payload the watchdog
// reads. A stale tick turns red instead of failing silently in a log file.
async function refreshHealth() {
    try {
        const response = await fetch("/api/health", { cache: "no-store" });
        if (!response.ok) return;
        const health = await response.json();
        const build = byId("build-info");
        if (build) build.textContent = `Version ${health.version || "?"}`;
        const tick = byId("tick-info");
        if (tick) {
            const age = Number(health.last_tick_age_s);
            const known = Number.isFinite(age);
            tick.textContent = known ? `Letzter Tick vor ${Math.max(0, Math.round(age))} s` : "Kein Tick";
            tick.classList.toggle("stale", !known || age > 300);
        }
    } catch {
        // The probe is cosmetic; the dashboard keeps its last good values.
    }
}
setInterval(refreshHealth, 30000);
refreshHealth();

byId("run-button").addEventListener("click", () => {
    const current = Boolean(state?.paper_live?.running ?? state?.running);
    act("/api/run", { running: !current }, current ? "Papierhandel pausiert." : "Papierhandel gestartet.");
});
byId("paper-live-button")?.addEventListener("click", () => {
    const action = state?.paper_live?.running ? "stop" : "start";
    act("/api/paper-live", { action },
        action === "start" ? "Spielgeldkonto gestartet." : "Spielgeldkonto angehalten.");
});
byId("micro-button")?.addEventListener("click", () => {
    const active = Boolean((state?.paper_live?.microtrade || state?.microtrade || {}).active);
    act("/api/microtrade", { action: active ? "stop" : "start" },
        active ? "Mikrohandel gestoppt." : "Autonomer Mikrohandel gestartet.");
});
byId("micro-kill")?.addEventListener("click", () => {
    act("/api/microtrade", { action: "kill" },
        "Notaus: Mikrohandel gesperrt, offene Positionen werden geschlossen.");
});
byId("micro-reset")?.addEventListener("click", () => {
    const confirm = window.prompt("Zum Wieder-Scharfschalten exakt MIKRO-NEUSTART eingeben:");
    if (confirm === null) return;
    act("/api/microtrade", { action: "reset", confirm }, "Mikrohandel wieder scharf.");
});
byId("paper-close-stables")?.addEventListener("click", () => {
    act("/api/paper-live", { action: "close-cash-like" },
        "Stablecoin-Positionen wurden als normale Verkäufe gebucht.");
});
byId("autopilot-button").addEventListener("click", () => {
    const suite = state?.strategy?.suite || state?.suite || {};
    if (state?.autopilot?.enabled) {
        act("/api/autopilot", { action: "stop" }, "Autopilot gestoppt.");
        return;
    }
    if (suite.status === "running") {
        act("/api/training/suite", { action: "stop" }, "Trainings-Suite gestoppt.");
        return;
    }
    act("/api/autopilot", { action: "start", scope: "everything", all_models: true,
        continuous: true, wait_for_quotes: false },
        "Autopilot startet Training, Gates und Papiermodus.");
});
byId("swarm-run")?.addEventListener("click", () => {
    const stopping = ["QUEUED", "RUNNING"].includes(state?.swarm?.status);
    const payload = stopping
        ? { action: "cancel" }
        : {
            action: "start",
            candidate_budget: Number(byId("swarm-budget")?.value || 100000),
            ...(byId("swarm-scope")?.value === "core"
                ? { symbols: ["BTCEUR", "ETHEUR", "SOLEUR", "XRPEUR", "LINKEUR"] }
                : {}),
        };
    act("/api/swarm", payload, stopping ? "Schwarm wird angehalten." : "Schwarm eingeplant.");
});
byId("research-button")?.addEventListener("click", () =>
    act("/api/optimize", { scope: byId("research-scope")?.value || "recent" }, "Spielgeld-Selbstoptimierung gestartet."));
byId("ai-button").addEventListener("click", () => act("/api/ai", { analyze: true }, "KI-Analyse angefragt."));
byId("auto-button").addEventListener("click", () => {
    const automatic = !state.ai.automatic;
    act("/api/ai", { automatic }, automatic ? "Automatische KI-Analyse aktiviert." : "Automatische KI-Analyse deaktiviert.");
});

const dashboardModeKey = "spreadwerk.dashboard-mode.v1";
const collapsedPanelsKey = "spreadwerk.collapsed-panels.v1";

function readDashboardMode() {
    try {
        return localStorage.getItem(dashboardModeKey) === "pro" ? "pro" : "calm";
    } catch {
        return "calm";
    }
}

function applyDashboardMode(mode, persist = true) {
    const selected = mode === "pro" ? "pro" : "calm";
    document.body.dataset.dashboardMode = selected;
    for (const button of document.querySelectorAll("button[data-dashboard-mode]")) {
        button.setAttribute("aria-pressed", String(button.dataset.dashboardMode === selected));
    }
    for (const details of document.querySelectorAll("details.account-details, details.system-details")) {
        details.open = selected === "pro";
    }
    if (persist) {
        try {
            localStorage.setItem(dashboardModeKey, selected);
        } catch {
            // The view preference is optional; blocking storage must not block the dashboard.
        }
    }
}

for (const button of document.querySelectorAll("button[data-dashboard-mode]")) {
    button.addEventListener("click", () => applyDashboardMode(button.dataset.dashboardMode));
}

function readCollapsedPanels() {
    try {
        const saved = JSON.parse(localStorage.getItem(collapsedPanelsKey));
        return new Set(Array.isArray(saved) ? saved.filter((item) => typeof item === "string") : []);
    } catch {
        return new Set();
    }
}

function writeCollapsedPanels(panels) {
    try {
        localStorage.setItem(collapsedPanelsKey, JSON.stringify([...panels]));
    } catch {
        // Collapsing is a display preference; storage limits must not block it.
    }
}

function setPanelCollapsed(panel, button, collapsed, saved) {
    panel.classList.toggle("is-collapsed", collapsed);
    button.setAttribute("aria-expanded", String(!collapsed));
    button.querySelector(".panel-toggle-mark").textContent = collapsed ? "+" : "−";
    button.querySelector(".panel-toggle-label").textContent = collapsed ? "Ausklappen" : "Einklappen";
    button.querySelector(".sr-only").textContent = collapsed ? "Details ausklappen" : "Details einklappen";
    if (saved) {
        const key = panel.dataset.collapseKey;
        if (collapsed) saved.add(key);
        else saved.delete(key);
        writeCollapsedPanels(saved);
    }
}

function setupPanelCollapses() {
    const saved = readCollapsedPanels();
    document.querySelectorAll("article.panel").forEach((panel, index) => {
        const head = panel.querySelector(":scope > .panel-head");
        if (!head || head.querySelector(":scope > .panel-toggle")) return;
        const heading = head.querySelector("h2, h3");
        const key = panel.id || heading?.id || "panel-" + index;
        panel.dataset.collapseKey = key;
        panel.classList.add("panel-collapsible");
        const button = node("button", undefined, "panel-toggle");
        button.type = "button";
        button.title = "Details ein- oder ausklappen";
        button.setAttribute("aria-expanded", "true");
        button.append(node("span", "−", "panel-toggle-mark"),
            node("span", "Einklappen", "panel-toggle-label"),
            node("span", "Details ein- oder ausklappen", "sr-only"));
        button.addEventListener("click", () => setPanelCollapsed(
            panel, button, !panel.classList.contains("is-collapsed"), saved));
        head.append(button);
        if (saved.has(key)) setPanelCollapsed(panel, button, true, saved);
    });
}

function updateNav() {
    const section = location.hash || "#overview";
    const target = byId(section.slice(1));
    for (let details = target?.parentElement?.closest("details"); details;
        details = details.parentElement?.closest("details")) details.open = true;
    for (const link of document.querySelectorAll(".header-inner nav a")) {
        if (link.hash === section) link.setAttribute("aria-current", "location");
        else link.removeAttribute("aria-current");
    }
}

window.addEventListener("hashchange", updateNav);
window.addEventListener("pagehide", writeHistory);
window.addEventListener("resize", () => {
    const now = nowSeconds();
    renderChart(now, (state?.quotes || []).filter((quote) => validQuote(quote) && quoteIsFresh(quote, now)));
    if (state?.account) drawEquity(state.account);
});
updateNav();
setupPanelCollapses();
applyDashboardMode(readDashboardMode(), false);
const updateClock = () => setText("clock", clock.format(new Date()));
updateClock();
setInterval(updateClock, 1000);
refresh();
setInterval(refresh, 1000);

const TAB_VIEWS = {
    "#overview": "overview",
    "#markets": "markets",
    "#strategy": "training",
    "#analysis": "lab",
    "#lab": "lab",
    "#qualification": "lab",
    "#capital": "lab",
    "#providers": "lab",
};

function setTabView(name) {
    const workspace = document.querySelector("main.workspace");
    if (workspace) workspace.classList.toggle("dash-mode", name === "overview");
    document.body.classList.toggle("dash-active", name === "overview");
    for (const element of document.querySelectorAll("[data-view]")) {
        element.classList.toggle("view-active", element.dataset.view === name);
    }
    for (const link of document.querySelectorAll("nav a[href^='#']")) {
        const view = TAB_VIEWS[link.getAttribute("href")];
        if (view === name) link.setAttribute("aria-current", "location");
        else link.removeAttribute("aria-current");
    }
}

function revealHash(hash, smooth) {
    const href = TAB_VIEWS[hash] ? hash : "#overview";
    const target = document.getElementById(href.slice(1));
    const view = TAB_VIEWS[href] || (target && target.dataset.view) || "overview";
    setTabView(view);
    requestAnimationFrame(() => {
        if (target) target.scrollIntoView({ behavior: smooth ? "smooth" : "auto", block: "start" });
        else window.scrollTo({ top: 0, behavior: smooth ? "smooth" : "auto" });
    });
}

document.addEventListener("click", (event) => {
    const link = event.target.closest("a[href^='#']");
    if (!link) return;
    const hash = link.getAttribute("href");
    if (!hash || hash === "#") return;
    event.preventDefault();
    if (window.location.hash !== hash) window.history.pushState(null, "", hash);
    revealHash(hash, true);
});

window.addEventListener("popstate", () => revealHash(window.location.hash || "#overview", false));
window.addEventListener("hashchange", () => revealHash(window.location.hash || "#overview", false));
revealHash(window.location.hash || "#overview", false);

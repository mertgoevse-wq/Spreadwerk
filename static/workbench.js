"use strict";

const providerForm = byId("provider-form");
const providerPreset = byId("provider-preset");
const providerSecret = byId("provider-key");
const providerModel = byId("provider-model");
const modelPicker = byId("provider-model-picker");
const catalogue = byId("market-directory");
let providerState = { presets: [], profiles: [] };
let editedProfile = null;
let loadedModels = [];
let catalogueRows = [];
let catalogueFetched = 0;

function choice(label, value) {
    const entry = node("option", label);
    entry.value = value;
    return entry;
}

async function workbenchRequest(path, body) {
    const options = { cache: "no-store", signal: AbortSignal.timeout(28000) };
    if (body !== undefined) Object.assign(options, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Bot-Request": "1" },
        body: JSON.stringify(body),
    });
    const response = await fetch(path, options);
    const result = await response.json();
    if (!response.ok) throw new Error(result.message || "Der lokale Dienst hat die Anfrage abgelehnt.");
    return result;
}

function providerNotice(text, tone = "muted") {
    present("provider-status", text, tone);
}

function selectedPreset() {
    return providerState.presets.find((preset) => preset.id === providerPreset.value) || {};
}

function readProviderForm() {
    const data = {
        preset: providerPreset.value,
        label: byId("provider-name").value.trim(),
        base_url: byId("provider-url").value.trim(),
        model: providerModel.value.trim(),
    };
    if (editedProfile) data.id = editedProfile.id;
    if (providerSecret.value) data.api_key = providerSecret.value.trim();
    return data;
}

function resetKey() {
    providerSecret.value = "";
    providerSecret.type = "password";
    byId("key-reveal").setAttribute("aria-pressed", "false");
    setText("key-reveal", "Anzeigen");
}

function resetProviderForm(profile = null, preferredPreset = null) {
    editedProfile = profile;
    providerPreset.value = profile?.preset || preferredPreset
        || (providerState.presets.some((preset) => preset.id === "groq") ? "groq" : providerState.presets[0]?.id || "");
    byId("provider-name").value = profile?.label || "";
    const preset = selectedPreset();
    const url = byId("provider-url");
    url.value = profile?.base_url || preset.base_url || "";
    url.readOnly = !["custom", "anthropic_custom", "bionic", "ollama", "lmstudio", "omniroute"].includes(preset.id);
    resetKey();
    providerSecret.placeholder = profile?.key_set ? "Schlüssel gespeichert" : preset.key_required ? "Schlüssel eingeben" : "Optional";
    providerModel.value = profile?.model || "";
    providerModel.placeholder = (typeof preset.suggested === "string" && preset.suggested)
        || "Modell-ID eingeben oder auswählen";
    setText("provider-hint", preset.hint || "");
    byId("provider-remove").hidden = !profile;
    byId("provider-free").checked = false;
    loadedModels = [];
    renderModels();
    providerNotice("");
}

function renderModels() {
    const freeOnly = byId("provider-free").checked;
    const models = loadedModels.filter((model) => !freeOnly || model.free === true);
    modelPicker.replaceChildren(...models.map((model) => choice(model.id + (model.free ? " · Gratis" : "")
        + (model.recommended ? " · Empfohlen" : ""), model.id)));
    byId("provider-models").replaceChildren(...models.map((model) => choice(model.id, model.id)));
    byId("model-results").hidden = !loadedModels.length;
    if (models.some((model) => model.id === providerModel.value)) modelPicker.value = providerModel.value;
    if (freeOnly && !models.length) providerNotice("Die API zeichnet in dieser Liste keine Modelle als gratis aus.");
}

function renderProviderList() {
    const list = byId("provider-list");
    const profiles = providerState.profiles || [];
    const items = profiles.map((profile) => {
        const button = node("button", undefined, "provider-item");
        button.type = "button";
        button.setAttribute("aria-pressed", String(editedProfile?.id === profile.id));
        const props = node("span");
        props.append(node("strong", profile.label), node("small", profile.model || "Modell auswählen"));
        button.append(props);
        if (providerState.active === profile.id) button.append(makePill("Aktiv", "good"));
        button.addEventListener("click", () => {
            resetProviderForm(profile);
            renderProviderList();
        });
        return button;
    });
    list.replaceChildren(...(items.length ? items : [node("p", "Noch keine Profile gespeichert.", "status-copy")]));
}

async function loadProviderList(wantedId = null) {
    providerState = await workbenchRequest("/api/providers");
    providerPreset.replaceChildren(...providerState.presets.map((preset) => choice(preset.label, preset.id)));
    const profile = providerState.profiles.find((item) => item.id === (wantedId || providerState.active));
    resetProviderForm(profile);
    renderProviderList();
}

providerPreset.addEventListener("change", () => {
    resetProviderForm(null, providerPreset.value);
    renderProviderList();
});

byId("provider-new").addEventListener("click", () => {
    resetProviderForm();
    renderProviderList();
    providerPreset.focus();
});

byId("key-reveal").addEventListener("click", () => {
    const show = providerSecret.type === "password";
    providerSecret.type = show ? "text" : "password";
    byId("key-reveal").setAttribute("aria-pressed", String(show));
    setText("key-reveal", show ? "Verbergen" : "Anzeigen");
});

modelPicker.addEventListener("change", () => { providerModel.value = modelPicker.value; });
byId("provider-free").addEventListener("change", renderModels);

async function providerAction(button, message, task) {
    if (providerForm.dataset.busy === "true") return;
    providerForm.dataset.busy = "true";
    button.disabled = true;
    providerNotice(message);
    try {
        await task();
    } catch (error) {
        providerNotice(error.message, "bad");
    } finally {
        button.disabled = false;
        providerForm.dataset.busy = "false";
    }
}

byId("provider-fetch").addEventListener("click", (event) => {
    const data = readProviderForm();
    delete data.model;
    delete data.label;
    providerAction(event.currentTarget, "Modellkatalog wird geladen …", async () => {
        const result = await workbenchRequest("/api/providers/models", data);
        loadedModels = Array.isArray(result.models) ? result.models : [];
        renderModels();
        const recommended = loadedModels.find((model) => model.recommended);
        if (recommended && !providerModel.value) {
            providerModel.value = recommended.id;
            modelPicker.value = recommended.id;
        }
        providerNotice(decimal.format(loadedModels.length) + " Modelle vom Anbieter gemeldet.",
            loadedModels.length ? "good" : "muted");
    });
});

providerForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const data = readProviderForm();
    if (!data.model) {
        providerNotice("Wähle ein Modell aus oder gib seine ID ein.", "bad");
        providerModel.focus();
        return;
    }
    data.activate = true;
    providerAction(byId("provider-save"), "Verbindung wird gespeichert …", async () => {
        const result = await workbenchRequest("/api/providers/save", data);
        resetKey();
        await loadProviderList(result.profile?.id);
        providerNotice("Anbieter und Modell sind aktiv.", "good");
        await refresh();
    });
});

byId("provider-remove").addEventListener("click", (event) => {
    if (!editedProfile) return;
    const id = editedProfile.id;
    providerAction(event.currentTarget, "Profil wird entfernt …", async () => {
        await workbenchRequest("/api/providers/remove", { id });
        await loadProviderList();
        providerNotice("Profil entfernt.", "good");
        await refresh();
    });
});

function renderCatalogue() {
    const search = byId("catalog-search").value.trim().toLowerCase();
    const venue = byId("catalog-venue").value;
    const matches = catalogueRows.filter((item) => (!venue || item.venue === venue)
        && (!search || (item.symbol + " " + item.pair).toLowerCase().includes(search)));
    const visible = matches.slice(0, 42);
    setText("catalog-count", matches.length > visible.length
        ? visible.length + " von " + decimal.format(matches.length) + " Treffern. Suche verfeinern."
        : decimal.format(matches.length) + " Treffer");
    byId("catalog-list").replaceChildren(...visible.map((item) => {
        const row = node("li");
        row.append(node("strong", pair(item.symbol)), node("span", venueName(item.venue)));
        row.append(makePill(item.subscribed ? "Kursfeed aktiv" : item.observable ? "Referenzkurs" : "Gelistet",
            item.subscribed ? "good" : "muted"));
        return row;
    }));
}

async function loadCatalogue() {
    if (Date.now() - catalogueFetched < 15000) return;
    catalogueFetched = Date.now();
    try {
        const result = await workbenchRequest("/api/catalog");
        catalogueRows = Array.isArray(result) ? result : [];
        const venue = byId("catalog-venue");
        const current = venue.value;
        const venues = [...new Set(catalogueRows.map((row) => row.venue))].sort();
        venue.replaceChildren(choice("Alle Börsen", ""), ...venues.map((label) => choice(venueName(label), label)));
        if (venues.includes(current)) venue.value = current;
        renderCatalogue();
    } catch (error) {
        setText("catalog-count", error.message);
    }
}

catalogue.addEventListener("toggle", () => { if (catalogue.open) loadCatalogue(); });
byId("catalog-search").addEventListener("input", renderCatalogue);
byId("catalog-venue").addEventListener("change", renderCatalogue);
byId("optimizer-stop").addEventListener("click", () =>
    act("/api/optimize", { enabled: false }, "Zeitplan für künftige Auswertungen ausgeschaltet."));
byId("research-cancel").addEventListener("click", () =>
    act("/api/research/cancel", {}, "Der Lauf wird abgebrochen und räumt seine Dateien auf."));
byId("strategy-run")?.addEventListener("click", () =>
    act("/api/strategy", {}, "Modellprüfung gestartet."));
byId("sentiment-form")?.addEventListener("submit", (event) => {
    event.preventDefault();
    const text = byId("sentiment-text").value.trim();
    if (text) act("/api/sentiment", {text}, "FinBERT wertet die Nachricht lokal aus.");
});

function showStrategy(work) {
    const button = byId("strategy-run");
    if (!button) return;
    const history = work.history || {};
    const live = work.live || {};
    const sentiment = work.sentiment || {};
    const report = history.report;
    button.disabled = !connected || busy || history.status === "running";
    const status = history.status === "running" ? "LightGBM prüft historische Zeitfenster."
        : history.status === "error" ? history.message
        : report?.qualified ? "Historischer Filter bestanden · Forschungsmodell"
        : report ? "Historische Prüfung abgeschlossen · keine Freigabe"
        : "Walk-Forward-Prüfung für BTC/EUR und ETH/EUR.";
    setText("strategy-status", status);
    const statusLabels = {waiting: "Wartet auf aktuelle Bücher", collecting: "Sammelt validierte Sekunden",
        hold_only: "Trainiert · nur HOLD-Labels", shadow: "Aktiv im Schattenmodus",
        error: "Modellprozess beendet", idle: "Noch nicht gestartet"};
    const summary = {
        "Live-Modell": statusLabels[live.status] || "Wartet",
        "Beobachtete Sekunden": formatNumber(live.samples, decimal),
        "Verzögert beschriftete Beispiele": formatNumber(live.labeled, decimal),
        "Live-Signal": live.action || "–",
        "Median der Modellinferenz": Number.isFinite(live.latency_ms) ? decimal.format(live.latency_ms) + " ms" : "–",
    };
    byId("strategy-summary").replaceChildren(...Object.entries(summary).flatMap(
        ([heading, value]) => [node("dt", heading), node("dd", value)]));
    const results = (report?.markets || []).map((market) => {
        const row = node("div", undefined, "strategy-result");
        const test = market.folds.at(-1);
        const base = test.results[0];
        row.append(node("strong", market.symbol + " · jüngstes von " + market.folds.length + " Prüffenstern"),
            node("span", ["Modell " + formatNumber(base.strategy.ending_eur, money),
                "Passiv " + formatNumber(base.passive.ending_eur, money),
                "20/80 " + formatNumber(base.fixed_trend?.ending_eur, money),
                "EUR-Cash 25 €"].join(" · "), "status-copy"));
        return row;
    });
    byId("strategy-results").replaceChildren(...results);
    const sentimentStatus = byId("sentiment-status");
    if (sentimentStatus) {
        const labels = {negative: "Negativ", positive: "Positiv", neutral: "Neutral"};
        sentimentStatus.textContent = sentiment.status === "running" ? "FinBERT analysiert auf der CPU."
            : sentiment.status === "error" ? sentiment.message
            : sentiment.status === "complete" ? [
                labels[sentiment.label] || sentiment.label,
                formatNumber(sentiment.confidence, percent) + " Konfidenz",
            ].join(" · ") : "Englische Finanztexte, lokal ausgewertet.";
    }
}
byId("qualification-run").addEventListener("click", () => {
    const running = !state.qualification.running;
    act("/api/qualification", {running}, running ? "Live-Prüfkonto gestartet." : "Live-Prüfkonto pausiert.");
});

function showQualification(candidate) {
    const button = byId("qualification-run");
    button.disabled = !candidate.plan || !connected || busy || Boolean(candidate.error);
    button.textContent = candidate.running ? "Prüfung pausieren" : "Prüfung starten";
    setText("qualification-status", candidate.error || (candidate.running
        ? (candidate.aligned ? "Prüfung läuft · beide Orderbücher zeitnah" : "Prüfung läuft · wartet auf zeitnahe Orderbücher")
        : "Prüfung pausiert"));
    const stats = candidate.stats || {};
    const account = candidate.account || {};
    const lines = {
        "Zeitnahe Kurspaare": formatNumber(stats.aligned_frames, decimal),
        "Positive Kursabstände nach Kosten": formatNumber(Object.values(stats.positive_frames || {})
            .reduce((sum, count) => sum + count, 0), decimal),
        "Mit Kontobestand und Puffer zulässig": formatNumber(Object.values(stats.eligible_frames || {})
            .reduce((sum, count) => sum + count, 0), decimal),
        "Simulierte Arbitragen": formatNumber(account.trade_count, decimal),
        "Abgeschlossene Umläufe": formatNumber(stats.closed_cycles, decimal),
        "Netto aus abgeschlossenen Umläufen": formatNumber(stats.closed_cycle_net_eur, preciseMoney),
        "Kontowert": formatNumber(account.equity_eur, money),
        "Gegenüber passivem Halten": formatNumber(candidate.advantage_eur, preciseMoney),
    };
    for (const [direction, value] of Object.entries(stats.best_net_bps || {})) {
        lines["Bester Abstand " + direction] = formatNumber(value, signedDecimal) + " Bp.";
    }
    byId("qualification-stats").replaceChildren(...Object.entries(lines).flatMap(
        ([key, value]) => [node("dt", key), node("dd", value)]));
    const balances = (account.balances || []).map((row) => row.venue + " "
        + formatNumber(row.cash_eur, money) + " · " + formatNumber(row.assets?.BTC || 0, units) + " BTC");
    setText("qualification-inventory", balances.join(" / "));
}

function showTraining(research, optimizer) {
    const progress = research.progress;
    const cleanup = research.cleanup || progress?.cleanup || research.startup_cleanup || research.report?.cleanup;
    byId("training-progress").hidden = !progress;
    if (progress) {
        const phases = {
            discovering: "Archive werden ermittelt", training: "Kalibrierung",
            holdout: "Getrennter Prüflauf", complete: "Auswertung abgeschlossen",
            cancelled: "Auswertung beendet", failed: "Auswertung fehlgeschlagen",
        };
        setText("training-phase", phases[progress.phase] || "Auswertung läuft");
        const meter = byId("training-meter");
        if (Number.isFinite(progress.percent)) {
            meter.value = progress.percent;
            setText("training-percent", decimal.format(progress.percent) + " %");
        } else {
            meter.removeAttribute("value");
            setText("training-percent", "");
        }
        const jobs = Number.isFinite(progress.total)
            ? decimal.format(progress.completed || 0) + " / " + decimal.format(progress.total) + " Markt-Tage" : "";
        const data = Number.isFinite(progress.processed_updates)
            ? decimal.format(progress.processed_updates) + " Kursupdates · "
                + decimal.format(progress.processed_rows || 0) + " Marktsekunden" : "";
        setText("training-counts", [jobs, data, progress.current_market].filter(Boolean).join(" · "));
        const range = progress.from_date ? "Archivzeitraum " + progress.from_date + " bis " + progress.to_date : "";
        const pending = progress.pending_from ? "Ausstehend " + progress.pending_from + " bis " + progress.pending_to : "";
        setText("training-range", [range, pending].filter(Boolean).join(" · "));
    }
    const audit = byId("training-cleanup");
    audit.hidden = !cleanup;
    if (cleanup) {
        audit.dataset.tone = cleanup.verified ? "good" : "bad";
        audit.textContent = cleanup.verified
            ? "Temporäre Rohdateien geprüft · " + decimal.format((cleanup.deleted || 0) + (cleanup.recovered || 0)) + " gelöscht · "
                + decimal.format(cleanup.remaining || 0) + " verblieben"
            : "Die Löschung der temporären Rohdateien konnte nicht vollständig bestätigt werden.";
    }
    byId("optimizer-stop").hidden = !optimizer.enabled;
    byId("research-cancel").hidden = research.status !== "running";
    byId("research-download").hidden = !research.report?.timestamp;
    setText("optimizer-status", optimizer.enabled
        ? "Zeitplan aktiv · Neue Monatsarchive werden bei laufendem Programm geprüft." : "");
}

function showExtraMarkets(state) {
    const counts = Object.values(state.coverage || {});
    const listed = counts.reduce((sum, row) => sum + (row.listed || 0), 0);
    const fresh = counts.reduce((sum, row) => sum + (row.fresh || 0), 0);
    if (listed) setText("catalog-summary", decimal.format(listed) + " Notierungen · "
        + decimal.format(fresh) + " frische Orderbücher");
    if (catalogue.open) loadCatalogue();
    if (!byId("observation-panel").open) return;
    const rows = (state.observations || []).map((item) => {
        const row = node("tr");
        row.append(cell(pair(item.symbol)), cell(venueName(item.buy) + " → " + venueName(item.sell)),
            cell(formatNumber(item.gross_bps / 10000, percent)),
            cell(item.net_bps === null ? "Gebühr offen" : formatNumber(item.net_bps / 10000, percent)));
        return row;
    });
    byId("observations").replaceChildren(...(rows.length ? rows : [emptyRow(4, "Keine positiven Brutto-Abstände mit zeitnahen Kursen.")]));
}

window.addEventListener("spreadwerk:state", (event) => {
    const current = event.detail;
    showTraining(current.research || {}, current.optimizer || {});
    showQualification(current.qualification || {});
    showStrategy(current.strategy || {});
    showExtraMarkets(current);
    const ai = current.ai || {};
    const labels = { PAUSE: "Pause", HOLD: "Abwarten", BUY_SELL: "Kauf und Verkauf" };
    const line = byId("ai-decision");
    line.hidden = !ai.action;
    line.textContent = [labels[ai.action], Array.isArray(ai.route) ? ai.route.join(" · ") : "",
        Number.isFinite(ai.latency_ms) ? decimal.format(ai.latency_ms) + " ms" : ""].filter(Boolean).join(" · ");
});

loadProviderList().catch((error) => providerNotice(error.message, "bad"));

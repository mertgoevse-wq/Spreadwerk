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
    url.readOnly = !["custom", "anthropic_custom", "bionic", "ollama", "lmstudio", "omniroute", "openclaw"].includes(preset.id);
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
    act("/api/strategy", {
        scope: byId("strategy-scope")?.value || "all_markets",
        all_models: true,
    }, "Einklick-Training für alle KI-Modelle gestartet."));
byId("sentiment-form")?.addEventListener("submit", (event) => {
    event.preventDefault();
    const text = byId("sentiment-text").value.trim();
    if (text) act("/api/sentiment", {text}, "FinBERT wertet die Nachricht lokal aus.");
});

function updateModelCard(modelKey, pillId, metricId, subId, { label, tone = "muted", metric, sub }) {
    const card = document.querySelector(`#strategy-models-grid .ml-card[data-model="${modelKey}"]`);
    if (card) card.dataset.tone = tone;
    const pill = byId(pillId);
    if (pill) {
        if (pill.textContent !== label) pill.textContent = label;
        pill.dataset.tone = tone;
    }
    const metricEl = byId(metricId);
    if (metricEl && metric !== undefined && metricEl.textContent !== metric) metricEl.textContent = metric;
    const subEl = byId(subId);
    if (subEl && sub !== undefined && subEl.textContent !== sub) subEl.textContent = sub;
}

function makeStrategyRow(title, badgeText, badgeTone, metricsText) {
    const row = node("div", undefined, "strategy-result");
    row.dataset.tone = badgeTone;
    const main = node("div", undefined, "strategy-result-main");
    main.append(node("strong", title), node("span", metricsText, "strategy-result-metrics"));
    row.append(main, makePill(badgeText, badgeTone));
    return row;
}

function showStrategy(work) {
    const button = byId("strategy-run");
    if (!button) return;
    const history = work?.history || {};
    const live = work?.live || {};
    const sentiment = work?.sentiment || {};
    const report = history.report;
    const deep = report?.deep_models || history.experimental;
    const obReport = history.orderbook || report?.orderbook;
    const isRunning = history.status === "running";

    button.disabled = !connected || busy || isRunning;
    const scopeSelect = byId("strategy-scope");
    if (scopeSelect) scopeSelect.disabled = !connected || busy || isRunning;

    const status = isRunning
        ? (history.message || "Einklick-Training für alle KI-Modelle läuft …")
        : history.status === "error"
            ? (history.message || "Trainingslauf fehlgeschlagen.")
            : report?.qualified
                ? "Historischer Filter bestanden · Forschungsmodell"
                : report
                    ? "Multi-Markt-Training abgeschlossen (" + decimal.format((report.markets || []).length) + " Märkte) · keine Freigabe"
                    : "Walk-Forward-Prüfung über historische Kurse und Echtzeit-Orderbücher.";
    setText("strategy-status", status);

    const progress = history.progress;
    const progressBox = byId("strategy-progress");
    if (progressBox) {
        progressBox.hidden = !isRunning;
        if (isRunning) {
            const phases = {
                discovering: "Märkte & Börsen werden ermittelt",
                fetching: "Historische Marktdaten werden geladen",
                lightgbm: "LightGBM Walk-Forward-Training",
                lstm: "PyTorch LSTM Zeitreihen-Training",
                ppo: "FinRL / PPO Reinforcement Learning",
                orderbook: "Tardis 1m-Orderbuch-Auswertung",
                cleanup: "Rohdaten-Bereinigung & Verifizierung",
                complete: "KI-Training abgeschlossen",
                error: "Training fehlgeschlagen",
            };
            const phaseEl = byId("strategy-phase");
            const phaseText = phases[progress?.phase] || progress?.phase || "KI-Modelle werden trainiert";
            if (phaseEl && phaseEl.textContent !== phaseText) phaseEl.textContent = phaseText;

            const meter = byId("strategy-meter");
            const percentEl = byId("strategy-percent");
            if (meter) {
                if (Number.isFinite(progress?.percent)) {
                    meter.value = progress.percent;
                    if (percentEl) percentEl.textContent = decimal.format(progress.percent) + " %";
                } else {
                    meter.removeAttribute("value");
                    if (percentEl) percentEl.textContent = "";
                }
            }
            const stepText = Number.isFinite(progress?.total) && progress.total > 0
                ? decimal.format(progress.completed || 0) + " / " + decimal.format(progress.total) + " Schritte"
                : "";
            const detailText = [stepText, progress?.current_market, progress?.detail || progress?.message]
                .filter(Boolean).join(" · ") || history.message || "Temporäre Rohdaten werden laufend im Staging-Ordner bereinigt.";
            const detailEl = byId("strategy-progress-detail");
            if (detailEl && detailEl.textContent !== detailText) detailEl.textContent = detailText;
        }
    }

    const cleanup = history.cleanup || report?.cleanup;
    const cleanupEl = byId("strategy-cleanup");
    if (cleanupEl) {
        cleanupEl.hidden = !cleanup;
        if (cleanup) {
            const verifiedClean = cleanup.verified === true && (cleanup.remaining ?? 0) === 0;
            cleanupEl.dataset.tone = verifiedClean ? "good" : "bad";
            const parts = [
                "Rohdaten-Löschprüfung",
                "Erstellt: " + decimal.format(cleanup.created || 0),
                "Gelöscht: " + decimal.format((cleanup.deleted || 0) + (cleanup.recovered || 0)),
                "Verblieben: " + decimal.format(cleanup.remaining || 0),
                "Verifiziert: " + (verifiedClean ? "Ja" : "Nein"),
            ];
            if (Number.isFinite(cleanup.artifact_gc_deleted) && cleanup.artifact_gc_deleted > 0) {
                parts.push("Veraltete Artefakte entfernt: " + decimal.format(cleanup.artifact_gc_deleted));
            }
            cleanupEl.textContent = parts.join(" · ");
        }
    }

    const statusLabels = {
        waiting: "Wartet auf aktuelle Bücher",
        collecting: "Sammelt validierte Sekunden",
        hold_only: "Trainiert · nur HOLD-Labels",
        shadow: "Aktiv im Schattenmodus",
        error: "Modellprozess beendet",
        idle: "Noch nicht gestartet",
    };
    const scopeLabels = {
        all_markets: "Alle Krypto-Märkte",
        core: "Kernmärkte",
        orderbook: "Inkl. Tardis 1m-Orderbuch",
    };

    // 1. LightGBM Card
    if (isRunning) {
        updateModelCard("lightgbm", "ml-lgbm-pill", "ml-lgbm-metric", "ml-lgbm-sub", {
            label: "Trainiert",
            tone: "warn",
            metric: progress?.current_market ? "Aktuell: " + progress.current_market : "Walk-Forward-Training läuft …",
            sub: "3 chronologische Prüffenster · Basis- & Stresskosten",
        });
    } else if (report?.markets?.length) {
        const lgbmRows = report.markets.map((market) => {
            const fold = market.folds?.at(-1);
            const base = fold?.results?.find((item) => item.case === "base") || fold?.results?.[0];
            return { symbol: market.symbol, ending: base?.strategy?.ending_eur };
        }).filter((entry) => Number.isFinite(entry.ending));
        const bestLgbm = [...lgbmRows].sort((a, b) => b.ending - a.ending)[0];
        const lgbmTone = report.qualified ? "good" : bestLgbm && bestLgbm.ending > 25 ? "warn" : "muted";
        updateModelCard("lightgbm", "ml-lgbm-pill", "ml-lgbm-metric", "ml-lgbm-sub", {
            label: report.qualified ? "Qualifiziert" : "Geprüft",
            tone: lgbmTone,
            metric: decimal.format(report.markets.length) + " Märkte"
                + (bestLgbm ? " · Bestwert " + pair(bestLgbm.symbol) + " " + formatNumber(bestLgbm.ending, money) : ""),
            sub: [
                Array.isArray(report.venues_covered) && report.venues_covered.length ? report.venues_covered.join(", ") : null,
                scopeLabels[report.scope] || report.scope || null,
                "3 Prüffenster",
            ].filter(Boolean).join(" · "),
        });
    } else {
        updateModelCard("lightgbm", "ml-lgbm-pill", "ml-lgbm-metric", "ml-lgbm-sub", {
            label: "Bereit",
            tone: "muted",
            metric: "Noch kein Multi-Markt-Lauf gestartet.",
            sub: "3 chronologische Prüffenster · Basis- & Stresskosten",
        });
    }

    // 2. PyTorch LSTM + scikit-learn Card
    if (isRunning && progress?.phase === "lstm") {
        updateModelCard("lstm", "ml-lstm-pill", "ml-lstm-metric", "ml-lstm-sub", {
            label: "Trainiert",
            tone: "warn",
            metric: "Trainiert PyTorch-LSTM auf CPU …",
            sub: "StandardScaler · 12-Balken-Fenster",
        });
    } else if (deep?.lstm) {
        const base = deep.lstm.base || {};
        const stress = deep.lstm.stress || {};
        const tone = base.ending_eur > 25 && !base.drawdown_locked ? "good" : "warn";
        updateModelCard("lstm", "ml-lstm-pill", "ml-lstm-metric", "ml-lstm-sub", {
            label: base.ending_eur > 25 ? "Über 25 €" : "Geprüft",
            tone,
            metric: pair(deep.market || "BTCEUR") + ": " + formatNumber(base.ending_eur, money)
                + (Number.isFinite(base.return_pct) ? " (" + signedDecimal.format(base.return_pct) + " %)" : ""),
            sub: [
                Number.isFinite(stress.ending_eur) ? "Stress " + formatNumber(stress.ending_eur, money) : null,
                (deep.lstm.epochs || 5) + " Epochen",
                Number.isFinite(base.max_drawdown_pct) ? "DD " + decimal.format(base.max_drawdown_pct) + " %" : null,
            ].filter(Boolean).join(" · "),
        });
    } else if (deep?.lstm_error) {
        updateModelCard("lstm", "ml-lstm-pill", "ml-lstm-metric", "ml-lstm-sub", {
            label: "Hinweis",
            tone: "warn",
            metric: deep.lstm_error,
            sub: "PyTorch LSTM + scikit-learn",
        });
    } else {
        updateModelCard("lstm", "ml-lstm-pill", "ml-lstm-metric", "ml-lstm-sub", {
            label: "Bereit",
            tone: "muted",
            metric: "Wird beim Einklick-Training mitgeprüft.",
            sub: "Chronologisches Prüffenster auf CPU",
        });
    }

    // 3. FinRL / PPO Card
    if (isRunning && progress?.phase === "ppo") {
        updateModelCard("ppo", "ml-ppo-pill", "ml-ppo-metric", "ml-ppo-sub", {
            label: "Trainiert",
            tone: "warn",
            metric: "Trainiert FinRL / PPO-Agent …",
            sub: "Gymnasium 25 €-Simulator auf CPU",
        });
    } else if (deep?.ppo) {
        const base = deep.ppo.base || {};
        const stress = deep.ppo.same_actions_stress || deep.ppo.stress || {};
        const tone = base.ending_eur > 25 && !base.drawdown_locked ? "good" : "warn";
        updateModelCard("ppo", "ml-ppo-pill", "ml-ppo-metric", "ml-ppo-sub", {
            label: base.ending_eur > 25 ? "Über 25 €" : "Geprüft",
            tone,
            metric: pair(deep.market || "BTCEUR") + ": " + formatNumber(base.ending_eur, money)
                + (Number.isFinite(base.return_pct) ? " (" + signedDecimal.format(base.return_pct) + " %)" : ""),
            sub: [
                deep.ppo.engine || "FinRL / PPO",
                Number.isFinite(stress.ending_eur) ? "Stress " + formatNumber(stress.ending_eur, money) : null,
                decimal.format(deep.ppo.training_steps || 4096) + " Schritte",
            ].filter(Boolean).join(" · "),
        });
    } else if (deep?.ppo_error) {
        updateModelCard("ppo", "ml-ppo-pill", "ml-ppo-metric", "ml-ppo-sub", {
            label: "Hinweis",
            tone: "warn",
            metric: deep.ppo_error,
            sub: "FinRL / Stable-Baselines3 PPO",
        });
    } else {
        updateModelCard("ppo", "ml-ppo-pill", "ml-ppo-metric", "ml-ppo-sub", {
            label: "Bereit",
            tone: "muted",
            metric: "Wird beim Einklick-Training mitgeprüft.",
            sub: "FinRL DRLAgent / Stable-Baselines3 auf 25 €-Simulator",
        });
    }

    // 4. Orderbook microstructure (Tardis 1m & 1s shadow) Card
    const obMarket = obReport?.markets?.[0];
    const obFold = obMarket?.folds?.at(-1);
    const obBase = obFold?.results?.find((item) => item.case === "base") || obFold?.results?.[0];
    const obEnd = obBase?.strategy?.ending_eur;
    const liveLabel = statusLabels[live.status] || "Wartet";
    const obTone = live.status === "shadow" ? "good"
        : live.status === "error" ? "bad"
        : (live.samples > 0 || Number.isFinite(obEnd)) ? "warn" : "muted";
    const obPill = live.status === "shadow" ? "Live-Schatten"
        : live.status === "collecting" ? "Sammelt 1s"
        : live.status === "hold_only" ? "1s HOLD-Only"
        : Number.isFinite(obEnd) ? "1m Geprüft"
        : obReport?.status === "error" || obReport?.status === "unavailable" ? "1m Offline"
        : liveLabel;
    updateModelCard("orderbook", "ml-ob-pill", "ml-ob-metric", "ml-ob-sub", {
        label: obPill,
        tone: obTone,
        metric: [
            Number.isFinite(live.samples) ? "1s: " + decimal.format(live.samples) + " s (" + (live.action || "HOLD") + ")" : "1s: " + liveLabel,
            Number.isFinite(obEnd) ? "1m: " + formatNumber(obEnd, money)
                : (obReport?.status === "error" || obReport?.status === "unavailable" || obReport?.error) ? "1m: Archiv nicht erreichbar" : null,
        ].filter(Boolean).join(" · "),
        sub: [
            Number.isFinite(live.labeled) ? decimal.format(live.labeled) + " Labels" : null,
            Number.isFinite(live.multi_venue_quotes) ? decimal.format(live.multi_venue_quotes) + " Multi-Börsen-Quotes" : null,
            Number.isFinite(obReport?.coverage?.valid_quote_updates) ? decimal.format(obReport.coverage.valid_quote_updates) + " Tardis-Quotes" : null,
        ].filter(Boolean).join(" · ") || "Schattenmodus · keine automatische Order",
    });

    // 5. FinBERT Card
    const sentLabels = { negative: "Negativ", positive: "Positiv", neutral: "Neutral" };
    if (sentiment.status === "running") {
        updateModelCard("finbert", "ml-finbert-pill", "ml-finbert-metric", "ml-finbert-sub", {
            label: "Analysiert",
            tone: "warn",
            metric: "FinBERT analysiert auf der CPU …",
            sub: "ProsusAI/finbert · CPU-Inferenz",
        });
    } else if (sentiment.status === "error") {
        updateModelCard("finbert", "ml-finbert-pill", "ml-finbert-metric", "ml-finbert-sub", {
            label: "Fehler",
            tone: "bad",
            metric: sentiment.message || "FinBERT fehlgeschlagen.",
            sub: "Details in data/models/finbert.log",
        });
    } else if (sentiment.status === "complete") {
        const sentTone = sentiment.label === "positive" ? "good" : sentiment.label === "negative" ? "bad" : "muted";
        updateModelCard("finbert", "ml-finbert-pill", "ml-finbert-metric", "ml-finbert-sub", {
            label: sentLabels[sentiment.label] || sentiment.label || "Fertig",
            tone: sentTone,
            metric: "Konfidenz " + formatNumber(sentiment.confidence, percent)
                + " · Score " + formatNumber(sentiment.score, signedDecimal),
            sub: [
                Number.isFinite(sentiment.elapsed_ms) ? "CPU " + decimal.format(sentiment.elapsed_ms) + " ms" : null,
                "ProsusAI/finbert",
            ].filter(Boolean).join(" · "),
        });
    } else {
        updateModelCard("finbert", "ml-finbert-pill", "ml-finbert-metric", "ml-finbert-sub", {
            label: "Bereit",
            tone: "muted",
            metric: "Lokal auf der CPU bereit für Schlagzeilen.",
            sub: "Zeitgestempeltes Fine-Tuning & 1h-Halbwertszeit",
        });
    }

    const summary = {
        "Live-Modell": liveLabel,
        "Beobachtete Sekunden": formatNumber(live.samples, decimal),
        "Verzögert beschriftete Beispiele": formatNumber(live.labeled, decimal),
        "Live-Signal": live.action || "–",
        "Median der Modellinferenz": Number.isFinite(live.latency_ms) ? decimal.format(live.latency_ms) + " ms" : "–",
    };
    if (Number.isFinite(live.multi_venue_quotes)) {
        summary["Live Multi-Börsen-Quotes"] = formatNumber(live.multi_venue_quotes, decimal);
    }
    if (report) {
        summary["Geprüfte Märkte"] = decimal.format((report.markets || []).length);
        if (Array.isArray(report.venues_covered) && report.venues_covered.length) {
            summary["Börsenabdeckung"] = report.venues_covered.join(", ");
        }
        if (report.scope) summary["Trainingsumfang"] = scopeLabels[report.scope] || report.scope;
        if (report.ts) summary["Letzter Trainingslauf"] = new Date(report.ts).toLocaleString("de-DE");
    }
    byId("strategy-summary").replaceChildren(...Object.entries(summary).flatMap(
        ([heading, value]) => [node("dt", heading), node("dd", value)]));

    const results = (report?.markets || []).map((market) => {
        const test = market.folds?.at(-1) || {};
        const base = test.results?.find((item) => item.case === "base") || test.results?.[0];
        const stress = test.results?.find((item) => item.case === "stress") || test.results?.[1];
        const stratEnd = base?.strategy?.ending_eur;
        const tone = market.qualified ? "good"
            : Number.isFinite(stratEnd) && stratEnd > 25 ? "warn" : "muted";
        const badge = market.qualified ? "Bestanden"
            : base?.strategy?.drawdown_locked ? "DD-Stop"
            : Number.isFinite(stratEnd) && stratEnd > 25 ? "> 25 €" : "Unter 25 €";
        const rt = report?.realtime_context?.[market.symbol] || market.realtime_context;
        const metrics = [
            "LightGBM " + formatNumber(stratEnd, money),
            stress ? "Stress " + formatNumber(stress.strategy?.ending_eur, money) : null,
            "Passiv " + formatNumber(base?.passive?.ending_eur, money),
            "20/80 " + formatNumber(base?.fixed_trend?.ending_eur, money),
            "EUR-Cash 25 €",
            Number.isFinite(rt?.spread_bps) ? "Live-Spread " + decimal.format(rt.spread_bps) + " Bp." : null,
        ].filter(Boolean).join(" · ");
        return makeStrategyRow(
            pair(market.symbol) + " · jüngstes von " + (market.folds?.length || 0) + " Prüffenstern",
            badge,
            tone,
            metrics,
        );
    });

    if (deep?.lstm) {
        const base = deep.lstm.base || {};
        const stress = deep.lstm.stress || {};
        const baseline = deep.baseline || {};
        const tone = base.ending_eur > 25 && !base.drawdown_locked ? "good" : "warn";
        results.push(makeStrategyRow(
            "PyTorch LSTM + scikit-learn · " + pair(deep.market || "BTCEUR"),
            base.ending_eur > 25 ? "> 25 €" : "Forschung",
            tone,
            [
                "LSTM " + formatNumber(base.ending_eur, money),
                Number.isFinite(stress.ending_eur) ? "Stress " + formatNumber(stress.ending_eur, money) : null,
                Number.isFinite(baseline.passive?.ending_eur) ? "Passiv " + formatNumber(baseline.passive.ending_eur, money) : null,
                Number.isFinite(baseline.fixed_trend?.ending_eur) ? "20/80 " + formatNumber(baseline.fixed_trend.ending_eur, money) : null,
                "EUR-Cash 25 €",
            ].filter(Boolean).join(" · "),
        ));
    }

    if (deep?.ppo) {
        const base = deep.ppo.base || {};
        const stress = deep.ppo.same_actions_stress || deep.ppo.stress || {};
        const baseline = deep.baseline || {};
        const tone = base.ending_eur > 25 && !base.drawdown_locked ? "good" : "warn";
        results.push(makeStrategyRow(
            (deep.ppo.engine || "FinRL / PPO") + " · " + pair(deep.market || "BTCEUR"),
            base.ending_eur > 25 ? "> 25 €" : "Forschung",
            tone,
            [
                "PPO " + formatNumber(base.ending_eur, money),
                Number.isFinite(stress.ending_eur) ? "Stress " + formatNumber(stress.ending_eur, money) : null,
                Number.isFinite(baseline.passive?.ending_eur) ? "Passiv " + formatNumber(baseline.passive.ending_eur, money) : null,
                Number.isFinite(baseline.fixed_trend?.ending_eur) ? "20/80 " + formatNumber(baseline.fixed_trend.ending_eur, money) : null,
                "EUR-Cash 25 €",
            ].filter(Boolean).join(" · "),
        ));
    }

    if (obMarket) {
        const fold = obMarket.folds?.at(-1);
        const base = fold?.results?.find((item) => item.case === "base") || fold?.results?.[0];
        const stress = fold?.results?.find((item) => item.case === "stress") || fold?.results?.[1];
        const obTone = obMarket.qualified ? "good" : base?.strategy?.ending_eur > 25 ? "warn" : "muted";
        results.push(makeStrategyRow(
            "Orderbuch 1m (Tardis) · " + pair(obMarket.symbol),
            obMarket.qualified ? "Bestanden" : "1m Forschung",
            obTone,
            [
                "Modell " + formatNumber(base?.strategy?.ending_eur, money),
                stress ? "Stress " + formatNumber(stress.strategy?.ending_eur, money) : null,
                "Passiv " + formatNumber(base?.passive?.ending_eur, money),
                "20/80 " + formatNumber(base?.fixed_trend?.ending_eur, money),
                "EUR-Cash 25 €",
            ].filter(Boolean).join(" · "),
        ));
    }

    byId("strategy-results").replaceChildren(...results);

    const sentimentStatus = byId("sentiment-status");
    if (sentimentStatus) {
        sentimentStatus.textContent = sentiment.status === "running" ? "FinBERT analysiert auf der CPU."
            : sentiment.status === "error" ? sentiment.message
            : sentiment.status === "complete" ? [
                sentLabels[sentiment.label] || sentiment.label,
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
    const hurdleBps = candidate.cycle_hurdle_bps ?? stats.cycle_hurdle_bps;
    if (Number.isFinite(hurdleBps)) {
        lines["Zyklus-Kostenschwelle"] = decimal.format(hurdleBps) + " Bp.";
    }
    const maxDrawdownEur = candidate.max_drawdown_eur ?? account.max_drawdown_eur;
    if (Number.isFinite(maxDrawdownEur)) {
        lines["Max. Drawdown"] = formatNumber(maxDrawdownEur, preciseMoney);
    }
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

const apiOrigin = byId("agent-api-origin");
if (apiOrigin && /^https?:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/i.test(window.location.origin || "")) {
    apiOrigin.textContent = window.location.origin;
}

loadProviderList().catch((error) => providerNotice(error.message, "bad"));

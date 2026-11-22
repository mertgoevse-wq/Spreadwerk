"use strict";

const providerForm = byId("provider-form");
const providerPreset = byId("provider-preset");
const providerSecret = byId("provider-key");
const providerModel = byId("provider-model");
const modelPicker = byId("provider-model-picker");
const catalogue = byId("market-directory");
let providerState = { presets: [], profiles: [], roles: {} };
let editedProfile = null;
let loadedModels = [];
let catalogueRows = [];
let catalogueFetched = 0;
let allocationFormDirty = false;
const editableUrlPresets = new Set([
    "freellmapi",
    "omniroute",
    "bionic",
    "ollama",
    "lmstudio",
    "openclaw",
    "respan",
    "custom",
    "anthropic_custom",
]);
const roleTagLabels = {
    fast_decision: "Live-Entscheider",
    trainer: "KI-Trainer",
    analyst: "Analyst",
};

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

function profileRoles(profile) {
    if (!profile) return [];
    if (Array.isArray(profile.roles)) return profile.roles;
    const roles = providerState.roles || {};
    return Object.entries(roles)
        .filter(([, profileId]) => profileId === profile.id)
        .map(([role]) => role);
}

function readProviderForm() {
    const data = {
        preset: providerPreset.value,
        label: byId("provider-name").value.trim(),
        base_url: byId("provider-url").value.trim(),
        model: providerModel.value.trim(),
    };
    const role = byId("provider-role")?.value;
    if (role) data.role = role;
    if (editedProfile) data.id = editedProfile.id;
    if (providerSecret.value) data.api_key = providerSecret.value.trim();
    return data;
}

function resetKey() {
    providerSecret.value = "";
    providerSecret.type = "text";
    const reveal = byId("key-reveal");
    if (reveal) {
        reveal.setAttribute("aria-pressed", "true");
        reveal.textContent = "Verbergen";
    }
}

function resetProviderForm(profile = null, preferredPreset = null) {
    editedProfile = profile;
    providerPreset.value = profile?.preset || preferredPreset
        || (providerState.presets.some((preset) => preset.id === "groq") ? "groq" : providerState.presets[0]?.id || "");
    byId("provider-name").value = profile?.label || "";
    const preset = selectedPreset();
    const url = byId("provider-url");
    url.value = profile?.base_url || preset.base_url || "";
    url.readOnly = !editableUrlPresets.has(preset.id);
    resetKey();
    providerSecret.placeholder = profile?.key_set ? "Neuen Schlüssel eingeben (aktueller sicher gespeichert)" : preset.key_required ? "Schlüssel eingeben" : "Optional";
    const keySaved = byId("provider-key-saved");
    if (keySaved) keySaved.hidden = !(profile?.key_set === true);
    const roleSelect = byId("provider-role");
    if (roleSelect) {
        const roles = profileRoles(profile);
        if (roles.includes("fast_decision") && roles.includes("trainer")) roleSelect.value = "both";
        else if (roles.includes("fast_decision")) roleSelect.value = "fast_decision";
        else if (roles.includes("trainer")) roleSelect.value = "trainer";
        else if (roles.includes("analyst")) roleSelect.value = "analyst";
        else if (profile?.model) roleSelect.value = "none";
        else roleSelect.value = "";
    }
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

function renderProviderRolesBar() {
    const bar = byId("provider-roles-bar");
    if (!bar) return;
    const profiles = providerState.profiles || [];
    const byProfileId = new Map(profiles.map((profile) => [profile.id, profile]));
    const roles = providerState.roles || {};
    const presetById = new Map((providerState.presets || []).map((preset) => [preset.id, preset]));
    const readyProfiles = profiles.filter((profile) => {
        if (!profile.model) return false;
        const preset = presetById.get(profile.preset);
        return !(preset?.key_required && !profile.key_set);
    });
    const slots = [
        { role: "fast_decision", labelId: "role-fast-label", modelId: "role-fast-model", selectId: "role-select-fast", emptyHint: "Lokal / niedrige Latenz" },
        { role: "trainer", labelId: "role-trainer-label", modelId: "role-trainer-model", selectId: "role-select-trainer", emptyHint: "Cloud / großes Modell" },
        { role: "analyst", labelId: "role-analyst-label", modelId: "role-analyst-model", selectId: "role-select-analyst", emptyHint: "Strategie & Makro" },
    ];
    for (const slot of slots) {
        const assigned = byProfileId.get(roles[slot.role]);
        const slotEl = bar.querySelector(`.role-slot[data-role="${slot.role}"]`);
        if (slotEl) slotEl.dataset.assigned = String(Boolean(assigned));
        setText(slot.labelId, assigned ? assigned.label : "Nicht zugewiesen");
        setText(slot.modelId, assigned ? (assigned.model || assigned.preset) : slot.emptyHint);
        const select = byId(slot.selectId);
        if (select) {
            const options = [choice("Kein Profil zugewiesen", "")];
            for (const profile of readyProfiles) {
                options.push(choice(profile.label + " (" + profile.model + ")", profile.id));
            }
            select.replaceChildren(...options);
            select.value = assigned ? assigned.id : "";
        }
    }
}

function renderProviderList() {
    const list = byId("provider-list");
    const profiles = providerState.profiles || [];
    const items = profiles.map((profile) => {
        const button = node("button", undefined, "provider-item");
        button.type = "button";
        button.setAttribute("aria-pressed", String(editedProfile?.id === profile.id));
        const props = node("span");
        props.append(node("strong", profile.label), node("small", profile.model || "Nur gespeichert · Modell offen"));
        const badges = node("span", undefined, "provider-item-badges");
        if (providerState.active === profile.id) badges.append(makePill("Aktiv", "good"));
        if (profile.key_set) badges.append(makePill("Schlüssel ✓", "good"));
        for (const role of profileRoles(profile)) {
            badges.append(makePill(roleTagLabels[role] || role, role === "trainer" ? "warn" : "good"));
        }
        button.append(props, badges);
        button.addEventListener("click", () => {
            resetProviderForm(profile);
            renderProviderList();
        });
        return button;
    });
    list.replaceChildren(...(items.length ? items : [node("p", "Noch keine Profile gespeichert.", "status-copy")]));
    renderProviderRolesBar();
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

function saveProviderProfile(button, activate) {
    const data = readProviderForm();
    if (activate && !data.model) {
        providerNotice("Wähle ein Modell aus oder gib seine ID ein.", "bad");
        providerModel.focus();
        return;
    }
    data.activate = activate;
    providerAction(button, activate ? "Verbindung wird aktiviert …" : "Schlüssel & Profil werden gespeichert …", async () => {
        const result = await workbenchRequest("/api/providers/save", data);
        resetKey();
        const keySaved = byId("provider-key-saved");
        if (keySaved && result?.profile?.key_set) keySaved.hidden = false;
        await loadProviderList(result.profile?.id);
        providerNotice(
            activate
                ? "Anbieter und Modell sind aktiv."
                : (result.profile?.key_set
                    ? "API-Schlüssel sicher gespeichert (verschlüsselt im Windows-Profil)."
                    : "Profil gespeichert."),
            "good",
        );
        await refresh();
    });
}

providerForm.addEventListener("submit", (event) => {
    event.preventDefault();
    saveProviderProfile(byId("provider-save"), true);
});

byId("provider-save-only")?.addEventListener("click", (event) => {
    saveProviderProfile(event.currentTarget, false);
});

for (const select of document.querySelectorAll(".role-slot-select")) {
    select.addEventListener("change", (event) => {
        const role = event.currentTarget.dataset.role;
        const id = event.currentTarget.value || null;
        providerAction(event.currentTarget, "Rollenzuweisung wird aktualisiert …", async () => {
            await workbenchRequest("/api/providers/role", { role, id });
            await loadProviderList(editedProfile?.id);
            providerNotice("Rollenzuweisung gespeichert.", "good");
            await refresh();
        });
    });
}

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
byId("optimizer-stop")?.addEventListener("click", () =>
    act("/api/optimize", { enabled: false }, "Zeitplan für künftige Auswertungen ausgeschaltet."));
byId("research-cancel")?.addEventListener("click", () =>
    act("/api/research/cancel", {}, "Der Lauf wird abgebrochen und räumt seine Dateien auf."));
byId("strategy-run")?.addEventListener("click", () =>
    act("/api/strategy", {
        scope: byId("strategy-scope")?.value || "all_markets",
        all_models: true,
    }, "Training eingeplant."));
byId("strategy-stop")?.addEventListener("click", () =>
    act("/api/strategy/cancel", {}, "Training wird abgebrochen."));
byId("news-toggle")?.addEventListener("click", () => {
    const paused = !state?.strategy?.sentiment?.news?.paused;
    act("/api/sentiment/news", { paused }, paused ? "Nachrichten pausiert." : "Nachrichten aktiv.");
});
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
    if (!button && !byId("strategy-status")) return;
    const history = work?.history || {};
    const live = work?.live || {};
    const sentiment = work?.sentiment || {};
    const qwen = work?.qwen || {};
    const report = history.report;
    const marketCount = report?.markets_count ?? report?.markets?.length ?? 0;
    byId("strategy-full-report").hidden = !report;
    const deep = report?.deep_models || history.experimental;
    const obAttempt = report?.orderbook;
    const obReport = history.orderbook || report?.orderbook;
    const isRunning = history.status === "running";
    const isQueued = state?.autopilot?.enabled && !isRunning;
    const ambient = sentiment.news;
    const newsButton = byId("news-toggle");
    if (newsButton) {
        newsButton.disabled = busy || !connected || state?.capabilities?.ambient_news !== true;
        newsButton.textContent = ambient?.paused ? "Nachrichten fortsetzen" : "Nachrichten pausieren";
        setText("news-status", ambient?.paused ? "Pausiert" : ambient?.status || "—");
        setText("news-labels", Number.isFinite(ambient?.next_tune_labels)
            ? `${ambient.labels_total ?? ambient.labels}/${ambient.next_tune_labels} Kursreaktionen bis zum nächsten Fine-Tuning`
                + (ambient.tune_waiting_reason ? " · " + ambient.tune_waiting_reason : "") : "");
        const sourceLabels = {
            ok: "Erreichbar", unchanged: "Keine neue Ausgabe", unavailable: "Abruf fehlgeschlagen",
            http_429: "Abruflimit", http_403: "Zugriff abgelehnt",
        };
        byId("news-sources").replaceChildren(...Object.entries(ambient?.sources || {}).map(([source, status]) => {
            const reason = status.replace(/^backoff_/, "");
            const label = sourceLabels[reason] || reason.replace("http_", "HTTP ");
            return node("li", source + " · " + (status.startsWith("backoff_") ? "Abrufpause · " : "") + label);
        }));
    }

    if (button) button.disabled = !connected || busy || isRunning || isQueued;
    const stopButton = byId("strategy-stop");
    if (stopButton) {
        stopButton.hidden = !(connected && (isRunning || isQueued));
        stopButton.disabled = busy || !connected;
    }
    const scopeSelect = byId("strategy-scope");
    if (scopeSelect) {
        scopeSelect.disabled = !connected || busy || isRunning || isQueued;
        const archived = scopeSelect.querySelector('option[value="full_history"]');
        archived.disabled = state?.capabilities?.full_history !== true;
        if (archived.disabled && scopeSelect.value === archived.value) scopeSelect.value = "all_markets";
    }

    const status = isRunning
        ? (history.message || "Einklick-Training für alle KI-Modelle läuft …")
        : isQueued ? state?.autopilot?.current?.message || "Training wartet."
        : history.status === "error"
            ? (history.message || "Trainingslauf fehlgeschlagen.")
            : report?.qualified
                ? "Historischer Filter bestanden · Forschungsmodell"
                : report
                    ? "Multi-Markt-Training abgeschlossen (" + decimal.format(marketCount) + " Märkte) · keine Freigabe"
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
                archive: "Öffentliche Tagesdaten werden geladen",
                lightgbm: "LightGBM Walk-Forward-Training",
                lstm: "PyTorch LSTM Zeitreihen-Training",
                ppo: "FinRL / PPO Reinforcement Learning",
                orderbook: "Tardis 1m-Orderbuch-Auswertung",
                basket: "Portfolio-Backtest",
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
            const period = progress?.from_date && progress?.to_date
                ? `${progress.from_date.slice(0, 10)} bis ${progress.to_date.slice(0, 10)}` : "";
            const detailText = [stepText, progress?.current_market, period, progress?.detail || progress?.message]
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
        full_history: "Öffentliche Historie + Echtzeit",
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
            metric: decimal.format(marketCount) + " Märkte"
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
    const liveMarkets = live.markets && typeof live.markets === "object" ? live.markets : null;
    const marketOrder = ["BTC", "ETH", "SOL"];
    const marketKeys = liveMarkets
        ? [...marketOrder.filter((sym) => Object.hasOwn(liveMarkets, sym)),
            ...Object.keys(liveMarkets).filter((sym) => !marketOrder.includes(sym))]
        : [];
    const perMarketCounts = marketKeys
        .map((sym) => {
            const entry = liveMarkets[sym];
            return entry && Number.isFinite(entry.samples)
                ? sym + " " + decimal.format(entry.samples) + "s"
                : null;
        })
        .filter(Boolean)
        .join(" · ");
    updateModelCard("orderbook", "ml-ob-pill", "ml-ob-metric", "ml-ob-sub", {
        label: obPill,
        tone: obTone,
        metric: [
            Number.isFinite(live.samples) ? "1s: " + decimal.format(live.samples) + " s (" + (live.action || "HOLD") + ")" : "1s: " + liveLabel,
            obAttempt?.status === "unavailable" ? "1m: Aktueller Archivabruf nicht erfolgreich"
                : Number.isFinite(obEnd) ? "1m: " + formatNumber(obEnd, money)
                : (obReport?.status === "error" || obReport?.status === "unavailable" || obReport?.error) ? "1m: Archiv nicht erreichbar" : null,
        ].filter(Boolean).join(" · "),
        sub: [
            perMarketCounts || null,
            Number.isFinite(live.labeled) ? decimal.format(live.labeled) + " Labels" : null,
            Number.isFinite(live.multi_venue_quotes) ? decimal.format(live.multi_venue_quotes) + " Multi-Börsen-Quotes" : null,
            Number.isFinite(obReport?.coverage?.valid_quote_updates) ? decimal.format(obReport.coverage.valid_quote_updates) + " Tardis-Quotes" : null,
            obAttempt?.reused ? "Archivprüfung übernommen" : null,
        ].filter(Boolean).join(" · ") || "Schattenmodus · keine automatische Order",
    });

    // 5. FinBERT Card
    const sentLabels = { negative: "Negativ", positive: "Positiv", neutral: "Neutral" };
    if (sentiment.status === "running") {
        updateModelCard("finbert", "ml-finbert-pill", "ml-finbert-metric", "ml-finbert-sub", {
            label: sentiment.mode === "fine_tune" ? "Trainiert" : "Analysiert",
            tone: "warn",
            metric: sentiment.mode === "fine_tune"
                ? "FinBERT Fine-Tuning auf CPU (" + decimal.format(sentiment.train || 0) + " Train / " + decimal.format(sentiment.test || 0) + " Holdout) …"
                : "FinBERT analysiert auf der CPU …",
            sub: "ProsusAI/finbert · RSS + NVIDIA NIM Live-News",
        });
    } else if (sentiment.status === "error") {
        updateModelCard("finbert", "ml-finbert-pill", "ml-finbert-metric", "ml-finbert-sub", {
            label: "Fehler",
            tone: "bad",
            metric: sentiment.message || "FinBERT fehlgeschlagen.",
            sub: "Details in data/models/finbert.log",
        });
    } else if (sentiment.status === "complete" && sentiment.manifest) {
        const mf = sentiment.manifest;
        const accPct = Number.isFinite(mf.time_split_accuracy) ? formatNumber(mf.time_split_accuracy, percent) : "–";
        updateModelCard("finbert", "ml-finbert-pill", "ml-finbert-metric", "ml-finbert-sub", {
            label: "Trainiert",
            tone: "good",
            metric: "Holdout-Genauigkeit " + accPct + " · " + decimal.format(mf.train || 0) + " Train / " + decimal.format(mf.test || 0) + " Test-Labels",
            sub: [
                Number.isFinite(ambient?.active_scores) ? decimal.format(ambient.active_scores) + " aktive Live-News" : null,
                Number.isFinite(ambient?.labels_total) ? decimal.format(ambient.labels_total) + " Reaktionslabels" : null,
                "finbert-local aktiv",
            ].filter(Boolean).join(" · "),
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

    // 6. Ollama Qwen Lokal (Offline) Card
    const qwenBtn = byId("qwen-train-button");
    const finbertBtn = byId("finbert-train-button");
    const trainAllBtn = byId("strategy-train-all-button");
    if (qwenBtn) qwenBtn.disabled = !connected || busy || qwen.status === "running";
    if (finbertBtn) finbertBtn.disabled = !connected || busy || sentiment.status === "running";
    if (trainAllBtn) trainAllBtn.disabled = !connected || busy || isRunning;

    if (qwen.status === "running") {
        updateModelCard("qwen", "ml-qwen-pill", "ml-qwen-metric", "ml-qwen-sub", {
            label: "Trainiert",
            tone: "warn",
            metric: qwen.message || "Lokales Qwen-Modell wird offline über Ollama trainiert …",
            sub: "100 % lokal anhand gesammelter Spreadwerk-Daten",
        });
    } else if (qwen.status === "error") {
        updateModelCard("qwen", "ml-qwen-pill", "ml-qwen-metric", "ml-qwen-sub", {
            label: "Fehler",
            tone: "bad",
            metric: qwen.message || "Offline-Qwen-Training fehlgeschlagen.",
            sub: "Prüfe lokalen Ollama-Dienst (Port 11434)",
        });
    } else if (qwen.status === "ready") {
        const cal = qwen.calibrator || {};
        const corp = qwen.corpus || {};
        const acc = Number.isFinite(cal.holdout_accuracy) ? formatNumber(cal.holdout_accuracy, percent) : "–";
        const roleLabel = roleTagLabels[qwen.assigned_role] || qwen.assigned_role || "Live-Entscheider";
        updateModelCard("qwen", "ml-qwen-pill", "ml-qwen-metric", "ml-qwen-sub", {
            label: "Offline Aktiv",
            tone: "good",
            metric: (qwen.adapted_model || "spreadwerk-qwen:latest") + " · Holdout " + acc
                + " (" + decimal.format(corp.total_examples || 0) + " Beispiele)",
            sub: [
                "Basis: " + (qwen.base_model || "qwen3:4b-instruct-2507-q4_K_M"),
                "Rolle: " + roleLabel,
                qwen.ollama_reachable ? "Ollama verbunden" : "Offline-Kalibrator bereit",
            ].filter(Boolean).join(" · "),
        });
    } else {
        updateModelCard("qwen", "ml-qwen-pill", "ml-qwen-metric", "ml-qwen-sub", {
            label: "Bereit",
            tone: "muted",
            metric: "Bereit für Offline-Training anhand gesammelter Spreadwerk-Daten.",
            sub: "100 % offline über Ollama trainierbar · 0 € API-Kosten",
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
        summary["Geprüfte Märkte"] = decimal.format(marketCount);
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
            pair(market.symbol) + " · jüngstes von " + (market.fold_count ?? market.folds?.length ?? 0) + " Prüffenstern",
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
    renderStrategyLedger(history.ledger);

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

function formatShortDate(value) {
    if (!value || typeof value !== "string") return "–";
    const parsed = new Date(value);
    if (Number.isNaN(parsed.getTime())) return value.slice(0, 10);
    return parsed.toLocaleDateString("de-DE");
}

function formatShortDateTime(value) {
    if (!value || typeof value !== "string") return "–";
    const parsed = new Date(value);
    if (Number.isNaN(parsed.getTime())) return value;
    return parsed.toLocaleString("de-DE");
}

function renderStrategyLedger(ledger) {
    const tbody = byId("strategy-ledger");
    if (!tbody) return;
    const entries = Array.isArray(ledger) ? ledger : [];
    const countPill = byId("strategy-ledger-count");
    if (countPill) {
        countPill.textContent = decimal.format(entries.length) + (entries.length === 1 ? " Lauf" : " Läufe");
        countPill.dataset.tone = entries.length >= 3 ? "good" : entries.length > 0 ? "warn" : "muted";
    }
    if (!entries.length) {
        tbody.replaceChildren(emptyRow(6, "Noch keine protokollierten Trainingsläufe vorhanden."));
        return;
    }
    const scopeLabels = {
        full_history: "Öffentliche Historie + Echtzeit",
        all_markets: "Alle Märkte",
        core: "Kernmärkte",
        orderbook: "Inkl. Tardis 1m",
    };
    const rows = entries.map((entry) => {
        const row = node("tr");
        const whenCell = cell(formatShortDateTime(entry.finished_at));
        const whenSub = [
            Number.isFinite(entry.duration_s) ? decimal.format(entry.duration_s) + " s" : null,
            scopeLabels[entry.scope] || entry.scope || null,
        ].filter(Boolean).join(" · ");
        if (whenSub) whenCell.append(node("small", whenSub, "table-subline"));

        const histCell = cell(formatShortDate(entry.data_from) + " → " + formatShortDate(entry.data_until));

        const rtCount = Number.isFinite(entry.realtime_quotes_count) ? entry.realtime_quotes_count : 0;
        const rtCell = cell(decimal.format(rtCount) + " Quotes");
        const rtWindow = entry.realtime_from && entry.realtime_until
            ? formatShortDateTime(entry.realtime_from) + " → " + formatShortDateTime(entry.realtime_until)
            : "Kein Live-Fenster aktiv";
        rtCell.append(node("small", rtWindow, "table-subline"));

        const marketsCount = Number.isFinite(entry.markets_count)
            ? entry.markets_count
            : Array.isArray(entry.markets) ? entry.markets.length : 0;
        const mktCell = cell(decimal.format(marketsCount) + (marketsCount === 1 ? " Markt" : " Märkte"));
        const venuesText = Array.isArray(entry.venues_covered) && entry.venues_covered.length
            ? entry.venues_covered.join(", ")
            : "Öffentliche EUR-Börsen";
        mktCell.append(node("small", venuesText, "table-subline"));

        const modelsText = Array.isArray(entry.models_trained) && entry.models_trained.length
            ? entry.models_trained.join(", ")
            : "LightGBM";
        const modCell = cell(modelsText);
        const diBlocked = Number.isFinite(entry.di_blocked_signals) ? entry.di_blocked_signals : 0;
        modCell.append(node("small", "DI-Filter: " + decimal.format(diBlocked) + " geblockt"
            + (entry.qualified ? " · Qualifiziert" : ""), "table-subline"));

        const clean = entry.cleanup || {};
        const deletedTotal = (clean.deleted || 0) + (clean.recovered || 0);
        const remaining = clean.remaining ?? 0;
        const verified = clean.verified === true && remaining === 0;
        const cleanCell = cell();
        cleanCell.append(makePill(
            decimal.format(deletedTotal) + " gelöscht / remaining=" + decimal.format(remaining) + (verified ? " ✓" : ""),
            verified ? "good" : "bad",
        ));
        if (Number.isFinite(clean.artifact_gc_deleted) && clean.artifact_gc_deleted > 0) {
            cleanCell.append(node("small", "Artefakt-GC: " + decimal.format(clean.artifact_gc_deleted) + " entfernt", "table-subline"));
        }

        row.append(whenCell, histCell, rtCell, mktCell, modCell, cleanCell);
        return row;
    });
    tbody.replaceChildren(...rows);
}

function showTrainerCoach(ai = {}) {
    const btn = byId("strategy-coach-run");
    const summaryEl = byId("strategy-coach-summary");
    const actionsEl = byId("strategy-coach-actions");
    const providerEl = byId("strategy-coach-provider");
    if (!summaryEl || !actionsEl) return;

    const review = ai.trainer_review || null;
    const running = review?.status === "running";
    if (btn) btn.disabled = !connected || busy || running;

    const trainerRole = ai.roles?.trainer;
    if (providerEl) {
        if (review?.provider) {
            providerEl.textContent = [review.provider, review.model].filter(Boolean).join(" · ")
                + (Number.isFinite(review.ts) ? " · " + formatTime(review.ts) : "");
        } else if (trainerRole) {
            const label = typeof trainerRole === "string"
                ? trainerRole
                : [trainerRole.label, trainerRole.model].filter(Boolean).join(" · ");
            providerEl.textContent = "KI-Trainer: " + label;
        } else {
            providerEl.textContent = "Rolle „KI-Trainer“ prüft neue Trainingsergebnisse automatisch oder auf Anforderung";
        }
    }

    if (running) {
        present("strategy-coach-verdict", "Analysiert …", "warn");
        summaryEl.textContent = "Der KI-Trainer bewertet das aktuelle Trainings-Register …";
        actionsEl.replaceChildren();
        actionsEl.hidden = true;
        return;
    }
    if (review?.status === "error" || review?.error) {
        present("strategy-coach-verdict", "Fehler", "bad");
        summaryEl.textContent = review.error || review.message || "KI-Trainer-Auswertung fehlgeschlagen.";
        actionsEl.replaceChildren();
        actionsEl.hidden = true;
        return;
    }
    if (review && (review.verdict || review.summary)) {
        const verdictMap = {
            KEEP_PAPER: ["KEEP_PAPER · Spielgeld behalten", "good"],
            TUNE_FEATURES: ["TUNE_FEATURES · Features prüfen", "warn"],
            LOWER_RISK: ["LOWER_RISK · Risiko senken", "bad"],
        };
        const [label, tone] = verdictMap[review.verdict] || [review.verdict || "Ausgewertet", "muted"];
        present("strategy-coach-verdict", label, tone);
        summaryEl.textContent = review.summary || "Auswertung abgeschlossen.";
        const actions = Array.isArray(review.actions) ? review.actions.filter(Boolean) : [];
        actionsEl.replaceChildren(...actions.map((item) => node("li", String(item))));
        actionsEl.hidden = !actions.length;
        return;
    }
    present("strategy-coach-verdict", "Wartet", "muted");
    summaryEl.textContent = "Noch keine Trainer-Auswertung vorhanden. Nach einem Training oder per Klick bewertet der zugewiesene KI-Trainer (z. B. OpenRouter, NVIDIA NIM oder FreeLLMAPI) die Kennzahlen.";
    actionsEl.replaceChildren();
    actionsEl.hidden = true;
}

byId("strategy-coach-run")?.addEventListener("click", () =>
    act("/api/strategy/coach", {}, "KI-Trainer-Auswertung angefordert."));

byId("qwen-train-button")?.addEventListener("click", async () => {
    if (!connected || busy) return;
    const btn = byId("qwen-train-button");
    if (btn) btn.disabled = true;
    try {
        await workbenchRequest("/api/strategy/qwen", { role: "fast_decision", probe: false });
        showFeedback("Offline-Qwen-Training (Ollama) gestartet und Rolle 'Live-Entscheider' zugewiesen.", "good");
        await loadProviderList().catch(() => {});
        await refresh();
    } catch (error) {
        showFeedback(error.message, "bad");
    } finally {
        if (btn) btn.disabled = !connected || busy;
    }
});

byId("finbert-train-button")?.addEventListener("click", async () => {
    if (!connected || busy) return;
    const btn = byId("finbert-train-button");
    if (btn) btn.disabled = true;
    try {
        await workbenchRequest("/api/sentiment/train", { use_provider: true });
        showFeedback("FinBERT holt aktuellste Nachrichten (RSS + NVIDIA NIM) und startet Fine-Tuning.", "good");
        await refresh();
    } catch (error) {
        showFeedback(error.message, "bad");
    } finally {
        if (btn) btn.disabled = !connected || busy;
    }
});

async function startSuite(button) {
    if (!connected || busy) return;
    if (button) button.disabled = true;
    try {
        await workbenchRequest("/api/training/suite", { action: "start", scope: "all_markets", max_markets: 30 });
        showFeedback("Trainings-Suite über 30 Märkte gestartet: FinBERT, LightGBM, LSTM, PPO, Orderbuch, Qwen und Trainer-Review.", "good");
        await loadProviderList().catch(() => {});
        await refresh();
    } catch (error) {
        showFeedback(error.message, "bad");
    } finally {
        if (button) button.disabled = !connected || busy;
    }
}

byId("suite-start")?.addEventListener("click", () => startSuite(byId("suite-start")));
byId("suite-stop")?.addEventListener("click", async () => {
    if (!connected || busy) return;
    busy = true;
    try {
        await workbenchRequest("/api/training/suite", { action: "stop" });
        showFeedback("Trainings-Suite gestoppt.", "good");
        await refresh();
    } catch (error) {
        showFeedback(error.message, "bad");
    } finally {
        busy = false;
        await refresh();
    }
});
byId("strategy-train-all-button")?.addEventListener("click", () => startSuite(byId("strategy-train-all-button")));

function showCapital(allocation = {}, liveGate = {}) {
    const form = byId("allocation-form");
    const saveBtn = byId("capital-save");
    if (saveBtn) saveBtn.disabled = !connected || busy;

    const cfg = liveGate.config || {};
    if (form && !allocationFormDirty && !form.contains(document.activeElement)) {
        const budget = cfg.budget_eur ?? allocation.budget_eur;
        const maxShare = cfg.max_coin_share ?? allocation.max_coin_share;
        const reserveShare = cfg.reserve_share ?? allocation.reserve_share;
        const dailyLoss = cfg.max_daily_loss_eur;
        if (Number.isFinite(budget)) byId("capital-budget").value = String(budget);
        if (Number.isFinite(maxShare)) byId("capital-max-share").value = String(Math.round(maxShare * 100));
        if (Number.isFinite(reserveShare)) byId("capital-reserve").value = String(Math.round(reserveShare * 100));
        if (Number.isFinite(dailyLoss)) byId("capital-daily-loss").value = String(dailyLoss);
    }

    setText("alloc-budget", formatNumber(allocation.budget_eur ?? cfg.budget_eur, money));
    setText("alloc-reserve", formatNumber(allocation.reserve_eur, money));
    setText("alloc-deployable", formatNumber(allocation.deployable_eur, money));
    setText("alloc-allocated", formatNumber(allocation.allocated_eur, money));

    const items = Array.isArray(allocation.allocations) ? allocation.allocations : [];
    const eligiblePill = byId("allocation-eligible-pill");
    if (eligiblePill) {
        const count = Number.isFinite(allocation.eligible_count) ? allocation.eligible_count : items.length;
        eligiblePill.textContent = decimal.format(count) + (count === 1 ? " Paar" : " Paare");
        eligiblePill.dataset.tone = items.length ? "good" : "muted";
    }

    const tbody = byId("allocation-table");
    if (!tbody) return;
    const rows = items.map((item) => {
        const row = node("tr");
        const statusCell = cell();
        statusCell.append(makePill(item.ml_qualified ? "ML-Qualifiziert" : "Geeignet", item.ml_qualified ? "good" : "muted"));
        if (item.reason) statusCell.append(node("small", item.reason, "table-subline"));
        row.append(
            cell(item.symbol ? pair(item.symbol) : (item.pair ? pair(item.pair) : "–")),
            cell(item.venue ? venueName(item.venue) : "–"),
            cell(formatNumber(item.eur, money), "number"),
            cell(Number.isFinite(item.share_pct) ? decimal.format(item.share_pct) + " %" : "–", "number"),
            cell(formatNumber(item.min_quote_eur, money), "number"),
            cell(Number.isFinite(item.spread_bps) ? decimal.format(item.spread_bps) + " Bp." : "–", "number"),
            cell(Number.isFinite(item.score) ? decimal.format(item.score) : "–", "number"),
            statusCell,
        );
        return row;
    });
    tbody.replaceChildren(...(rows.length
        ? rows
        : [emptyRow(8, "Keine Paare für die aktuelle Budget- und Mindestorder-Grenze geeignet.")]));
}

function showLiveGate(liveGate = {}) {
    const armBtn = byId("live-gate-arm");
    const disarmBtn = byId("live-gate-disarm");
    if (armBtn) armBtn.disabled = !connected || busy;
    if (disarmBtn) disarmBtn.disabled = !connected || busy;

    const ready = Boolean(liveGate.live_ready);
    const armed = Boolean(liveGate.armed);
    const label = liveGate.status_label
        || (ready && armed ? "QUALIFIZIERT · BEREIT (PAPER_ONLY)" : "GESPERRT · SPIELGELD-TRAINING AKTIV");
    present("live-gate-status", label, (ready && armed) ? "good" : ready ? "warn" : "bad");

    const list = byId("live-gate-list");
    if (!list) return;
    const gates = Array.isArray(liveGate.gates) ? liveGate.gates : [];
    if (!gates.length) {
        const emptyItem = node("li", undefined, "gate-item");
        emptyItem.append(makePill("Offen", "muted"), node("div", "Schutzschleuse wird geladen …"));
        list.replaceChildren(emptyItem);
        return;
    }
    const items = gates.map((gate) => {
        const passed = Boolean(gate.passed ?? gate.ok);
        const li = node("li", undefined, "gate-item");
        const body = node("div");
        body.append(
            node("strong", gate.label || gate.title || gate.name || gate.id || "Gate"),
            node("small", gate.detail || gate.message || (passed ? "Voraussetzung erfüllt" : "Noch nicht erfüllt")),
        );
        li.append(makePill(passed ? "Erfüllt" : "Offen", passed ? "good" : "warn"), body);
        return li;
    });
    list.replaceChildren(...items);
}

for (const inputId of ["capital-budget", "capital-max-share", "capital-reserve", "capital-daily-loss"]) {
    byId(inputId)?.addEventListener("input", () => { allocationFormDirty = true; });
}

byId("allocation-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!connected) return;
    const saveBtn = byId("capital-save");
    saveBtn.disabled = true;
    try {
        await workbenchRequest("/api/allocation", {
            budget_eur: Number(byId("capital-budget").value),
            max_coin_share: Number(byId("capital-max-share").value) / 100,
            reserve_share: Number(byId("capital-reserve").value) / 100,
            max_daily_loss_eur: Number(byId("capital-daily-loss").value),
        });
        allocationFormDirty = false;
        showFeedback("Mikro-Kapital-Aufteilung berechnet und gespeichert.", "good");
        await refresh();
    } catch (error) {
        showFeedback(error.message, "bad");
    } finally {
        saveBtn.disabled = !connected || busy;
    }
});

async function submitLiveGate(armed) {
    if (!connected) return;
    const armBtn = byId("live-gate-arm");
    const disarmBtn = byId("live-gate-disarm");
    if (armBtn) armBtn.disabled = true;
    if (disarmBtn) disarmBtn.disabled = true;
    const confirmInput = byId("live-gate-confirm");
    const payload = armed
        ? { armed: true, confirm: (confirmInput?.value || "").trim() }
        : { armed: false };
    try {
        const result = await workbenchRequest("/api/live-gate", payload);
        const message = armed
            ? "Freigabeprüfung bestanden (System bleibt strikt im PAPER_ONLY-Modus)."
            : "Kill-Switch aktiviert · Echtgeld-Schutzschleuse gesperrt.";
        present("live-gate-feedback", message, armed ? "good" : "warn");
        showFeedback(message, "good");
        if (!armed && confirmInput) confirmInput.value = "";
        if (result?.live_gate) showLiveGate(result.live_gate);
        await refresh();
    } catch (error) {
        present("live-gate-feedback", error.message, "bad");
        showFeedback(error.message, "bad");
        await refresh();
    } finally {
        if (armBtn) armBtn.disabled = !connected || busy;
        if (disarmBtn) disarmBtn.disabled = !connected || busy;
    }
}

byId("live-gate-arm")?.addEventListener("click", () => submitLiveGate(true));
byId("live-gate-disarm")?.addEventListener("click", () => submitLiveGate(false));
byId("qualification-run").addEventListener("click", () => {
    const running = !state.qualification.running;
    act("/api/qualification", {running}, running ? "Ausführungsprüfung gestartet." : "Ausführungsprüfung pausiert.");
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

function showBasket(basket) {
    byId("basket-summary").hidden = !basket;
    if (!basket) return;
    const range = [basket.from, basket.to_exclusive].map((ts) => new Date(ts * 1000)
        .toLocaleDateString("de-DE", { timeZone: "UTC" })).join(" bis ");
    setText("basket-period", `${basket.universe} · ${range} (Ende exklusiv)`);
    const base = basket.outcomes?.base;
    const metrics = {
        "Startbudget": formatNumber(basket.budget_eur, money),
        "Geprüfte Märkte": `${basket.scanned - (basket.missing_calibration?.length || 0)} von ${basket.scanned}`,
        "Budgetierte Märkte": basket.allocations.length,
        "EUR-Reserve": formatNumber(basket.cash_eur, money),
        "Netto nach Kosten": base ? formatNumber(base.net_eur, signedMoney) : "Kursdaten fehlen",
        "Netto unter Stresskosten": formatNumber(basket.outcomes?.stress?.net_eur, signedMoney),
        "Halten nach Basiskosten": formatNumber(basket.outcomes?.passive?.net_eur, signedMoney),
        "Abgeschlossene Trades": base?.round_trips ?? "–",
        "An Mindestorder gescheitert": base?.min_size_rejected ?? "–",
        "Max. Drawdown": Number.isFinite(base?.max_drawdown_pct) ? decimal.format(base.max_drawdown_pct) + " %" : "–",
    };
    byId("basket-metrics").replaceChildren(...Object.entries(metrics).flatMap(
        ([label, value]) => [node("dt", label), node("dd", value)]));
}

window.addEventListener("spreadwerk:state", (event) => {
    const current = event.detail;
    showTraining(current.research || {}, current.optimizer || {});
    showQualification(current.qualification || {});
    showStrategy(current.strategy || {});
    showBasket(current.basket);
    showTrainerCoach(current.ai || {});
    showCapital(current.allocation || {}, current.live_gate || {});
    showLiveGate(current.live_gate || {});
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

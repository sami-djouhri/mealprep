/* MealPrep SPA – Vanilla JS Dashboard (Glassmorphism Edition) */

let state = null;
let currentDate = todayStr();
let swapSlotId = null;
let swapCandidates = null;
let loading = false;
let activeTab = "plan";
let statsData = null;
let statsError = null;
let statsPeriod = 7;
let dayCoachData = null;

const STATUS_LABELS = {
  planned: "geplant",
  eaten: "gegessen",
  open: "offen",
};

const MEAL_COLORS = {
  "Frühstück": "var(--meal-breakfast)",
  "Mittagessen": "var(--meal-lunch)",
  "Abendessen": "var(--meal-dinner)",
  "Snack": "var(--meal-snack)",
  "Mitnahme": "var(--meal-packed)",
};

const DAYTYPE_LABELS = {
  arbeit: "Arbeit",
  schule: "Schule",
  urlaub: "Urlaub",
  feiertag: "Feier\u00adtag",  // weicher Trennstrich: bricht in der schmalen Wochenspalte
  krank: "Krank",
  frei: "Frei",
  wochenende: "WE",
};

// ---------------------------------------------------------------------------
// Inline SVG Icons, Pfaddaten aus lucide (ISC, Lizenztext in LICENSE-lucide.txt daneben)
// ---------------------------------------------------------------------------

function icon(name, size) {
  const s = size || 18;
  const icons = {
    home: `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m3 9 9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/></svg>`,
    "book-open": `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z"/><path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z"/></svg>`,
    user: `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>`,
    "shopping-cart": `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="8" cy="21" r="1"/><circle cx="19" cy="21" r="1"/><path d="M2.05 2.05h2l2.66 12.42a2 2 0 0 0 2 1.58h9.78a2 2 0 0 0 1.95-1.57l1.65-7.43H5.12"/></svg>`,
    clock: `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>`,
    flame: `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.072-2.143-.224-4.054 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.153.433-2.294 1-3a2.5 2.5 0 0 0 2.5 2.5z"/></svg>`,
    "refresh-cw": `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/></svg>`,
    "check-circle": `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/></svg>`,
    "chevron-left": `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="15 18 9 12 15 6"/></svg>`,
    "chevron-right": `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="9 18 15 12 9 6"/></svg>`,
    plus: `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>`,
    search: `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>`,
    x: `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>`,
    utensils: `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 2v7c0 1.1.9 2 2 2h4a2 2 0 0 0 2-2V2"/><path d="M7 2v20"/><path d="M21 15V2v0a5 5 0 0 0-5 5v6c0 1.1.9 2 2 2h3Zm0 0v7"/></svg>`,
    pin: `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="12" y1="17" x2="12" y2="22"/><path d="M5 17h14v-1.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V6h1a2 2 0 0 0 0-4H8a2 2 0 0 0 0 4h1v4.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24Z"/></svg>`,
    "alert-triangle": `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>`,
    "bar-chart": `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="12" y1="20" x2="12" y2="10"/><line x1="18" y1="20" x2="18" y2="4"/><line x1="6" y1="20" x2="6" y2="16"/></svg>`,
  };
  return icons[name] || "";
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function todayStr() {
  const d = new Date();
  return d.toISOString().slice(0, 10);
}

function formatDate(iso) {
  const [y, m, d] = iso.split("-");
  return `${d}.${m}.${y}`;
}

function formatWeekday(iso) {
  const d = new Date(iso + "T12:00:00");
  return ["So", "Mo", "Di", "Mi", "Do", "Fr", "Sa"][d.getDay()];
}

function formatShortDate(iso) {
  const [, m, d] = iso.split("-");
  return `${d}.${m}.`;
}

function shiftDate(iso, days) {
  const d = new Date(iso + "T12:00:00");
  d.setDate(d.getDate() + days);
  return d.toISOString().slice(0, 10);
}

function pct(val, target) {
  if (!target || target <= 0) return 0;
  return Math.round((val / target) * 100);
}

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

function escHtml(str) {
  const div = document.createElement("div");
  div.textContent = str;
  return div.innerHTML;
}

function melden(text, art) {
  const fehler = art === "fehler";
  let leiste = document.getElementById("meldeleiste");
  if (!leiste) {
    leiste = document.createElement("div");
    leiste.id = "meldeleiste";
    leiste.className = "meldeleiste";
    document.body.appendChild(leiste);
  }
  // Dieselbe Meldung zweimal hintereinander steht nur einmal da.
  for (const alt of leiste.children) {
    if (alt.dataset.text === text) alt.remove();
  }
  const m = document.createElement("div");
  m.className = "meldung" + (fehler ? " meldung-fehler" : "");
  m.setAttribute("role", fehler ? "alert" : "status");
  m.dataset.text = text;
  const t = document.createElement("span");
  t.textContent = text;
  const zu = document.createElement("button");
  zu.type = "button";
  zu.className = "meldung-zu";
  zu.setAttribute("aria-label", "Meldung schließen");
  zu.innerHTML = icon("x", 16);
  zu.addEventListener("click", () => m.remove());
  m.append(t, zu);
  leiste.appendChild(m);
  if (!fehler) setTimeout(() => m.remove(), 4200);
}

function setLoading(on) {
  loading = on;
  const overlay = document.getElementById("loading-overlay");
  if (overlay) overlay.style.display = on ? "flex" : "none";
}

async function api(method, path, body) {
  const opts = { method, headers: { Accept: "application/json" } };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const resp = await fetch(path, opts);
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({}));
    throw new Error(err.error || `HTTP ${resp.status}`);
  }
  return resp.json();
}

function getMealDotColor(label) {
  if (!label) return "var(--fg-muted)";
  const l = label.toLowerCase();
  if (l.includes("früh") || l.includes("frueh") || l.includes("breakfast")) return "var(--meal-breakfast)";
  if (l.includes("mittag") || l.includes("lunch")) return "var(--meal-lunch)";
  if (l.includes("mitnah") || l.includes("packed")) return "var(--meal-packed)";
  if (l.includes("abend") || l.includes("dinner")) return "var(--meal-dinner)";
  if (l.includes("snack")) return "var(--meal-snack)";
  return "var(--fg-muted)";
}

function getMealDataAttr(label) {
  if (!label) return "";
  const l = label.toLowerCase();
  // Beide Schreibweisen, weil aeltere Beschriftungen noch ohne Umlaut
  // aus der Datenbank kommen koennen.
  if (l.includes("früh") || l.includes("frueh") || l.includes("breakfast")) return "Fruehstueck";
  if (l.includes("mitnah") || l.includes("packed")) return "Mitnahme";
  if (l.includes("mittag") || l.includes("lunch")) return "Mittagessen";
  if (l.includes("abend") || l.includes("dinner")) return "Abendessen";
  if (l.includes("snack")) return "Snack";
  return "";
}

// ---------------------------------------------------------------------------
// Data loading
// ---------------------------------------------------------------------------

async function loadDashboard(date) {
  if (loading) return;
  currentDate = date;
  statsData = null; // reset stats when date changes
  statsError = null;
  dayCoachData = null;
  setLoading(true);
  try {
    state = await api("POST", `/api/dashboard/${date}`);
    render();
  } catch (e) {
    document.getElementById("app").innerHTML =
      `<div class="glass-card" style="border-color:var(--red)" role="alert">
        <p style="color:var(--saganta-fehler)">Der Tag konnte nicht geladen werden: ${escHtml(e.message)}</p>
        <button class="btn-secondary" data-action="reload" data-date="${escHtml(date)}" style="margin-top:0.75rem">Erneut versuchen</button>
      </div>`;
  } finally {
    setLoading(false);
  }
}

async function loadStats() {
  statsError = null;
  try {
    statsData = await api("GET", `/api/stats?period=${statsPeriod}`);
    render();
  } catch (e) {
    // Ohne Fehlerzustand blieb der Tab dauerhaft auf "Lade Statistik..." haengen:
    // statsData blieb null, render() wurde nie gerufen, der Nutzer wartete auf
    // etwas, das nie kam.
    statsData = null;
    statsError = e.message;
    render();
  }
}

async function loadDayCoach() {
  try {
    dayCoachData = await api("GET", `/api/day-coach/${currentDate}`);
    render();
  } catch (e) {
    dayCoachData = { error: e.message };
    render();
  }
}

// ---------------------------------------------------------------------------
// Actions
// ---------------------------------------------------------------------------

async function replanDay() {
  if (loading) return;
  setLoading(true);
  try {
    state = await api("POST", `/api/replan/${currentDate}`);
    render();
    melden("Der Tag ist neu geplant.");
  } catch (e) {
    melden("Nicht neu geplant: " + e.message, "fehler");
  } finally {
    setLoading(false);
  }
}

async function pinSetzen(slotId, an) {
  try {
    state = await api("POST", `/api/slots/${slotId}/pin`, { an });
    render();
    melden(an ? "Fixiert." : "Gelöst.");
  } catch (e) {
    melden("Nicht geändert: " + e.message, "fehler");
  }
}

async function commitSlot(slotId) {
  if (loading) return;
  setLoading(true);
  try {
    state = await api("POST", `/api/slots/${slotId}/commit`);
    render();
    // Auto-scroll to day status to show next meal suggestion
    requestAnimationFrame(() => {
      const dsh = document.querySelector(".day-status-header");
      if (dsh) dsh.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  } catch (e) {
    melden("Nicht als gegessen gebucht: " + e.message, "fehler");
  } finally {
    setLoading(false);
  }
}

const RUECKMELDUNG = [
  ["oefter", "Öfter"],
  ["passt", "Passt so"],
  ["seltener", "Seltener"],
];

function renderRueckmeldung(s) {
  const knoepfe = RUECKMELDUNG.map(([wert, text]) => {
    const aktiv = s.rueckmeldung === wert;
    return `<button class="btn-secondary rueckmeldung-knopf${aktiv ? " aktiv" : ""}" data-action="rueckmeldung"
      data-slot-id="${s.id}" data-recipe-id="${s.recipe.id}" data-wert="${wert}" aria-pressed="${aktiv}">${text}</button>`;
  }).join("");
  const frage = s.rueckmeldung ? "Deine Antwort:" : "Wie oft willst du das essen?";
  return `<div class="meal-actions rueckmeldung"><span class="rueckmeldung-frage">${frage}</span>${knoepfe}</div>`;
}

async function personenSetzen(slotId, anzahl) {
  if (loading) return;
  setLoading(true);
  try {
    state = await api("POST", `/api/slots/${slotId}/personen`, { personen: anzahl });
    render();
  } catch (e) {
    melden("Personenzahl nicht umgestellt: " + e.message, "fehler");
  } finally {
    setLoading(false);
  }
}

async function rueckmeldungSenden(slotId, recipeId, wert) {
  if (loading) return;
  try {
    await api("POST", "/api/vorliebe/urteil", {
      ziel: "rezept", art: wert, a_id: recipeId, slot_id: slotId,
    });
    const slot = (state.slots || []).find((x) => x.id === slotId);
    if (slot) slot.rueckmeldung = wert;
    render();
  } catch (e) {
    melden("Antwort nicht gespeichert: " + e.message, "fehler");
  }
}

async function toggleSupplement(suppId) {
  if (loading) return;
  try {
    await api("POST", `/api/supplements/${suppId}/toggle?target_date=${currentDate}`);
    await loadDashboard(currentDate);
  } catch (e) {
    melden("Supplement nicht umgestellt: " + e.message, "fehler");
  }
}

async function openSwapModal(slotId) {
  if (loading) return;
  swapSlotId = slotId;
  setLoading(true);
  try {
    swapCandidates = await api("GET", `/api/swap-candidates/${slotId}`);
    document.getElementById("swap-suche").value = "";
    document.getElementById("filter-saison").checked = false;
    document.getElementById("swap-modal").style.display = "flex";
    renderSwapGrid();
    document.querySelector("#swap-modal .modal-close")?.focus();
  } catch (e) {
    melden("Vorschläge zum Tauschen nicht geladen: " + e.message, "fehler");
  } finally {
    setLoading(false);
  }
}

function closeSwapModal() {
  document.getElementById("swap-modal").style.display = "none";
  swapSlotId = null;
  swapCandidates = null;
}

async function doSwap(recipeId) {
  if (loading) return;
  // Ausser Saison darf man planen, aber nicht ahnungslos: die Zutat kommt
  // nicht auf die Einkaufsliste (app/services/saison.py).
  const r = swapCandidates?.recipes.find((x) => x.id === recipeId);
  if (r?.ausser_saison?.length && !confirm(
    `${r.ausser_saison.join(", ")} hat an diesem Tag keine Saison und kommt nicht ` +
    "auf die Einkaufsliste. Trotzdem planen?")) return;
  setLoading(true);
  try {
    state = await api("POST", `/api/slots/${swapSlotId}/swap`, {
      recipe_id: recipeId,
    });
    closeSwapModal();
    render();
    melden("Getauscht.");
  } catch (e) {
    melden("Nicht getauscht: " + e.message, "fehler");
  } finally {
    setLoading(false);
  }
}

// ---------------------------------------------------------------------------
// Adhoc Intake
// ---------------------------------------------------------------------------

function openAdhocModal() {
  document.getElementById("adhoc-modal").style.display = "flex";
  renderAdhocBody("manual");
}

function closeAdhocModal() {
  document.getElementById("adhoc-modal").style.display = "none";
}

function renderAdhocBody(tab) {
  const body = document.getElementById("adhoc-body");
  if (!body) return;

  const tabs = document.getElementById("adhoc-tab-btns");
  if (tabs) {
    tabs.querySelectorAll("button").forEach((b) => {
      b.classList.toggle("active", b.dataset.adhocTab === tab);
    });
  }

  if (tab === "recipe") {
    body.innerHTML = `
      <div class="adhoc-search">
        <input type="search" id="adhoc-recipe-search" placeholder="Rezept suchen …" aria-label="Rezept suchen" autocomplete="off">
      </div>
      <div id="adhoc-recipe-results" class="adhoc-results"></div>`;
    const input = document.getElementById("adhoc-recipe-search");
    if (input) {
      input.focus();
      input.addEventListener("input", debounce(searchAdhocRecipes, 300));
    }
  } else {
    body.innerHTML = `
      <div class="adhoc-form">
        <label for="adhoc-label">Bezeichnung *</label>
        <input type="text" id="adhoc-label" placeholder="z.B. Döner vom Imbiss">
        <label for="adhoc-kcal">Kalorien (kcal)</label>
        <input type="number" id="adhoc-kcal" placeholder="0" min="0" inputmode="decimal">
        <label for="adhoc-protein">Protein (g)</label>
        <input type="number" id="adhoc-protein" placeholder="0" min="0" inputmode="decimal">
        <label for="adhoc-carbs">Kohlenhydrate (g)</label>
        <input type="number" id="adhoc-carbs" placeholder="0" min="0" inputmode="decimal">
        <label for="adhoc-fat">Fett (g)</label>
        <input type="number" id="adhoc-fat" placeholder="0" min="0" inputmode="decimal">
        <button data-action="submit-adhoc-manual" style="margin-top:0.75rem">${icon("plus", 16)} Eintragen</button>
      </div>`;
    const labelInput = document.getElementById("adhoc-label");
    if (labelInput) labelInput.focus();
  }
}

function debounce(fn, ms) {
  let timer;
  return function (...args) {
    clearTimeout(timer);
    timer = setTimeout(() => fn.apply(this, args), ms);
  };
}

async function searchAdhocRecipes() {
  const q = document.getElementById("adhoc-recipe-search")?.value || "";
  const results = document.getElementById("adhoc-recipe-results");
  if (!results) return;
  if (q.length < 2) {
    results.innerHTML = '<p style="color:var(--fg-muted)">Mindestens 2 Zeichen eingeben...</p>';
    return;
  }
  try {
    const data = await api("GET", `/rezepte/search?q=${encodeURIComponent(q)}`);
    const recipes = data.recipes || data || [];
    if (!recipes.length) {
      results.innerHTML = '<p style="color:var(--fg-muted)">Keine Rezepte gefunden.</p>';
      return;
    }
    results.innerHTML = recipes.slice(0, 10).map((r) => {
      const n = r.nutrition_per_portion || r.nutrition || {};
      return `
        <div class="adhoc-recipe-item" data-action="submit-adhoc-recipe" data-recipe-id="${r.id}" role="button" tabindex="0">
          <strong>${escHtml(r.name)}</strong>
          <span class="meal-macros">${Math.round(n.kcal || 0)} kcal &middot; ${Math.round(n.protein_g || 0)}g P</span>
        </div>`;
    }).join("");
  } catch {
    results.innerHTML = '<p style="color:var(--fg-muted)">Suche fehlgeschlagen.</p>';
  }
}

async function submitAdhocRecipe(recipeId) {
  if (loading) return;
  setLoading(true);
  try {
    state = await api("POST", `/api/intake/log?target_date=${currentDate}`, {
      recipe_id: recipeId,
    });
    closeAdhocModal();
    render();
    melden("Eingetragen.");
  } catch (e) {
    melden("Nicht eingetragen: " + e.message, "fehler");
  } finally {
    setLoading(false);
  }
}

async function submitAdhocManual() {
  if (loading) return;
  const label = document.getElementById("adhoc-label")?.value?.trim();
  if (!label) { melden("Bitte eine Bezeichnung eingeben, zum Beispiel „Brezel vom Bäcker“.", "fehler"); document.getElementById("adhoc-label")?.focus(); return; }
  const kcal = parseFloat(document.getElementById("adhoc-kcal")?.value) || 0;
  const protein = parseFloat(document.getElementById("adhoc-protein")?.value) || 0;
  const carbs = parseFloat(document.getElementById("adhoc-carbs")?.value) || 0;
  const fat = parseFloat(document.getElementById("adhoc-fat")?.value) || 0;

  setLoading(true);
  try {
    state = await api("POST", `/api/intake/log?target_date=${currentDate}`, {
      label: label,
      nutrition: { kcal, protein_g: protein, carbs_g: carbs, fat_g: fat },
    });
    closeAdhocModal();
    render();
    melden("Eingetragen.");
  } catch (e) {
    melden("Nicht eingetragen: " + e.message, "fehler");
  } finally {
    setLoading(false);
  }
}

async function deleteAdhocIntake(intakeId) {
  if (loading) return;
  setLoading(true);
  try {
    state = await api("DELETE", `/api/intake/${intakeId}`);
    render();
    melden("Entfernt.");
  } catch (e) {
    melden("Nicht entfernt: " + e.message, "fehler");
  } finally {
    setLoading(false);
  }
}

function renderSwapGrid() {
  if (!swapCandidates) return;
  const grid = document.getElementById("swap-grid");
  const feasibleOnly = document.getElementById("filter-feasible").checked;
  const auchSaison = document.getElementById("filter-saison").checked;
  const suche = document.getElementById("swap-suche").value.trim().toLowerCase();

  // Die Suche findet jedes Gericht, auch nicht machbare und ausser Saison.
  let recipes = swapCandidates.recipes;
  let ausgeblendet = 0;
  if (suche) {
    recipes = recipes.filter((r) => r.name.toLowerCase().includes(suche));
  } else {
    if (feasibleOnly) recipes = recipes.filter((r) => r.feasible);
    if (!auchSaison) {
      const vorher = recipes.length;
      recipes = recipes.filter((r) => !r.ausser_saison?.length);
      ausgeblendet = vorher - recipes.length;
    }
  }
  const saisonHinweis = ausgeblendet
    ? `<p class="swap-saison-hinweis">${ausgeblendet} Gericht${ausgeblendet === 1 ? "" : "e"} außer Saison ausgeblendet.</p>`
    : "";

  if (!recipes.length) {
    const hint = suche
      ? "<p>Kein Gericht mit diesem Namen.</p>"
      : feasibleOnly
        ? "<p>Keine machbaren Rezepte. Deaktiviere den Filter, um alle zu sehen.</p>"
        : "<p>Keine Rezepte gefunden.</p>";
    grid.innerHTML = hint + saisonHinweis;
    return;
  }

  grid.innerHTML = saisonHinweis + recipes
    .map((r) => {
      const n = r.nutrition || {};
      const scoreBar = Math.round((r.score?.total || 0) * 100);
      const borderClass = r.feasible
        ? "swap-card-feasible"
        : "swap-card-infeasible";
      const missingText = r.missing_ingredients?.length
        ? `<div class="swap-missing">${r.missing_ingredients.length} fehlend</div>`
        : "";

      return `
      <div class="swap-card ${borderClass}" data-swap-recipe-id="${r.id}" role="button" tabindex="0">
        ${r.bild_url ? `<img class="swap-card-bild" src="${escHtml(r.bild_url)}" alt="" loading="lazy" width="400" height="300">` : ""}
        <div class="swap-card-name">${escHtml(r.name)}</div>
        <div class="swap-card-macros">
          ${icon("flame", 12)} ${Math.round(n.kcal || 0)} kcal &middot;
          ${Math.round(n.protein_g || 0)}g P &middot;
          ${Math.round(n.carbs_g || 0)}g K &middot;
          ${Math.round(n.fat_g || 0)}g F
        </div>
        <div class="swap-card-meta">
          <span>${icon("clock", 12)} ${r.cook_time_min} min</span>
          <span class="swap-score-badge">Score: ${scoreBar}%</span>
        </div>
        <div class="swap-score-bar-bg"><div class="swap-score-bar-fill" style="width:${scoreBar}%"></div></div>
        ${missingText}
        ${r.ausser_saison?.length ? `<div class="swap-saison">Außer Saison: ${escHtml(r.ausser_saison.join(", "))}</div>` : ""}
        ${r.tags?.length ? `<div class="swap-card-tags">${r.tags.map((t) => `<span class="badge">${escHtml(t)}</span>`).join("")}</div>` : ""}
      </div>`;
    })
    .join("");
}

// ---------------------------------------------------------------------------
// Render
// ---------------------------------------------------------------------------

function render() {
  if (!state) return;
  const app = document.getElementById("app");
  let body = "";
  if (activeTab === "plan") body = renderPlanTab();
  else if (activeTab === "stats") body = renderStatsTab();
  else body = renderCoachTab();

  app.innerHTML = `
    ${renderDateNav()}
    ${renderWeekView()}
    ${renderTabs()}
    ${body}
  `;
}

function renderTabs() {
  return `
    <div class="tab-bar">
      <button class="tab-btn ${activeTab === "plan" ? "active" : ""}" data-action="tab" data-tab="plan">${icon("utensils", 16)} Tagesplan</button>
      <button class="tab-btn ${activeTab === "coach" ? "active" : ""}" data-action="tab" data-tab="coach">${icon("clock", 16)} Coach</button>
      <button class="tab-btn ${activeTab === "stats" ? "active" : ""}" data-action="tab" data-tab="stats">${icon("bar-chart", 16)} Statistik</button>
    </div>`;
}

function renderCoachTab() {
  if (!dayCoachData) {
    setTimeout(loadDayCoach, 0);
    return `<section class="glass-card"><p style="color:var(--fg-muted)">Tagescoach wird geladen...</p></section>`;
  }
  if (dayCoachData.error) {
    return `<section class="glass-card" style="border-color:var(--red)"><p style="color:var(--red)">Tagescoach: ${escHtml(dayCoachData.error)}</p></section>`;
  }

  const c = dayCoachData;
  const remaining = c.remaining || {};
  const fitness = c.fitness || {};
  const plannedDay = fitness.planned_day || null;
  const workouts = fitness.workouts || [];
  const expiring = c.expiring || [];
  const dayStatus = c.day_status || {};

  const actionList = (c.actions || []).map((a) => `<li>${escHtml(a)}</li>`).join("");
  const timingList = (c.timing || []).map((t) => `
    <div class="coach-line">
      <span>${escHtml(t.label)}</span>
      <strong>${escHtml(t.text)}</strong>
    </div>`).join("");
  const expiringList = expiring.slice(0, 5).map((item) => {
    const name = item.product_name || item.name || "Vorrat";
    const amount = item.amount ?? item.quantity ?? "";
    const unit = item.unit || "";
    const expires = item.expires_at || item.expiry_date || item.best_before || "";
    return `<div class="coach-line"><span>${escHtml(name)}</span><strong>${escHtml(`${amount} ${unit}`.trim())}${expires ? ` · ${escHtml(expires)}` : ""}</strong></div>`;
  }).join("");

  return `
    <section class="coach-hero">
      <div>
        <div class="coach-kicker">${formatDate(c.date)} · ${escHtml(DAYTYPE_LABELS[c.day_type] || c.day_type || "Tag")}</div>
        <h2>${escHtml(dayStatus.status_label || "Tagesplan")}</h2>
        <p>${escHtml(dayStatus.message || "Makros, Training und Vorrat sind zusammengeführt.")}</p>
      </div>
      <div class="coach-score">
        <span>${Math.round((c.planned_coverage || 0) * 100)}%</span>
        <small>Planabdeckung</small>
      </div>
    </section>

    <section class="coach-grid">
      <div class="glass-card coach-card">
        <h3>Restbudget</h3>
        <div class="coach-metrics">
          <div><strong>${Math.round(remaining.kcal || 0)}</strong><span>kcal</span></div>
          <div><strong>${Math.round(remaining.protein_g || 0)}g</strong><span>Protein</span></div>
          <div><strong>${Math.round(remaining.carbs_g || 0)}g</strong><span>Kohlenhydrate</span></div>
          <div><strong>${Math.round(remaining.fat_g || 0)}g</strong><span>Fett</span></div>
        </div>
      </div>

      <div class="glass-card coach-card">
        <h3>Training</h3>
        ${fitness.reachable ? `
          <p>${plannedDay ? escHtml(plannedDay.name) : "Kein Training im aktiven Plan für diesen Tag."}</p>
          <p style="color:var(--fg-muted)">${workouts.length ? `${workouts.length} Workout-Eintrag${workouts.length === 1 ? "" : "e"} heute` : "Noch kein Workout erfasst."}</p>
        ` : `<p style="color:var(--fg-muted)">Fitness ist nicht erreichbar.</p>`}
      </div>

      <div class="glass-card coach-card">
        <h3>Nächste Schritte</h3>
        <ul class="coach-actions">${actionList}</ul>
      </div>

      <div class="glass-card coach-card">
        <h3>Timing</h3>
        ${timingList || `<p style="color:var(--fg-muted)">Kein besonderes Timing nötig.</p>`}
      </div>

      <div class="glass-card coach-card coach-wide">
        <h3>Ablaufende Vorräte</h3>
        ${expiringList || `<p style="color:var(--fg-muted)">Keine kritischen Vorräte in den nächsten 3 Tagen.</p>`}
      </div>
    </section>`;
}

function renderPlanTab() {
  return `
    ${renderDayStatus()}
    ${renderProgress()}
    ${renderSlots()}
    ${renderAdhocIntakes()}
    ${renderSupplements()}
    ${renderNutrientDeficits()}
    ${renderStockIndicator()}
  `;
}

function renderDayStatus() {
  const ds = state.day_status;
  if (!ds) return "";

  const statusColors = {
    on_track: "var(--status-supports)",
    attention: "var(--status-attention)",
    at_risk: "var(--status-problem)",
  };
  const statusColor = statusColors[ds.status] || "var(--fg-muted)";

  let nextMealHtml = "";
  if (ds.next_meal) {
    const nm = ds.next_meal;
    const gc = nm.goal_contribution || {};
    const badges = [];
    if (gc.protein_label) badges.push(`<span class="goal-badge goal-badge-protein">${escHtml(gc.protein_label)}</span>`);
    if (gc.carb_status && gc.carb_status !== "ok") badges.push(`<span class="goal-badge goal-badge-carb">${escHtml("Kohlenh. " + gc.carb_status)}</span>`);
    if (gc.fat_status && gc.fat_status !== "ok") badges.push(`<span class="goal-badge goal-badge-fat">${escHtml("Fett " + gc.fat_status)}</span>`);

    nextMealHtml = `
      <div class="next-meal-card">
        <div class="next-meal-header">
          <span class="next-meal-label">${escHtml(nm.slot_label)}</span>
          <span class="next-meal-badges">${badges.join("")}</span>
        </div>
        <div class="next-meal-name">${escHtml(nm.recipe_name)}</div>
        <div class="next-meal-reason">${escHtml(nm.reason)}</div>
        <div class="next-meal-actions">
          <button class="btn-confirm-meal" data-action="commit" data-slot-id="${nm.slot_id}">${icon("check-circle", 16)} Bestätigen</button>
          <button class="btn-swap-icon" data-action="swap" data-slot-id="${nm.slot_id}" title="Tauschen">${icon("refresh-cw", 16)}</button>
        </div>
      </div>`;
  }

  return `
    <section class="day-status-header" style="--status-color:${statusColor}">
      <div class="day-status-top">
        <span class="day-status-badge" style="background:${statusColor}"></span>
        <span class="day-status-label">${escHtml(ds.status_label)}</span>
      </div>
      <div class="day-status-remaining">
        <div class="day-status-number">
          <span class="day-status-value">${Math.round(ds.remaining_kcal)}</span>
          <span class="day-status-unit">kcal</span>
        </div>
        <div class="day-status-number">
          <span class="day-status-value">${Math.round(ds.remaining_protein_g)}</span>
          <span class="day-status-unit">g Protein</span>
        </div>
      </div>
      <div class="day-status-message">${escHtml(ds.message)}</div>
      ${nextMealHtml}
    </section>`;
}

function renderNutrientDeficits() {
  const deficits = state.nutrient_deficits || [];
  if (!deficits.length) return "";

  const items = deficits.map((d) => {
    const pct = Math.round(d.deficit_pct * 100);
    const solutions = [];
    if (d.food_solution) solutions.push(d.food_solution);
    if (d.supplement_solution) solutions.push(d.supplement_solution);
    return `
      <div class="deficit-item">
        <div class="deficit-header">
          <span class="deficit-label">${escHtml(d.nutrient_label)}</span>
          <span class="deficit-pct">${pct}% unter Ziel</span>
        </div>
        ${solutions.length ? `<div class="deficit-solution">${escHtml(solutions.join(" oder "))}</div>` : ""}
      </div>`;
  }).join("");

  return `
    <section class="deficit-section">
      <h2>${icon("alert-triangle", 18)} Nährstoff-Defizite</h2>
      <div class="deficit-card">${items}</div>
    </section>`;
}

function renderDateNav() {
  const isToday = currentDate === todayStr();
  return `
    <div class="date-nav">
      <button class="date-nav-btn" data-nav-shift="-1" aria-label="Vorheriger Tag">${icon("chevron-left", 18)}</button>
      <span class="date-nav-label">${formatDate(currentDate)}</span>
      <button class="date-nav-btn" data-nav-shift="1" aria-label="Nächster Tag">${icon("chevron-right", 18)}</button>
      ${!isToday ? `<button class="date-nav-today" data-nav-today="1">Heute</button>` : ""}
    </div>`;
}

function renderWeekView() {
  const days = state.days || [];
  if (!days.length) return "";

  const today = todayStr();

  const dayCells = days
    .map((day) => {
      const isoDate = day.date;
      const isToday = isoDate === today;
      const isSelected = isoDate === currentDate;
      // Einkauf noetig (sieben Tage Essen im Haus), keine Warnung mehr.
      const hasWarning = day.slots.some(
        (s) => s.feasibility_status === "infeasible"
      );

      let cls = "week-day";
      if (isToday) cls += " week-day-today";
      if (isSelected) cls += " week-day-selected";
      if (hasWarning) cls += " week-day-warning";

      const dayTypeLabel = DAYTYPE_LABELS[day.day_type] || day.day_type;
      const dayTypeClass = `week-daytype week-daytype-${day.day_type}`;

      const dots = day.slots
        .map((s) => {
          const color = getMealDotColor(s.slot_label);
          const eaten = s.status === "eaten" ? " week-dot-eaten" : "";
          return `<span class="week-dot${eaten}" style="background:${color}"></span>`;
        })
        .join("");

      return `
        <div class="${cls}" data-nav-date="${isoDate}" role="button" tabindex="0"
          aria-label="${formatWeekday(isoDate)} ${formatShortDate(isoDate)}, ${escHtml(dayTypeLabel.replace("\u00ad", ""))}${hasWarning ? ", Einkauf nötig" : ""}"${isSelected ? ' aria-current="date"' : ""}>
          <div class="week-day-name">${formatWeekday(isoDate)}</div>
          <div class="week-day-date">${formatShortDate(isoDate)}</div>
          <div class="${dayTypeClass}">${escHtml(dayTypeLabel)}</div>
          <div class="week-dots">${dots}</div>
        </div>`;
    })
    .join("");

  return `
    <section class="week-section">
      <div class="week-grid">${dayCells}</div>
    </section>`;
}

function renderProgress() {
  const t = state.targets;
  const eaten = state.intake_totals;
  const planned = state.planned_totals;

  const macros = [
    { label: "Kalorien", key: "kcal", unit: "kcal" },
    { label: "Protein", key: "protein_g", unit: "g" },
    { label: "Kohlenhydrate", key: "carbs_g", unit: "g" },
    { label: "Fett", key: "fat_g", unit: "g" },
  ];

  function makeBar(m) {
    const target = t[m.key] || 0;
    const eat = eaten[m.key] || 0;
    const plan = planned[m.key] || 0;
    const eatPct = pct(eat, target);
    const planPct = pct(eat + plan, target);
    const totalPct = pct(eat + plan, target);
    // Semantic fill class based on total coverage
    let fillClass;
    if (eatPct > 110) fillClass = "over";
    else if (eatPct >= 90) fillClass = "done";
    else if (totalPct >= 85) fillClass = "supports";
    else if (totalPct >= 70) fillClass = "attention";
    else fillClass = "problem";

    return `
    <div class="progress-row">
      <div class="progress-label">${m.label}</div>
      <div class="progress-bar-wrap">
        <div class="progress-bar-bg">
          <div class="progress-bar-planned" style="width:${clamp(planPct, 0, 100)}%"></div>
          <div class="progress-bar-fill ${fillClass}" style="width:${clamp(eatPct, 0, 100)}%"></div>
        </div>
      </div>
      <div class="progress-numbers">${Math.round(eat)}${target ? ` / ${Math.round(target)}` : ""} ${m.unit}</div>
    </div>`;
  }

  const macroRows = macros.map(makeBar).join("");

  // Micro nutrients
  const micros = [
    { label: "Eisen", key: "iron_mg", unit: "mg", target: 10 },
    { label: "Zink", key: "zinc_mg", unit: "mg", target: 10 },
    { label: "Magnesium", key: "magnesium_mg", unit: "mg", target: 400 },
    { label: "Vitamin C", key: "vitamin_c_mg", unit: "mg", target: 100 },
    { label: "Vitamin D", key: "vitamin_d_iu", unit: "IU", target: 1000 },
    { label: "Omega-3", key: "omega3_g", unit: "g", target: 2 },
    { label: "Calcium", key: "calcium_mg", unit: "mg", target: 1000 },
  ];

  const supps = state.supplements || [];
  const hasSupplementNutrition = supps.some(s => s.nutrition != null);
  const hasMicros = hasSupplementNutrition || micros.some((m) => (eaten[m.key] || 0) > 0 || (planned[m.key] || 0) > 0);

  let microHtml = "";
  if (hasMicros) {
    const microRows = micros.map((m) => {
      const eat = eaten[m.key] || 0;
      const plan = planned[m.key] || 0;
      const ref = m.target;
      const eatPct = pct(eat, ref);
      const planPct = pct(eat + plan, ref);
      const fillClass = eatPct > 110 ? "over" : eatPct >= 90 ? "done" : "";
      return `
      <div class="progress-row">
        <div class="progress-label">${m.label}</div>
        <div class="progress-bar-wrap">
          <div class="progress-bar-bg">
            <div class="progress-bar-planned" style="width:${clamp(planPct, 0, 100)}%"></div>
            <div class="progress-bar-fill ${fillClass}" style="width:${clamp(eatPct, 0, 100)}%"></div>
          </div>
        </div>
        <div class="progress-numbers">${eat.toFixed(1)} / ${ref} ${m.unit}</div>
      </div>`;
    }).join("");

    microHtml = `
      <details class="micro-details">
        <summary>Mikros</summary>
        ${microRows}
      </details>`;
  }

  return `
    <section>
      <details open class="progress-details">
        <summary><h2 style="display:inline">${icon("flame", 18)} Tagesfortschritt</h2></summary>
        <div class="progress-section">
          ${macroRows}
          <p class="progress-legend">
            <span class="legend-eaten"></span> Gegessen
            <span class="legend-planned"></span> Geplant
          </p>
          ${microHtml}
        </div>
      </details>
    </section>`;
}

function renderSlots() {
  const slots = state.slots || [];

  let cards = "";
  if (slots.length) {
    cards = slots
      .map((s) => {
        const eatenClass = s.status === "eaten" ? "eaten" : "";
        const statusClass = `status-${s.status}`;
        const statusLabel = STATUS_LABELS[s.status] || s.status;
        const dotColor = getMealDotColor(s.slot_label);
        const mealAttr = getMealDataAttr(s.slot_label);

        // Feasibility + slot status classes
        let feasClass = "";
        const ausserSaison = (s.missing_ingredients || []).some((m) => m.ausser_saison);
        if (s.feasibility_status === "infeasible") feasClass = ausserSaison ? "meal-infeasible" : "meal-einkauf";
        else if (s.feasibility_status === "partial") feasClass = "meal-partial";

        const slotStatusClass = s.slot_status ? `slot-${s.slot_status}` : "";

        const haushalt = state.haushalt_personen || 1;
        const personen = s.personen || 1;
        const personenText = (n) => n === 1 ? "nur ich" : (n === haushalt ? `für ${n} (Haushalt)` : `für ${n}`);
        const personenKnopf = s.status === "eaten"
          ? `<span class="personen-badge">${personen === 1 ? "nur ich" : "für " + personen}</span>`
          : `<select class="personen-badge personen-knopf" data-action-change="personen" data-slot-id="${s.id}" title="Für wie viele?" aria-label="Für wie viele Personen">
               ${[1, 2, 3, 4, 5, 6, 7, 8].map((n) => `<option value="${n}" ${n === personen ? "selected" : ""}>${personenText(n)}</option>`).join("")}
             </select>`;

        // Pin badge
        // Fixiert: beim Neuplanen bleibt das Gericht stehen. Vor dem Essen umschaltbar.
        const pinBadge = s.status === "eaten"
          ? (s.pinned ? `<span class="pin-badge" title="Fixiert">${icon("pin", 12)}</span>` : "")
          : s.recipe
            ? `<button class="pin-badge pin-knopf${s.pinned ? " pin-an" : ""}" data-action="pin" data-slot-id="${s.id}" data-an="${s.pinned ? 0 : 1}" title="${s.pinned ? "Fixiert, zum Lösen tippen" : "Fixieren, bleibt beim Neuplanen"}" aria-pressed="${s.pinned ? "true" : "false"}">${icon("pin", 12)}</button>`
            : "";

        // Slot status badge
        const slotStatusBadges = {
          optimal: '<span class="slot-badge slot-badge-optimal">optimal</span>',
          replace_recommended: '<span class="slot-badge slot-badge-replace">Tausch empfohlen</span>',
        };
        const slotBadge = s.status !== "eaten" && s.slot_status ? (slotStatusBadges[s.slot_status] || "") : "";

        let recipeHtml = "<em style=\"color:var(--fg-muted)\">Kein Rezept geplant</em>";
        if (s.recipe) {
          const n = s.recipe.nutrition || {};
          const instrHtml = s.recipe.instructions
            ? `<details class="meal-instructions"><summary>Zubereitung</summary><p>${escHtml(s.recipe.instructions)}</p></details>`
            : "";

          // Goal contribution badges
          const gc = s.goal_contribution || {};
          let goalBadges = "";
          if (s.status !== "eaten" && gc) {
            const badges = [];
            if (gc.protein_label) badges.push(`<span class="goal-badge goal-badge-protein">${escHtml(gc.protein_label)}</span>`);
            if (gc.carb_status === "hoch") badges.push('<span class="goal-badge goal-badge-carb-high">Kohlenh. hoch</span>');
            else if (gc.carb_status === "niedrig") badges.push('<span class="goal-badge goal-badge-carb-low">Kohlenh. niedrig</span>');
            if (gc.fat_status === "am Limit") badges.push('<span class="goal-badge goal-badge-fat-limit">Fett am Limit</span>');
            goalBadges = `<div class="goal-badges">${badges.join("")}</div>`;
          }

          // Bild links, Text rechts: das Gericht erkennt man schneller am Bild
          // als am Namen. Der Link fuehrt zur Rezeptseite mit den Zutaten.
          const bild = s.recipe.bild_url
            ? `<a class="meal-bild" href="/rezepte/${s.recipe.id}" tabindex="-1" aria-hidden="true"><img src="${escHtml(s.recipe.bild_url)}" alt="" loading="lazy" width="400" height="300"></a>`
            : "";
          recipeHtml = `
          ${bild}
          <div class="meal-recipe-text">
          <strong><a class="meal-name" href="/rezepte/${s.recipe.id}">${escHtml(s.recipe.name)}</a></strong>
          ${goalBadges}
          <span class="meal-macros">
            ${icon("flame", 13)} ${Math.round(n.kcal || 0)} kcal &middot;
            ${Math.round(n.protein_g || 0)}g P &middot;
            ${Math.round(n.carbs_g || 0)}g K &middot;
            ${Math.round(n.fat_g || 0)}g F
          </span>
          ${instrHtml}
          </div>`;
        }

        // Missing ingredients warning
        let warningHtml = "";
        if (s.missing_ingredients && s.missing_ingredients.length > 0) {
          const items = s.missing_ingredients
            .map(
              (m) =>
                `${escHtml(m.name)}: ${m.available}/${m.needed} ${escHtml(m.unit)}` +
                (m.ausser_saison ? " (außer Saison, wird nicht eingekauft)" : "")
            )
            .join(", ");
          const titel = ausserSaison
            ? `${icon("alert-triangle", 14)} <span>${s.missing_ingredients.length} Zutat(en) fehlen</span>`
            : `${icon("shopping-cart", 14)} <span>Wird eingekauft: ${s.missing_ingredients.length} Zutat(en)</span>`;
          warningHtml = `
            <div class="missing-ingredients${ausserSaison ? "" : " missing-einkauf"}">
              ${titel}
              <div class="missing-details">${items}</div>
            </div>`;
        }

        let actions = "";
        if (s.status === "eaten" && s.recipe) {
          actions = renderRueckmeldung(s);
        } else if (s.status !== "eaten") {
          if (s.slot_status === "replace_recommended") {
            actions = `
            <div class="meal-actions">
              <button class="btn-swap-primary" data-action="swap" data-slot-id="${s.id}">${icon("refresh-cw", 14)} Alternative wählen</button>
            </div>`;
          } else {
            actions = `
            <div class="meal-actions">
              ${s.recipe ? `<button class="btn-confirm-meal" data-action="commit" data-slot-id="${s.id}">${icon("check-circle", 14)} Gegessen</button>` : ""}
              <button class="btn-swap-icon" data-action="swap" data-slot-id="${s.id}" title="Tauschen">${icon("refresh-cw", 14)}</button>
            </div>`;
          }
        }

        return `
        <div class="meal-card ${eatenClass} ${feasClass} ${slotStatusClass}" data-meal="${mealAttr}">
          <div class="meal-header">
            <span class="meal-type"><span class="meal-dot" style="background:${dotColor}"></span> ${escHtml(s.slot_label)} ${personenKnopf} ${pinBadge} ${slotBadge}</span>
            <span class="meal-status ${statusClass}">${statusLabel}</span>
          </div>
          <div class="meal-recipe${s.recipe && s.recipe.bild_url ? " mit-bild" : ""}">${recipeHtml}</div>
          ${warningHtml}
          ${actions}
        </div>`;
      })
      .join("");
  } else {
    cards = '<p style="color:var(--fg-muted)">Keine Mahlzeiten für diesen Tag.</p>';
  }

  return `
    <section>
      <h2>${icon("utensils", 18)} Mahlzeiten</h2>
      <div class="meal-slots">${cards}</div>
      <div style="display:flex;gap:0.5rem;margin-top:0.75rem;flex-wrap:wrap">
        <button data-action="replan" class="btn-secondary">${icon("refresh-cw", 16)} Neu planen</button>
        <button data-action="open-adhoc" class="btn-secondary">${icon("plus", 16)} Mahlzeit eintragen</button>
      </div>
    </section>`;
}

function renderAdhocIntakes() {
  const intakes = state.adhoc_intakes || [];
  if (!intakes.length) return "";

  const cards = intakes.map((item) => {
    const n = item.nutrition || {};
    return `
      <div class="meal-card adhoc-card">
        <div class="meal-header">
          <span class="meal-type"><span class="meal-dot" style="background:var(--yellow)"></span> Außerplanmäßig</span>
        </div>
        <div class="meal-recipe">
          <strong>${escHtml(item.label || "Unbenannt")}</strong>
          <span class="meal-macros">
            ${Math.round(n.kcal || 0)} kcal &middot; ${Math.round(n.protein_g || 0)}g P
          </span>
        </div>
        <div class="meal-actions">
          <button class="btn-danger" data-action="delete-intake" data-intake-id="${item.id}">${icon("x", 14)} Entfernen</button>
        </div>
      </div>`;
  }).join("");

  return `<div class="meal-slots" style="margin-top:0.5rem">${cards}</div>`;
}

function renderSupplements() {
  const supps = state.supplements || [];
  if (!supps.length) return "";

  const morgens = supps.filter((s) => s.timing === "morgens");
  const abends = supps.filter((s) => s.timing === "abends");

  function renderGroup(label, items) {
    if (!items.length) return "";
    const pills = items
      .map((s) => {
        const takenClass = s.taken_today ? "supplement-pill taken" : "supplement-pill";
        const condClass = s.category === "conditional" && s.hint ? " supplement-pill-conditional" : "";
        const hintHtml = s.hint ? `<span class="supplement-hint">${escHtml(s.hint)}</span>` : "";
        return `
          <label class="${takenClass}${condClass}" data-supplement-id="${s.id}">
            <input type="checkbox" ${s.taken_today ? "checked" : ""} data-action="toggle-supplement" data-supplement-id="${s.id}">
            <span class="supplement-pill-name">${escHtml(s.name)}</span>
            <span class="supplement-pill-dose">${escHtml(s.dose)}</span>
            ${hintHtml}
          </label>`;
      })
      .join("");
    return `
      <div class="supplement-group">
        <div class="supplement-timing">${escHtml(label)}</div>
        <div class="supplement-stack">${pills}</div>
      </div>`;
  }

  // Supplement hints summary
  const hints = state.supplement_hints || [];
  let hintsHtml = "";
  if (hints.length) {
    hintsHtml = `
      <div class="supplement-hints-banner">
        ${icon("alert-triangle", 14)} ${hints.map((h) => escHtml(h)).join(" &middot; ")}
      </div>`;
  }

  return `
    <section class="supplement-section">
      <h2>${icon("plus", 18)} Supplements</h2>
      ${hintsHtml}
      <div class="supplement-card">
        ${renderGroup("Morgens", morgens)}
        ${renderGroup("Abends", abends)}
      </div>
    </section>`;
}

function renderStockIndicator() {
  if (!state.days_of_food_belastbar) {
    const grund = state.days_of_food_grund || "Keine Angabe verfügbar.";
    return `
    <section class="stock-indicator">
      <h2>${icon("shopping-cart", 18)} Vorrat</h2>
      <div class="stock-bar-wrap">
        <div class="stock-label stock-label-unbekannt">Reichweite unbekannt</div>
        <div class="stock-grund">${escHtml(grund)}</div>
      </div>
    </section>`;
  }

  const days = state.days_of_food || 0;
  const maxDays = 10;
  const fillPct = clamp(Math.round((days / maxDays) * 100), 0, 100);
  let barColor = "var(--green)";
  if (days < 3) barColor = "var(--red)";
  else if (days < 5) barColor = "var(--yellow)";

  return `
    <section class="stock-indicator">
      <h2>${icon("shopping-cart", 18)} Vorrat</h2>
      <div class="stock-bar-wrap">
        <div class="stock-label">~${days.toFixed(1)} Tage</div>
        <div class="stock-bar-bg">
          <div class="stock-bar-fill" style="width:${fillPct}%;background:${barColor}"></div>
        </div>
      </div>
    </section>`;
}

// ---------------------------------------------------------------------------
// Stats Tab
// ---------------------------------------------------------------------------

function renderStatsTab() {
  if (statsError) {
    return `
      <section class="glass-card" style="border-color:var(--red)">
        <p style="color:var(--red)">Statistik konnte nicht geladen werden: ${escHtml(statsError)}</p>
        <button class="btn-secondary" data-action="stats-retry" style="margin-top:0.75rem">Erneut versuchen</button>
      </section>`;
  }
  if (!statsData) {
    loadStats();
    return '<section><p style="color:var(--fg-muted)">Lade Statistik...</p></section>';
  }

  const maxKcal = Math.max(...statsData.days.map((d) => d.kcal), 1);

  const bars = statsData.days.map((d) => {
    const hPct = Math.round((d.kcal / maxKcal) * 100);
    const dateLabel = formatShortDate(d.date);
    const weekday = formatWeekday(d.date);
    return `
      <div class="stats-bar-col" role="img" aria-label="${weekday} ${dateLabel}: ${Math.round(d.kcal)} kcal, ${Math.round(d.protein_g)} g Protein" title="${weekday} ${dateLabel}: ${Math.round(d.kcal)} kcal, ${Math.round(d.protein_g)}g P">
        <div class="stats-bar" style="height:${hPct}%"></div>
        <div class="stats-bar-label">${weekday}</div>
      </div>`;
  }).join("");

  return `
    <section>
      <div class="stats-period-toggle">
        <button class="${statsPeriod === 7 ? "active" : ""}" data-action="stats-period" data-period="7">7 Tage</button>
        <button class="${statsPeriod === 30 ? "active" : ""}" data-action="stats-period" data-period="30">30 Tage</button>
      </div>
      <div class="stats-summary">
        <div class="stats-summary-item">
          <span class="stats-summary-value">${Math.round(statsData.avg_kcal)}</span>
          <span class="stats-summary-label">kcal/Tag</span>
        </div>
        <div class="stats-summary-item">
          <span class="stats-summary-value">${Math.round(statsData.avg_protein_g)}g</span>
          <span class="stats-summary-label">Protein/Tag</span>
        </div>
      </div>
      <div class="stats-chart">${bars}</div>
    </section>`;
}

// ---------------------------------------------------------------------------
// Event delegation
// ---------------------------------------------------------------------------

document.addEventListener("change", (e) => {
  const personenWahl = e.target.closest("[data-action-change='personen']");
  if (personenWahl) {
    personenSetzen(Number(personenWahl.dataset.slotId), Number(personenWahl.value));
    return;
  }
  const suppToggle = e.target.closest("[data-action='toggle-supplement']");
  if (suppToggle) {
    e.preventDefault();
    toggleSupplement(Number(suppToggle.dataset.supplementId));
  }
});

document.addEventListener("click", (e) => {
  const btn = e.target.closest("[data-action]");
  if (btn) {
    const action = btn.dataset.action;
    const slotId = btn.dataset.slotId;
    if (action === "replan") replanDay();
    else if (action === "swap") openSwapModal(Number(slotId));
    else if (action === "commit") commitSlot(Number(slotId));
    else if (action === "pin") pinSetzen(Number(slotId), btn.dataset.an === "1");
    else if (action === "personen") personenSetzen(Number(slotId), Number(btn.dataset.personen));
    else if (action === "rueckmeldung") rueckmeldungSenden(Number(slotId), Number(btn.dataset.recipeId), btn.dataset.wert);
    else if (action === "toggle-supplement") return; // handled by change event
    else if (action === "tab") {
      activeTab = btn.dataset.tab;
      statsData = null;
      statsError = null;
      if (activeTab === "coach") dayCoachData = null;
      render();
    }
    else if (action === "open-adhoc") openAdhocModal();
    else if (action === "adhoc-tab") renderAdhocBody(btn.dataset.adhocTab);
    else if (action === "submit-adhoc-manual") submitAdhocManual();
    else if (action === "submit-adhoc-recipe") submitAdhocRecipe(Number(btn.dataset.recipeId));
    else if (action === "delete-intake") deleteAdhocIntake(Number(btn.dataset.intakeId));
    else if (action === "stats-period") {
      statsPeriod = Number(btn.dataset.period);
      statsData = null;
      statsError = null;
      render();
    }
    else if (action === "reload") loadDashboard(btn.dataset.date || currentDate);
    else if (action === "stats-retry") {
      statsData = null;
      statsError = null;
      render();
    }
    return;
  }

  const navDate = e.target.closest("[data-nav-date]");
  if (navDate) {
    loadDashboard(navDate.dataset.navDate);
    return;
  }

  const navShift = e.target.closest("[data-nav-shift]");
  if (navShift) {
    loadDashboard(shiftDate(currentDate, Number(navShift.dataset.navShift)));
    return;
  }

  const navToday = e.target.closest("[data-nav-today]");
  if (navToday) {
    loadDashboard(todayStr());
    return;
  }

  const swapCard = e.target.closest("[data-swap-recipe-id]");
  if (swapCard) {
    doSwap(Number(swapCard.dataset.swapRecipeId));
    return;
  }

  // Tippen neben das Fenster schliesst es, wie Esc.
  if (e.target.id === "swap-modal") closeSwapModal();
  else if (e.target.id === "adhoc-modal") closeAdhocModal();
});

document.addEventListener("keydown", (e) => {
  // Karten und Wochentage sind keine <button>, sollen aber mit Enter und
  // Leertaste gehen wie einer (role="button" + tabindex).
  if ((e.key === "Enter" || e.key === " ") && e.target.matches?.('[role="button"][tabindex="0"]')) {
    e.preventDefault();
    e.target.click();
    return;
  }
  if (e.key === "Escape") {
    const swapModal = document.getElementById("swap-modal");
    if (swapModal && swapModal.style.display !== "none") {
      closeSwapModal();
      return;
    }
    const adhocModal = document.getElementById("adhoc-modal");
    if (adhocModal && adhocModal.style.display !== "none") {
      closeAdhocModal();
      return;
    }
  }
});

// ---------------------------------------------------------------------------
// Init
// ---------------------------------------------------------------------------

document.addEventListener("DOMContentLoaded", () => {
  // SPA dashboard init
  if (document.getElementById("app")) {
    loadDashboard(todayStr());
  }
});

import "./style.css";
import { HomeViewer, type UpgradeState } from "./viewer.ts";

type Home = any;

const app = document.querySelector<HTMLDivElement>("#app")!;
app.innerHTML = `
  <div class="shell">
    <header>
      <h1>Measured Home</h1>
      <form id="addr-form">
        <input id="address" type="text" value="" placeholder="East Austin street address" />
        <button type="submit">Resolve dwelling</button>
        <button class="secondary" type="button" id="validate-btn">Run validation pack</button>
      </form>
    </header>
    <div class="status" id="status">Enter an East Austin single-family or townhome address. The first resolve downloads public records and may take a minute.</div>
    <div class="layout">
      <aside class="panel" id="left"></aside>
      <div id="viewport"></div>
      <aside class="panel right" id="right"></aside>
    </div>
  </div>
`;

const statusEl = document.getElementById("status")!;
const left = document.getElementById("left")!;
const right = document.getElementById("right")!;
const viewer = new HomeViewer(document.getElementById("viewport")!);

let home: Home | null = null;
const upgrades: UpgradeState = {
  solar_kw: 0,
  battery_kwh: 0,
  water_gal: 40,
  food_kcal: 20000,
  hydroponics_m2: 0,
  bunker: false,
  generator_kw: 0,
};

viewer.onPlace = (kind) => {
  if (kind === "solar") upgrades.solar_kw = Math.min((home?.reconstruction?.areas?.usable_roof_m2?.value || 30) / 5.5, upgrades.solar_kw + 1.2);
  if (kind === "battery") upgrades.battery_kwh += 5;
  if (kind === "bunker") upgrades.bunker = true;
  if (kind === "hydroponics") upgrades.hydroponics_m2 += 2;
  viewer.renderUpgrades(upgrades);
  renderRight();
};

function setStatus(text: string) {
  statusEl.textContent = text;
}

function q(obj: any): string {
  if (!obj) return "—";
  if (typeof obj !== "object") return String(obj);
  if ("value" in obj) return `${obj.value ?? "—"} ${obj.unit ?? ""}`.trim();
  return JSON.stringify(obj);
}

function renderLeft() {
  if (!home) {
    left.innerHTML = `<p class="muted">No dwelling loaded.</p>`;
    return;
  }
  const r = home.reconstruction;
  left.innerHTML = `
    <h2>Resolved site</h2>
    <div class="kv">
      <span>Matched</span><span>${home.geocode.matched_address}</span>
      <span>Rooftop source</span><span>${home.rooftop.source}</span>
      <span>Dwelling</span><span>${home.structure.dwelling_type.kind}</span>
      <span>Structure</span><span>${home.structure.address || home.structure.id}</span>
      <span>Parcel</span><span>${home.parcel.parcel_id || "unresolved"}</span>
      <span>Parcel situs</span><span>${home.parcel.situs_address || "—"}</span>
      <span>Assessor living</span><span>${home.assessor?.living_sqft ? home.assessor.living_sqft + " sqft" : "unresolved"}</span>
      <span>Year built</span><span>${home.assessor?.year_built || "unresolved"}</span>
      <span>Assessor stories</span><span>${home.assessor?.stories || "—"}</span>
      <span>Flood zone</span><span>${home.hazards?.flood?.zone || home.hazards?.flood?.error || "unmapped"}</span>
      <span>NRI</span><span>${home.hazards.nri.rating || "—"}</span>
      <span>Weather</span><span>${home.weather.name}</span>
      <span>NPA</span><span>${home.npa || home.geocode?.jurisdiction?.PLANNING_AREA_NAME || "—"}</span>
      <span>LiDAR</span><span>${home.lidar.selected_title || "none"}</span>
      <span>Model</span><span>${r.lod}${r.fallback ? " fallback" : ""}</span>
      <span>Roof residual</span><span>${r.roof_residual_rmse_m == null ? "not published" : r.roof_residual_rmse_m + " m"}</span>
    </div>
    <p class="note">${(home.structure.dwelling_type.reasons || []).join(" ")}</p>
    <h2>Measured quantities</h2>
    <div class="kv">
      <span>Footprint</span><span>${q(r.areas.footprint_m2)}</span>
      <span>Living area</span><span>${q(r.areas.living_m2)}</span>
      <span>Roof</span><span>${q(r.areas.roof_m2)}</span>
      <span>Usable roof</span><span>${q(r.areas.usable_roof_m2)}</span>
      <span>Pitch</span><span>${r.pitch_deg} deg</span>
      <span>Azimuth</span><span>${r.azimuth_deg} deg</span>
      <span>Stories</span><span>${r.stories}</span>
      <span>Yard</span><span>${q(r.areas.yard_m2)}</span>
      <span>Driveway</span><span>${(r.site?.driveway || []).length ? (r.site.driveway.length + " polygon(s)") : "omitted"}</span>
      <span>Sidewalk</span><span>${(r.site?.sidewalk || []).length ? (r.site.sidewalk.length + " polygon(s)") : "omitted"}</span>
      <span>Deck</span><span>${(r.site?.deck || []).length ? (r.site.deck.length + " supported") : "omitted"}</span>
      <span>Fence</span><span>${(r.site?.fence || []).length ? (r.site.fence.length + " line(s)") : "omitted"}</span>
    </div>
    <p class="note">${r.areas.footprint_m2.source}. ${r.areas.footprint_m2.uncertainty}</p>
    <p class="note">${r.mesh_note || ""}</p>
    <p class="note">Living area: ${r.areas.living_m2.source}. ${r.areas.living_m2.uncertainty}</p>
    ${(r.omissions || []).length ? `<h2>Omissions and fallbacks</h2>${r.omissions.map((item: string) => `<p class="note">${item}</p>`).join("")}` : ""}
    <h2>Orthophoto overlay</h2>
    <img class="ortho" alt="NAIP orthophoto with parcel, walls, ridges, driveway, and sidewalk overlay" src="/api/homes/${home.id}/orthophoto-overlay" />
    <p class="note">Blue parcel, red wall outline, gray driveway, light sidewalk, white ridges, yellow downslope azimuth. Compare with the aerial photo.</p>
    <img class="ortho" alt="USGS NAIP orthophoto of the resolved dwelling" src="/api/homes/${home.id}/orthophoto" />
  `;
}

function renderRight() {
  const maxSolar = home ? (home.reconstruction.areas.usable_roof_m2.value / 5.5).toFixed(1) : "—";
  right.innerHTML = `
    <h2>Place upgrades</h2>
    <p class="muted">Click a catalog item, then click the lot. Roof area limits solar to ${maxSolar} kW.</p>
    <div class="place-row">
      <button data-place="solar">Solar</button>
      <button data-place="battery">Battery</button>
      <button data-place="bunker">Bunker</button>
      <button data-place="hydroponics">Hydroponics</button>
    </div>
    <label>Solar kW <input id="solar" type="range" min="0" max="20" step="0.4" value="${upgrades.solar_kw}"></label>
    <label>Battery kWh <input id="battery" type="range" min="0" max="40" step="0.5" value="${upgrades.battery_kwh}"></label>
    <label>Stored water gal <input id="water" type="range" min="0" max="400" step="5" value="${upgrades.water_gal}"></label>
    <label>Stored food kcal <input id="food" type="range" min="0" max="200000" step="1000" value="${upgrades.food_kcal}"></label>
    <label>Hydroponics m² <input id="hydro" type="range" min="0" max="20" step="1" value="${upgrades.hydroponics_m2}"></label>
    <label>Generator kW <input id="gen" type="range" min="0" max="8" step="0.5" value="${upgrades.generator_kw}"></label>
    <label><input id="bunker" type="checkbox" ${upgrades.bunker ? "checked" : ""}> Bunker / hardened shelter</label>
    <label>Occupants <input id="occupants" type="number" min="1" max="8" value="3"></label>
    <label>Scenario
      <select id="scenario">
        <option value="grid_outage">Grid outage, 14 days</option>
        <option value="winter_storm">Winter storm, 10 days</option>
        <option value="heat_wave">Heat wave, 7 days</option>
        <option value="flood">Flood isolation, 7 days</option>
        <option value="wildfire">Wildfire isolation, 21 days</option>
        <option value="long_isolation">Prolonged isolation, 30 days</option>
      </select>
    </label>
    <button id="run-sim" ${home ? "" : "disabled"}>Run scenario</button>
    <div id="sim-out"></div>
  `;
  right.querySelectorAll<HTMLButtonElement>("[data-place]").forEach((btn) => {
    btn.onclick = () => {
      viewer.placeMode = btn.dataset.place as typeof viewer.placeMode;
      right.querySelectorAll("[data-place]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
    };
  });
  const bind = (id: string, key: keyof UpgradeState, numeric = true) => {
    const el = document.getElementById(id) as HTMLInputElement;
    el.oninput = () => {
      (upgrades as any)[key] = numeric ? Number(el.value) : el.checked;
      viewer.renderUpgrades(upgrades);
    };
  };
  bind("solar", "solar_kw");
  bind("battery", "battery_kwh");
  bind("water", "water_gal");
  bind("food", "food_kcal");
  bind("hydro", "hydroponics_m2");
  bind("gen", "generator_kw");
  (document.getElementById("bunker") as HTMLInputElement).onchange = (ev) => {
    upgrades.bunker = (ev.target as HTMLInputElement).checked;
    viewer.renderUpgrades(upgrades);
  };
  (document.getElementById("run-sim") as HTMLButtonElement).onclick = runSim;
}

async function resolveAddress(address: string) {
  setStatus("Resolving address, parcel, structure, hazards, weather, and LiDAR…");
  const res = await fetch("/api/homes", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ address }),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || "Resolve failed");
  home = data;
  viewer.loadMesh(home.reconstruction.mesh);
  viewer.renderUpgrades(upgrades);
  renderLeft();
  renderRight();
  setStatus(`Loaded ${home.geocode.matched_address} as ${home.reconstruction.lod}.`);
}

async function runSim() {
  if (!home) return;
  setStatus("Running hourly energy, water, thermal, and food balance…");
  const occupants = Number((document.getElementById("occupants") as HTMLInputElement).value || 3);
  const scenario_id = (document.getElementById("scenario") as HTMLSelectElement).value;
  const res = await fetch("/api/simulate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ home_id: home.id, scenario_id, occupants, upgrades }),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || "Simulation failed");
  const out = document.getElementById("sim-out")!;
  const held = data.result.held;
  out.innerHTML = `
    <h2>Scenario result</h2>
    <p class="${held ? "ok" : "fail"}">${held ? "Held for the full scenario." : "Failed during the scenario."} ${data.result.days_held} days held.</p>
    <div class="kv">
      <span>Min indoor</span><span>${data.result.min_indoor_c} °C</span>
      <span>Max indoor</span><span>${data.result.max_indoor_c} °C</span>
      <span>PV produced</span><span>${data.result.pv_kwh} kWh</span>
      <span>Unmet load</span><span>${data.result.unmet_kwh} kWh</span>
      <span>Battery hours</span><span>${data.hand_check.battery_hours ?? "—"}</span>
      <span>Water days</span><span>${data.hand_check.water_days ?? "—"}</span>
    </div>
    <p class="note">${data.hand_check.battery_hours_formula}. ${data.hand_check.water_days_formula}.</p>
    <p class="note">${data.load_source || ""}</p>
    <p class="note">EnergyPlus heating ${data.energyplus?.heating_kwh ?? "—"} kWh, cooling ${data.energyplus?.cooling_kwh ?? "—"} kWh.</p>
    <table>
      <thead><tr><th>h</th><th>in °C</th><th>PV</th><th>load</th><th>batt</th><th>water</th></tr></thead>
      <tbody>
        ${data.hourly_sheet.slice(0, 18).map((row: any) => `<tr><td>${row.hour}</td><td>${row.indoor_c}</td><td>${row.pv_kw}</td><td>${row.load_kw}</td><td>${row.battery_kwh}</td><td>${row.water_gal}</td></tr>`).join("")}
      </tbody>
    </table>
  `;
  setStatus("Scenario complete. Hourly sheet values can be recomputed from the published formulas.");
}

document.getElementById("addr-form")!.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  try {
    await resolveAddress((document.getElementById("address") as HTMLInputElement).value);
  } catch (err) {
    setStatus(String(err));
  }
});

document.getElementById("validate-btn")!.addEventListener("click", async () => {
  setStatus("Running external validation pack…");
  try {
    const address = (document.getElementById("address") as HTMLInputElement).value;
    const res = await fetch("/api/validate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ address }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Validation failed");
    right.innerHTML = `
      <h2>Validation pack</h2>
      <p>${data.passed} / ${data.total} checks passed for ${data.matched_address}.</p>
      ${data.checks.map((c: any) => `<p class="${c.passed ? "ok" : "fail"}"><strong>${c.name}</strong> — ${c.meaning}</p><p class="note">${JSON.stringify(c.evidence)}</p>`).join("")}
    `;
    setStatus(`Validation finished: ${data.passed}/${data.total} passed.`);
  } catch (err) {
    setStatus(String(err));
  }
});

renderLeft();
renderRight();

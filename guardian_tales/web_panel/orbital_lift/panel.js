import { $, feedback } from "/panel.js";
import { startBoard } from "/orbital-board.js";
import { startTower } from "/orbital-tower.js";

const endpoint = "/api/orbital-lift";
const format = new Intl.NumberFormat("en");
const floor = $("floor");
const tower = startTower();
let saved, allowed = new Set();

function preview() {
  const target = floor.valueAsNumber;
  const valid = floor.validity.valid && allowed.has(target);
  $("apply").disabled = !saved?.writable || !valid || target === saved.nextFloor;
  $("preview").textContent = valid
    ? "Highest cleared floor after applying: " + format.format(target - 1) + "."
    : "Choose a floor from the installed Orbital Lift catalog.";
}

async function load(message = "") {
  $("controls").disabled = $("reload").disabled = true;
  try {
    const res = await fetch(endpoint, {cache: "no-store"});
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Could not load Orbital Lift progress.");
    saved = data;
    tower.setProgress(data);
    allowed = new Set(data.floors);
    $("cleared").textContent = format.format(data.clearedFloor);
    $("next").textContent = data.nextFloor == null ? "—" : format.format(data.nextFloor);
    floor.value = allowed.has(data.nextFloor) ? data.nextFloor : "";
    $("access").hidden = data.writable;
    $("controls").disabled = false;
    preview();
    feedback(message);
  } catch (error) {
    feedback(error.message, true);
  } finally {
    $("reload").disabled = false;
  }
}

floor.oninput = () => { feedback(""); preview(); };
$("reload").onclick = () => load();
$("editor").onsubmit = async event => {
  event.preventDefault();
  if ($("controls").disabled || $("apply").disabled) return;
  $("controls").disabled = $("reload").disabled = true;
  try {
    const res = await fetch(endpoint, {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({version: saved.version, nextFloor: floor.valueAsNumber}),
    });
    const result = await res.json();
    if (!res.ok) throw new Error(result.error || "Could not save Orbital Lift progress.");
    await load("Progress saved.");
  } catch (error) {
    feedback(error.message + " Reload saved progress to continue.", true);
  } finally {
    $("reload").disabled = false;
  }
};
load().then(() => startBoard(saved?.nextFloor, () => loadLevels().catch(error => showLevelMessage(error.message, true)), tower.setEditor));

const levelEndpoint = endpoint + "/enemy-level";
const levelInput = $("enemy-level");
const armorInput = $("colony-armor");
let levelState;

function showLevelMessage(text, error = false) {
  const node = $("level-feedback");
  node.textContent = text;
  node.hidden = !text;
  node.dataset.error = String(error);
}

function levelButtons() {
  $("apply-level").disabled = !levelInput.validity.valid || levelInput.valueAsNumber === levelState.level;
  $("restore-level").disabled = levelState.level == null;
}

async function loadLevels(levelDraft) {
  $("level-controls").disabled = true;
  const response = await fetch(levelEndpoint, {cache: "no-store"});
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Could not load enemy levels.");
  levelState = data;
  levelInput.max = data.maxLevel;
  levelInput.value = levelDraft ?? data.level ?? "";
  armorInput.checked = data.colonyArmor;
  $("level-range").textContent = "1–" + data.maxLevel;
  $("level-status").textContent = data.level == null
    ? "Default: each floor’s original level."
    : "Default enemy level: " + data.level + ".";
  levelButtons();
  $("level-controls").disabled = false;
}

async function saveEnemySettings(change) {
  if ($("level-controls").disabled) return;
  const levelDraft = "colonyArmor" in change && levelInput.value !== String(levelState.level ?? "")
    ? levelInput.value : undefined;
  $("level-controls").disabled = true;
  showLevelMessage("Saving…");
  try {
    const response = await fetch(levelEndpoint, {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({...change, revision: levelState.revision}),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Could not save enemy settings.");
    await loadLevels(levelDraft);
    document.dispatchEvent(new Event("orbital-global-level"));
    showLevelMessage("Saved. Close and reopen Guardian Tales to load the enemy settings.");
  } catch (error) {
    armorInput.checked = levelState.colonyArmor;
    showLevelMessage(error.message + " Reload the page to try again.", true);
  }
}

levelInput.oninput = levelButtons;
armorInput.onchange = () => saveEnemySettings({colonyArmor: armorInput.checked});
$("level-editor").onsubmit = event => {
  event.preventDefault();
  if (!$("apply-level").disabled) saveEnemySettings({level: levelInput.valueAsNumber});
};
$("restore-level").onclick = () => saveEnemySettings({level: null});
loadLevels().catch(error => showLevelMessage(error.message + " Reload the page to try again.", true));

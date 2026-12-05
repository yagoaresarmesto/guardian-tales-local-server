import { $, feedback } from "/panel.js";

const endpoint = "/api/meteor";
let state;

async function load() {
  const response = await fetch(endpoint, {cache: "no-store"});
  const next = await response.json();
  if (!response.ok) throw new Error(next.error || "Could not load Meteor seasons.");
  state = next;
  const picker = $("meteor-season");
  picker.replaceChildren(...state.seasons.map(row =>
    new Option(`Season ${row.id} · ${row.date}`, String(row.id))
  ));
  if (state.active !== null) picker.value = String(state.active);
  $("meteor-status").textContent = state.active === null
    ? "Following the original calendar."
    : `Season ${state.active} is active in Guild Content.`;
  $("meteor-restore").disabled = state.active === null;
  $("meteor-controls").disabled = !state.seasons.length;
}

async function save(season) {
  $("meteor-controls").disabled = true;
  try {
    const response = await fetch(endpoint, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({season, revision: state.revision})
    });
    if (!response.ok) {
      const error = await response.json();
      throw new Error(error.error || "Could not save the Meteor calendar.");
    }
    await load();
    feedback("Calendar saved. Fully close and reopen Guardian Tales.");
  } catch (error) {
    feedback(error.message, true);
    $("meteor-controls").disabled = false;
  }
}

$("meteor-editor").addEventListener("submit", event => {
  event.preventDefault();
  if ($("meteor-season").value) save(Number($("meteor-season").value));
});
$("meteor-restore").addEventListener("click", () => save(null));
load().catch(error => feedback(error.message, true));

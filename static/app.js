import { RequestFailed, fetchJson, simulate } from "./api.js";
import { Viewport } from "./viewport.js";

const $ = (id) => document.getElementById(id);
const VIEWS = ["console", "log", "manual"];
const VERBS = {
  award: "takes",
  challenge: "disputes",
  confirm: "confirms change on",
  dismiss: "clears dispute on",
  distrust: "stops trusting",
  propose: "proposed",
  survey: "surveyed",
};
const METHODS = { agents: "Units", bfs: "Breadth-first search", shortest_path: "Shortest path" };
const MAX_SCENARIO_BYTES = 240_000;

const state = {
  frames: [],
  index: -1,
  playing: false,
  timer: 0,
  controller: null,
  result: null,
  scenario: null,
  scenarioError: null,
  selected: null,
  strategies: new Map(),
};

const viewport = new Viewport($("viewport"), select);

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function row(cells, className) {
  const line = element("tr", undefined, className);
  for (const cell of cells) {
    const holder = element("td");
    holder.append(cell instanceof Node ? cell : String(cell));
    line.append(holder);
  }
  return line;
}

const percent = (value) => `${Math.round(value * 100)}%`;

function meter(value) {
  const wrapper = element("span");
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "meter");
  svg.setAttribute("viewBox", "0 0 100 10");
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("aria-hidden", "true");
  const bar = document.createElementNS("http://www.w3.org/2000/svg", "rect");
  bar.setAttribute("width", String(Math.round(value * 100)));
  bar.setAttribute("height", "10");
  svg.append(bar);
  wrapper.append(svg, percent(value));
  return wrapper;
}

function report(message) {
  $("problem").textContent = message ?? "";
  $("problem").hidden = !message;
}

function readSettings() {
  const fields = [
    ["agents", "Units", 1, 16],
    ["faulty", "Faulty sensors", 0, 15],
    ["steps", "Steps", 1, 200],
    ["threshold", "Confidence needed", 1, 100],
    ["seed", "Seed", 0, 4294967295],
  ];
  const values = {};
  for (const [id, label, low, high] of fields) {
    const input = $(id);
    const value = input.valueAsNumber;
    if (!Number.isInteger(value) || value < low || value > high) {
      input.focus();
      throw new RequestFailed(`${label} must be a whole number from ${low} to ${high}.`);
    }
    values[id] = value;
  }
  if (values.faulty >= values.agents) {
    $("faulty").focus();
    throw new RequestFailed("At least one unit needs a working sensor. Lower the faulty sensor count.");
  }
  if (state.scenarioError) throw new RequestFailed(state.scenarioError);
  const settings = {
    agents: values.agents,
    faulty_agents: values.faulty,
    steps: values.steps,
    threshold: values.threshold / 100,
    seed: values.seed,
    strategy: document.querySelector('input[name="strategy"]:checked')?.value ?? "cooperative",
    verification: $("oracle").checked ? "oracle" : "evidence",
  };
  if (state.scenario) settings.scenario = state.scenario;
  return settings;
}

async function start() {
  let settings;
  report();
  try {
    settings = readSettings();
  } catch (error) {
    report(error.message);
    return;
  }
  const controller = new AbortController();
  state.controller = controller;
  $("start").textContent = "Stop run";
  $("signal").textContent = "Connecting";
  let fresh = true;
  try {
    for await (const event of simulate(settings, controller.signal)) {
      if (fresh) {
        reset();
        fresh = false;
        play(true);
        if (matchMedia("(max-width: 720px)").matches) $("viewport").scrollIntoView({ block: "start" });
      }
      if (event.type === "frame") {
        state.frames.push(event.frame);
        if (state.index < 0) show(0);
        else updateTransport();
      } else {
        state.result = event;
        refreshLog();
      }
    }
  } catch (error) {
    if (error.name !== "AbortError") {
      report(error instanceof RequestFailed ? error.message : "The simulator cannot be reached. Check that it is still running.");
    }
  } finally {
    if (state.controller === controller) state.controller = null;
    updateStart();
    if (state.index < 0) $("signal").textContent = "Set up a mission, then start the run.";
    showResult();
  }
}

function reset() {
  state.frames = [];
  state.index = -1;
  state.result = null;
  select(null);
  $("result").hidden = true;
}

function updateStart() {
  const running = state.controller || (state.playing && state.index < state.frames.length - 1);
  $("start").textContent = running ? "Stop run" : "Start run";
}

function stop() {
  state.controller?.abort();
  play(false);
}

function play(on) {
  clearTimeout(state.timer);
  state.playing = on;
  if (on) schedule();
  updateTransport();
}

function schedule() {
  state.timer = setTimeout(() => {
    if (state.index < state.frames.length - 1) show(state.index + 1, true);
    else if (!state.controller) {
      play(false);
      return;
    }
    schedule();
  }, Number($("speed").value));
}

function step(offset) {
  play(false);
  show(Math.min(state.frames.length - 1, Math.max(0, state.index + offset)));
}

function updateTransport() {
  const last = state.frames.length - 1;
  const empty = last < 0;
  const total = state.frames[0]?.total ?? 0;
  $("play").disabled = empty;
  $("play").textContent = state.playing ? "Pause" : state.index >= last && !empty ? "Replay" : "Play";
  $("first").disabled = $("back").disabled = empty || state.index <= 0;
  $("forward").disabled = empty || state.index >= last;
  $("scrub").disabled = empty;
  $("scrub").max = String(Math.max(1, last + 1));
  $("scrub").value = String(state.index + 1);
  $("position").textContent = `Step ${state.index + 1} of ${total}`;
  updateStart();
}

function show(index, animate = false) {
  const frame = state.frames[index];
  if (!frame) return;
  const previous = animate ? state.frames[index - 1] : null;
  state.index = index;
  $("signal").hidden = true;
  viewport.show(frame, previous, {
    truth: $("truth").checked,
    duration: Math.min(320, Number($("speed").value) * 0.6),
  });
  renderRoster(frame);
  renderPaths(frame);
  renderLinks(frame);
  renderRadio();
  updateTransport();
  showResult();
}

function redraw() {
  if (state.index >= 0) show(state.index);
}

function select(name) {
  state.selected = name;
  viewport.selected = name;
  $("selection").textContent = name ? `at ${name}` : "";
  $("show-all").hidden = !name;
  redraw();
}

function renderRoster(frame) {
  $("no-units").hidden = true;
  $("roster").replaceChildren(
    ...frame.agents.map((node, index) => {
      const trust = frame.trust[index];
      const place = element("span", `${frame.roles[index]} at ${node}`);
      if ($("truth").checked && frame.faulty.includes(index)) place.append(element("small", "Sensor is faulty"));
      const cell = trust === undefined ? "Not tracked" : element("span", percent(trust), trust < 0.6 ? "doubted" : "");
      return row([index + 1, place, cell]);
    }),
  );
}

function renderPaths(frame) {
  $("no-paths").hidden = frame.paths.length > 0;
  $("paths").replaceChildren(
    ...frame.paths.map(({ path, confidence, endorsements }, index) => {
      const item = element("li", path.join(" > "));
      const votes = endorsements ? `, ${endorsements} of ${frame.agents.length} votes` : "";
      item.append(element("small", `${percent(confidence)} sure${votes}`));
      if ($("truth").checked && !frame.real[index]) item.append(element("strong", " Not real"));
      return item;
    }),
  );
}

function renderLinks(frame) {
  const truth = $("truth").checked;
  const route = new Set();
  for (const { path } of frame.paths) path.slice(1).forEach((node, i) => route.add(`${path[i]}\n${node}`));
  document.querySelector(".truth-only").hidden = !truth;
  const rows = [];
  frame.beliefs.forEach(([source, destination, relation, belief, supporters], index) => {
    if (state.selected && source !== state.selected && destination !== state.selected) return;
    const open = frame.passable[index];
    const cells = [source, destination, relation, meter(belief), supporters];
    if (truth) cells.push(open ? "Yes" : "No");
    const classes = [
      route.has(`${source}\n${destination}`) ? "route" : "",
      truth && open !== belief >= 0.5 ? "wrong" : "",
    ];
    rows.push(row(cells, classes.join(" ").trim()));
  });
  $("links").replaceChildren(...rows);
}

function renderRadio() {
  const chatter = $("chatter").checked;
  const items = [];
  for (let index = state.index; index >= 0 && items.length < 120; index -= 1) {
    const frame = state.frames[index];
    const lines = [];
    const doubts = new Map();
    for (const { kind, sender, subject, detail } of frame.messages) {
      if (!chatter && (kind === "survey" || kind === "award")) continue;
      if (kind === "distrust") {
        doubts.set(subject, [...(doubts.get(subject) ?? []), sender + 1]);
        continue;
      }
      const line = element("li");
      line.append(element("b", kind === "withdraw" ? "Team" : `Unit ${sender + 1}`));
      line.append(` ${VERBS[kind] ?? "withdraws"} ${subject}`);
      if (detail) line.append(`, ${detail}`);
      lines.push(line);
    }
    for (const [subject, senders] of doubts) {
      const line = element("li");
      line.append(element("b", `Unit${senders.length > 1 ? "s" : ""} ${senders.join(", ")}`));
      line.append(` stop${senders.length > 1 ? "" : "s"} trusting ${subject}`);
      lines.push(line);
    }
    if (lines.length) items.push(element("li", `Step ${frame.step}`, "step"), ...lines);
  }
  if (!items.length) {
    const quiet = state.frames[0] && !state.frames[0].trust.length;
    items.push(element("li", quiet ? "Independent units do not talk to each other." : "Nothing to report yet."));
  }
  $("radio").replaceChildren(...items);
}

function summarize(frames) {
  let claimed = 0;
  let correct = 0;
  let expected = 0;
  for (const frame of frames) {
    claimed += frame.paths.length;
    correct += frame.real.filter(Boolean).length;
    expected += frame.real_paths;
  }
  const held = expected ? `Across all steps, units held ${percent(Math.min(1, correct / expected))} of the paths that really existed.` : "No real path existed during this run.";
  const right = claimed ? ` ${percent(correct / claimed)} of the paths they accepted were real.` : " They accepted no path.";
  return held + right;
}

function showResult() {
  const ready = state.result && state.index === state.frames.length - 1;
  $("result").hidden = !ready;
  if (!ready) return;
  $("overall").textContent = summarize(state.frames);
  $("metrics").replaceChildren(
    ...state.result.metrics.map((item) =>
      row([
        METHODS[item.method] ?? item.method,
        item.ground_truth_paths ? percent(item.coverage) : "None exist now",
        item.findings ? percent(item.false_positive_rate) : "None reported",
        item.nodes_expanded,
      ]),
    ),
  );
  $("csv").href = `/api/episodes/${state.result.episode}/metrics.csv`;
}

async function refreshLog() {
  let history;
  try {
    history = await fetchJson("/api/episodes");
  } catch {
    $("log-empty").hidden = false;
    $("log-empty").textContent = "The run log cannot be read. Check that the simulator is still running.";
    return;
  }
  const digits = String(history.total).padStart(6, "0");
  $("odometer").replaceChildren(...[...digits].map((digit) => element("i", digit)));
  $("episode-total").textContent = history.total === 1 ? "1 run recorded" : `${history.total} runs recorded`;
  $("log-empty").hidden = history.episodes.length > 0;
  $("log-table").hidden = history.episodes.length === 0;
  $("episodes").replaceChildren(
    ...history.episodes.map((item) => {
      const link = element("a", "CSV");
      link.href = `/api/episodes/${item.id}/metrics.csv`;
      link.setAttribute("aria-label", `Save run ${item.id} as CSV`);
      return row([
        item.id,
        state.strategies.get(item.strategy) ?? item.strategy,
        item.agents ?? "Unknown",
        item.faulty_agents,
        item.steps ?? "Unknown",
        item.seed,
        item.metrics?.ground_truth_paths ? percent(item.metrics.coverage) : "None existed",
        item.metrics?.findings ? percent(item.metrics.false_positive_rate) : "None reported",
        item.verification === "oracle" ? "Yes" : "No",
        item.metrics ? link : "None",
      ]);
    }),
  );
}

async function loadStrategies() {
  const strategies = await fetchJson("/api/strategies");
  $("strategies").replaceChildren(
    ...strategies.map(({ name, title, summary }, index) => {
      state.strategies.set(name, title);
      const label = element("label", undefined, "check");
      const input = element("input");
      input.type = "radio";
      input.name = "strategy";
      input.value = name;
      input.checked = index === 0;
      const text = element("span", title);
      text.append(element("small", summary));
      label.append(input, text);
      return label;
    }),
  );
}

async function loadScenario() {
  const [file] = $("scenario").files;
  state.scenario = null;
  state.scenarioError = null;
  $("clear-scenario").hidden = !file;
  report();
  if (!file) return;
  if (file.size > MAX_SCENARIO_BYTES) {
    state.scenarioError = "That file is too large. Networks can be up to 240 KB.";
  } else {
    try {
      const parsed = JSON.parse(await file.text());
      if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) throw new TypeError();
      state.scenario = parsed;
    } catch {
      state.scenarioError = "That file is not a network description. Compare it with the sample file.";
    }
  }
  report(state.scenarioError);
}

function navigate() {
  const requested = location.hash.slice(1);
  const current = VIEWS.includes(requested) ? requested : "console";
  for (const view of VIEWS) $(`view-${view}`).hidden = view !== current;
  for (const link of document.querySelectorAll("nav a")) {
    if (link.dataset.view === current) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  if (current === "log") refreshLog();
}

$("settings").addEventListener("submit", (event) => {
  event.preventDefault();
  if (state.controller || state.playing) stop();
  else start();
});
$("shuffle").addEventListener("click", () => {
  $("seed").value = String(crypto.getRandomValues(new Uint32Array(1))[0]);
});
$("scenario").addEventListener("change", loadScenario);
$("clear-scenario").addEventListener("click", () => {
  $("scenario").value = "";
  loadScenario();
});
$("play").addEventListener("click", () => {
  if (!state.playing && state.index === state.frames.length - 1 && !state.controller) show(0);
  play(!state.playing);
});
$("first").addEventListener("click", () => step(-Infinity));
$("back").addEventListener("click", () => step(-1));
$("forward").addEventListener("click", () => step(1));
$("scrub").addEventListener("input", () => {
  const chosen = Number($("scrub").value) - 1;
  play(false);
  show(chosen);
});
$("truth").addEventListener("change", redraw);
$("chatter").addEventListener("change", () => {
  if (state.index >= 0) renderRadio();
});
$("show-all").addEventListener("click", () => select(null));
addEventListener("hashchange", navigate);

navigate();
loadStrategies()
  .catch(() => report("The simulator cannot be reached. Reload the page to try again."))
  .finally(refreshLog);

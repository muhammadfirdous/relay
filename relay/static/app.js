import {
  $,
  icon,
  ib,
  esc,
  avatar,
  badge,
  statuses,
  changes,
  checks,
  sources,
  source,
  stat,
  statusIcon,
  stepNames,
  stepList,
  base,
  fileIcon,
} from "./ui.js";

import { chooseFiles, reviewScope, reviewReport, showSnapshot } from "./reviews.js";

let state,
  task,
  tab = "changes",
  poll,
  active,
  toastTimer,
  pin = "",
  formPin = "",
  lastSearch = 0;
const expanded = new Set(),
  folded = new Set(),
  modal = $("#modal");
const overview = async () => (state = await api("/api/state"));
const actionButton = (action, name, text, primary = "") =>
  `<button class="btn ${primary}" data-action="${action}">${icon(name, 16)}${text}</button>`;

async function api(url, method = "GET", data) {
  const upload = data instanceof FormData;
  const response = await fetch(url, {
    method,
    headers: { "X-Relay": "workspace", ...(!upload && data ? { "Content-Type": "application/json" } : {}) },
    body: upload ? data : JSON.stringify(data),
  });
  const result = await response.json();
  if (!response.ok)
    throw Error(typeof result.detail === "string" ? result.detail : "Check the request and try again.");
  return result;
}
function toast(text) {
  clearTimeout(toastTimer);
  const el = modal.open ? $("#modalError") : $("#notice");
  el.textContent = text;
  el.classList.add("visible");
  toastTimer = setTimeout(() => el.classList.remove("visible"), 5000);
}
function show(title, html, wide = false) {
  modal.className = wide ? "wide" : "";
  modal.innerHTML = `<div class="modal-title"><h2>${esc(title)}</h2>${ib("close", "X", "Close")}</div><div class="modal-body">${html}</div><div role="alert" id="modalError"></div>`;
  if (!modal.open) modal.showModal();
}
function nav() {
  $("#sidebar").innerHTML =
    `<div class="brand"><img src="/static/mark.svg" width="29" height="29" alt="">Relay${ib("sidebar", "PanelLeft", "Collapse sidebar")}</div>
 <button data-action="new" class="new">${icon("Plus", 18)}New task <kbd>⌘ K</kbd></button>
 <nav aria-label="Main">
   <button data-action="edit-files">${icon("SquarePen")}Edit files</button>
   <button data-action="review-files">${icon("FileSearch")}Review files</button>
   <button data-action="all">${icon("Layers")}All tasks</button>
   <button data-action="docs">${icon("BookOpen")}Knowledge base <small>${state.docs.length}</small></button>
   <button data-action="tools">${icon("Cable")}MCP tools<span class="light"></span></button>
 </nav>
 <div class="recent"><div class="heading">Recent tasks${ib("all", "Search", "Search tasks")}</div>
 ${state.tasks
   .slice(0, 14)
   .map(
     (t) =>
       `<button data-action="open" data-id="${t.id}" title="${esc(t.title)}" class="recent-item ${active === t.id ? "selected" : ""}"><span class="${t.status}">${statusIcon(t)}</span><span>${esc({ webhooks: "Retry failed webhooks", contacts: "Normalize emails", events: "Validate event names" }[t.sample] || t.title)}</span></button>`,
   )
   .join("")}
 </div>
 <nav class="bottom"><button data-action="help">${icon("CircleHelp")}Quick guide</button>
 <button data-action="settings">${icon("Settings")}Settings</button>
 <button class="workspace" data-action="repo"><span class="project-icon">${icon("Box", 18)}</span><span><b>${esc(state.repo)}</b><small>${state.demo ? "Sample workspace" : "Local workspace"}</small></span>${icon("ChevronRight", 14)}</button></nav>`;
  $("#top").innerHTML = `${ib("sidebar", "PanelLeft", "Open sidebar")}
 <button data-action="all">${icon("Layers", 16)}Tasks</button>${icon("ChevronRight", 14)}
 <span class="crumb">${task ? (task.kind === "review" ? "Code review" : task.kind === "edit" ? "Multi-file edit" : task.sample ? "Guided example" : "Coding task") : "Workspace"}</span>
 <span class="fill"></span>
 <button class="rv-shortcut edit-shortcut" data-action="edit-files">${icon("SquarePen", 16)}Edit files</button>
 <button class="rv-shortcut" data-action="review-files">${icon("FileSearch", 16)}Review files</button><button class="online" data-action="settings"><span class="light"></span>${state.external ? "API model" : state.model ? "Local model" : "Examples only"}</button>
 <span class="divider"></span>${ib("repo", "FolderOpen", "Browse repository")}${ib("tools", "SquareTerminal", "Inspect MCP calls")}`;
}
function footer() {
  return `<div class="compose-box"><form id="follow" class="composer">
 <textarea name="request" aria-label="Follow-up request" rows="2" maxlength="1600" placeholder="Ask for a follow-up…" required></textarea>
 <div class="actions">${ib("attach", "Paperclip", "Choose a source file")}<button type="button" class="model" data-action="settings">${icon("Cpu", 15)}${esc(state.model || "Set up a model")}${icon("ChevronDown", 13)}</button><span class="fill"></span>
 <button class="send" title="Run follow-up" aria-label="Run follow-up">${icon("ArrowUp", 19)}</button></div>
 <div id="pin"></div></form></div>`;
}
function activity(t) {
  if (t.kind === "review") return reviewScope(t);
  const events = t.events
    .map(({ role, message }, i) => {
      let extra = "";
      if (role === "Planner" && t.sources.length)
        extra = `<button class="chip" data-action="tab" data-id="sources">${fileIcon(t.sources[0].name)}${esc(t.sources[0].name)}<small>p. ${t.sources[0].page}</small></button>`;
      if (role === "Developer" && t.files.length && i === t.events.findIndex((e) => e.role === "Developer"))
        extra = t.files
          .map(
            (file, index) =>
              `<button class="chip" data-action="focus-file" data-id="${index}">${fileIcon(file.name)}${esc(base(file.name))}</button>`,
          )
          .join("");
      if (role === "Reviewer" && i === t.events.length - 1 && t.checks.length)
        extra = `<button class="chip ${t.checks.every((c) => c.ok) ? "passed" : "attention"}" data-action="tab" data-id="checks">${icon(t.checks.every((c) => c.ok) ? "CircleCheck" : "TriangleAlert", 15)}${t.checks.filter((c) => c.ok).length} of ${t.checks.length} checks passed${icon("ChevronRight", 13)}</button>`;
      return `<div class="agent"><div class="portrait">${avatar(role)}</div><div class="result">
     <button data-action="tools" class="who" title="Inspect tool calls">${role}${icon("ChevronRight", 13)}</button>
     <p>${esc(message)}</p>${extra ? `<div class="chips">${extra}</div>` : ""}</div></div>`;
    })
    .join("");
  let last = "";
  if (t.status === "running")
    last = `<div class="agent"><div class="portrait">${t.phase === "Queued" ? icon("Clock3") : avatar(t.phase)}</div><div class="result"><div class="who">${esc(t.phase)}<span class="spin">${icon("LoaderCircle", 15)}</span></div><p>${esc(t.progress || { Queued: "Waiting for the model…", Planner: "Searching the workspace and planning your change…", Developer: "Drafting the edit…", Reviewer: "Reviewing the proposed diff…" }[t.phase])}</p></div></div>`;
  if (t.error) last = `<div class="error">${esc(t.error)}</div>`;
  return `<div class="feed"><div class="prompt">${esc(t.request)}</div>
 ${t.parent ? `<button class="back" data-action="open" data-id="${t.parent}">${icon("CornerDownRight", 13)}View previous task</button>` : ""}
 <div class="timeline">${events}${last}</div></div>
 ${t.kind === "edit" && t.status !== "running" ? `<div class="edit-foot"><span>${icon("Files", 15)}${t.paths.length} selected</span>${actionButton("retry", "SquarePen", "Edit request")}</div>` : ["ready", "applied", "blocked"].includes(t.status) ? footer() : t.status === "running" ? "" : `<div class="retry">${actionButton("retry", "RotateCcw", "Edit request")}</div>`}`;
}
function deployEnabled() {
  return state.deploymentSupported && state.testing.device?.deploy;
}
function appSteps() {
  return state.postLaunchSupported && deployEnabled() ? state.testing.device.postLaunch || [] : [];
}
function commandPlan() {
  return state.recoverySupported && state.testing.plan === "commands" ? state.testing.commands : null;
}
function repairSetting(on) {
  return state.recoverySupported
    ? `<label class="device-start"><input id="auto-repair" type="checkbox" ${on ? "checked" : ""}>Automatically repair failed verification</label>
  <p>Allow up to two attempts on AI edits. Relay can save a correction to an edited line after the checks pass. Exact replacements stay unchanged.</p>`
    : "";
}
function repairNotice() {
  if (!state.recoverySupported || !(commandPlan() || state.testing.device)?.autoRepair) return "";
  if (task.find != null) return "<p>Exact replacements will be verified without automatic edits.</p>";
  if (!(task.commandPlan || task.testDevice)?.autoRepair) return "";
  return "<p><b>Automatic repair is on.</b> Relay may update a changed source line after the approved tests and verification pass. Undo restores the original files.</p>";
}
function confirmSteps() {
  if (commandPlan())
    return `<h3>After Apply</h3><p>Relay will verify a clean copy using <code>${esc(commandPlan().verify)}</code>.</p>${repairNotice()}`;
  return appSteps().length
    ? `<h3>After launch</h3><p>Relay will run these steps on the installed app. Keep the emulator available until they finish.</p>${stepList(appSteps())}${repairNotice()}`
    : "";
}
function drawTask() {
  const t = task;
  if (!t) {
    $("#task").innerHTML =
      `<div class="welcome"><div class="mascots">${avatar("Planner")}${avatar("Developer")}${avatar("Reviewer")}</div><h1>Start a coding task</h1><p>Review code or propose an edit in ${esc(state.repo)}.</p><div class="rv-start">${actionButton("edit-files", "SquarePen", "Edit files")}${actionButton("review-files", "FileSearch", "Review files")}${actionButton("new", "Plus", "New task", "primary")}</div></div>`;
    return;
  }
  const reading = t.kind === "review";
  const report = ["reviewed", "partial"].includes(t.status)
    ? `<a class="btn export" href="/api/tasks/${t.id}/report" aria-label="Download report" title="Download report">${icon("Download", 16)}<span>Export report</span></a>`
    : "";
  const downloadable = ["ready", "blocked", "applied"].includes(t.status);
  const configured = state.testing.device;
  const needsTest =
    t.status === "ready" &&
    state.testing.plan &&
    (!t.verification ||
      t.testPlan !== state.testing.plan ||
      (commandPlan() && JSON.stringify(t.commandPlan) !== JSON.stringify(commandPlan())) ||
      (state.recoverySupported && configured?.autoRepair && !t.testDevice?.autoRepair) ||
      (deployEnabled() && !t.verification.applicationId) ||
      (configured &&
        (configured.name !== t.verification.device?.name ||
          configured.suite !== t.verification.device?.suite)));
  const primary = needsTest
    ? actionButton("retry", "RotateCcw", "New preview", "primary")
    : reading && t.status !== "running"
      ? actionButton("review-again", "RotateCcw", "Review again", "primary")
      : t.status === "ready"
        ? actionButton(
            "apply",
            "Check",
            deployEnabled() ? "Apply &amp; launch" : commandPlan() ? "Apply &amp; verify" : "Apply changes",
            "primary",
          )
        : t.status === "applied"
          ? t.deployment?.status === "running"
            ? '<button class="btn" disabled>Verifying…</button>'
            : actionButton("undo", "Undo2", "Undo changes")
          : t.status === "running"
            ? actionButton("stop", "Square", "Stop task")
            : "";
  $("#task").innerHTML = `<div class="titlebar">
    <div class="titlewrap"><h1 title="${esc(t.title)}">${esc(t.title)}</h1>${badge(t)}</div>
    <div class="title-actions">${report}${downloadable ? `<a class="btn export" href="/api/tasks/${t.id}/patch" aria-label="Download patch" title="Download patch">${icon("Download", 16)}<span>Export patch</span></a>` : ""}${primary}${ib("more", "Ellipsis", "Task options")}</div>
   </div>
   <div id="mobile-switch"><button class="current" data-action="activity">${reading ? "Files" : "Activity"}</button><button data-action="inspect">Review</button></div>
   <div id="panels"><section id="conversation" aria-label="${reading ? "Selected files" : "Agent activity"}">${activity(t)}</section>
   <section id="inspector" aria-label="${reading ? "Code review" : "Patch review"}"><div id="tabs"></div><div id="review"></div></section></div>`;
  drawReview();
  if (reading) mobileReview(true);
  else if (t.status === "running") $(".feed").scrollTop = $(".feed").scrollHeight;
}
function drawReview() {
  const t = task;
  const entries = [
    ...(t.kind === "review"
      ? [["report", "FileSearch", "Report", t.findings.filter((f) => !f.dismissed).length]]
      : [
          ["changes", "FileDiff", "Changes", t.files.length],
          ["checks", "ListChecks", "Checks", t.checks.length],
        ]),
    ["sources", "BookOpen", "Sources", t.sources.length],
  ];
  $("#tabs").innerHTML =
    entries
      .map(
        ([key, glyph, label, count]) =>
          `<button class="tab ${key === tab ? "current" : ""}" data-action="tab" data-id="${key}" aria-pressed="${tab === key}">${icon(glyph, 16)}${label}<small>${count}</small></button>`,
      )
      .join("") +
    `<span class="fill"></span>${ib("expand", $("#panels").classList.contains("expanded") ? "Minimize2" : "Maximize2", "Toggle expanded view")}`;
  const added = t.files.reduce((sum, f) => sum + f.added, 0),
    deleted = t.files.reduce((sum, f) => sum + f.removed, 0);
  const files = `<div class="file-summary">${t.files.length} file${t.files.length === 1 ? "" : "s"} changed ${stat(added, deleted)}<span class="fill"></span><button data-action="fold-all">${folded.size === t.files.length ? "Expand all" : "Collapse all"}</button></div><div class="files">${changes(t, folded, expanded)}</div>`;
  $("#review").innerHTML =
    tab === "report"
      ? reviewReport(t)
      : tab === "checks"
        ? checks(t, Boolean(appSteps().length && t.verification?.applicationId))
        : tab === "sources"
          ? sources(t)
          : t.files.length
            ? files
            : `<div class="waiting">${icon("FileDiff", 28)}${t.status === "running" ? "The diff will appear here." : "No changes to show."}</div>`;
}
function mobileReview(on) {
  $("#panels").classList.toggle("reviewing", on);
  $("#mobile-switch button:first-child").classList.toggle("current", !on);
  $("#mobile-switch button:last-child").classList.toggle("current", on);
}
async function openTask(id, changeHash = true) {
  clearTimeout(poll);
  if (modal.open) modal.close();
  document.body.classList.remove("opened");
  active = id;
  tab = "changes";
  folded.clear();
  expanded.clear();
  pin = "";
  const data = id ? await api("/api/tasks/" + id) : null;
  if (active !== id) return;
  task = data;
  if (task?.kind === "review") tab = "report";
  else if (
    task?.testPlan &&
    (task.deployment ||
      task.emulatorStartup ||
      task.repairs?.length ||
      task.status === "blocked" ||
      task.status === "running")
  )
    tab = "checks";
  if (changeHash) history.replaceState(null, "", id ? "#" + id : location.pathname);
  document.title = (task?.title || "Coding workspace") + " · Relay";
  nav();
  drawTask();
  if (task?.status === "running" || task?.deployment?.status === "running")
    poll = setTimeout(() => refresh(id), 650);
}
async function refresh(id) {
  try {
    const update = await api("/api/tasks/" + id);
    if (id !== active) return;
    if (update.deployment?.status === "running") {
      if (task.deployment?.message !== update.deployment.message) {
        task = update;
        if (tab === "checks") drawReview();
      }
      poll = setTimeout(() => refresh(id), 750);
      return;
    }
    if (update.status !== "running") {
      if (task.deployment?.status === "running") {
        toast(
          update.deployment?.repaired
            ? "Repair saved. Verification passed."
            : update.deployment?.kind === "commands"
              ? update.deployment.status === "verified"
                ? "Verification passed."
                : "Verification failed. See Checks."
              : update.deployment?.status === "launched"
                ? update.deployment.interaction?.status === "passed"
                  ? "App launched and verified."
                  : "App launched on the emulator."
                : update.deployment?.launched
                  ? "Post-launch check failed. See Checks for details."
                  : "Files applied. See Checks for the deployment error.",
        );
      }
      await overview();
      if (id === active) {
        const reviewing = $("#panels")?.classList.contains("reviewing");
        const keep = tab;
        await openTask(id);
        if (reviewing && active === id) {
          tab = keep;
          drawReview();
          mobileReview(true);
        }
      }
      return;
    }
    if (
      task.phase !== update.phase ||
      task.events.length !== update.events.length ||
      task.progress !== update.progress ||
      task.runs?.length !== update.runs?.length ||
      task.passes !== update.passes ||
      task.total !== update.total
    ) {
      const scroll = $(".feed").scrollTop;
      task = update;
      $("#conversation").innerHTML = activity(task);
      drawReview();
      $(".feed").scrollTop = task.kind === "review" ? scroll : $(".feed").scrollHeight;
    }
  } catch (err) {
    toast(err.message);
  }
  if (id === active) poll = setTimeout(() => refresh(id), 700);
}
function picker(selected = "", auto = true) {
  return `<select name="path" id="target">${auto ? '<option value="">Let the planner choose</option>' : ""}${state.files.map((f) => `<option ${selected === f ? "selected" : ""} value="${esc(f)}">${esc(f)}</option>`).join("")}</select>`;
}
function newTask(text = "", path = "") {
  if (!state.model) {
    settings();
    return;
  }
  show(
    "New task",
    `<form id="create"><label for="request">What should change?</label>
 <textarea id="request" name="request" autofocus maxlength="1600" placeholder="Describe a small change to the code…" rows="5" required>${esc(text)}</textarea>
 <label for="target">Target file</label>${picker(path)}
 ${state.testing.plan ? `<p class="rv-hint">${icon("ListChecks", 16)}${state.testing.device ? "Gradle + emulator" : esc(state.testing.label)} · Automatic tests and repair</p>` : ""}
 <button type="button" class="rv-link rv-switch" data-action="edit-files">${icon("Files", 16)}Edit multiple files</button>
 <button type="button" class="rv-link rv-switch" data-action="review-files">${icon("FileSearch", 16)}Review files</button>
 ${state.demo ? `<p class="label">Try an example with the model</p><button type="button" data-action="suggest" class="suggest">${icon("Lightbulb")}Add a type check for event names in dispatch/events.py.${icon("ArrowUpRight", 15)}</button>` : ""}
 <div class="form-footer"><span>${icon("Cpu", 15)}${esc(state.model)}</span><button class="btn primary">${icon("Play", 14)}Run task</button></div></form>`,
  );
  $("#request").focus();
}
function editSteps(current) {
  const launch = $("#deploy-app"),
    enabled = $("#check-app"),
    rows = $("#app-rows");
  function toggle() {
    $("#check-config").hidden = !launch.checked;
    $("#step-editor").hidden = !enabled.checked;
    if (enabled.checked && !rows.children.length) add();
  }
  function add(step = { action: "text", id: "", value: "" }) {
    if (rows.children.length >= 16) return toast("Choose up to 16 steps.");
    const row = document.createElement("li");
    row.innerHTML = `<select aria-label="Step action">${Object.entries(stepNames)
      .map(
        ([key, label]) => `<option value="${key}" ${key === step.action ? "selected" : ""}>${label}</option>`,
      )
      .join("")}</select>
    <input aria-label="View ID" placeholder="View ID" maxlength="96" autocomplete="off" value="${esc(step.id)}">
    <button class="ib" type="button" aria-label="Remove step" title="Remove step">${icon("X", 16)}</button>
    <textarea rows="1" aria-label="Step value" spellcheck="false" maxlength="512">${esc(step.value)}</textarea>`;
    const select = row.querySelector("select"),
      value = row.querySelector("textarea");
    function fields() {
      value.hidden = select.value === "visible" || select.value === "tap";
      value.placeholder = select.value === "enter" ? "Test input" : "Expected text or @string/name";
      value.rows = Math.min(5, value.value.split("\n").length);
    }
    select.addEventListener("change", fields);
    value.addEventListener("input", fields);
    row.querySelector("button").addEventListener("click", () => row.remove());
    rows.append(row);
    fields();
    return row;
  }
  (current?.postLaunch || []).forEach(add);
  $("#add-step").addEventListener("click", () => add()?.querySelector("select").focus());
  launch.addEventListener("change", toggle);
  enabled.addEventListener("change", toggle);
  toggle();
}
function readSteps() {
  if (!$("#check-app")?.checked) return [];
  const steps = Array.from($("#app-rows").children, (row) => {
    const value = row.querySelector("textarea");
    return {
      action: row.querySelector("select").value,
      id: row.querySelector("input").value.trim(),
      value: value.hidden ? "" : value.value,
    };
  });
  if (!steps.length || !["text", "visible"].includes(steps.at(-1).action))
    throw Error("End with a text or visibility check.");
  return steps;
}
async function chooseEmulator() {
  const { devices, classes, installed = [], warning } = await api("/api/testing/emulators");
  const current = state.testing.device;
  const names = [...new Set([...devices.map((d) => d.name), ...installed])];
  const selected = current?.name || (names.length === 1 ? names[0] : "");
  const choices = names
    .map((name) => {
      const ready = devices.filter((d) => d.name === name);
      const status =
        ready.length > 1
          ? "Multiple running"
          : ready.length
            ? `Running · API ${ready[0].api} · ${ready[0].serial}`
            : "Stopped or starting";
      return `<option value="${esc(name)}" ${name === selected ? "selected" : ""}>${esc(name.replaceAll("_", " "))} · ${esc(status)}</option>`;
    })
    .join("");
  const noChoice = !names.length;
  const allMissing = current?.suite && !classes.includes(current.suite);
  show(
    "Emulator tests",
    `<div class="device-settings">
 <p>Relay runs the original project, draft and repairs on the selected Android virtual device.</p>
 ${warning ? `<p class="device-warning">${esc(warning)}</p>` : ""}
 ${
   noChoice
     ? `<p class="device-warning">Create a virtual device in Android Studio’s Device Manager or start a test emulator, then refresh.</p>`
     : `<label for="target-avd">Android virtual device</label>
 <select id="target-avd">${!names.includes(selected) ? '<option value="">Choose a virtual device</option>' : ""}${choices}</select>
 <label class="device-start"><input id="auto-start" type="checkbox">Start automatically if stopped</label>
 <p id="startup-help"></p>
 <label for="target-suite">Instrumentation tests</label>
 <select id="target-suite">${allMissing ? '<option value="?" selected>Choose an available test suite</option>' : ""}<option value="">All instrumentation tests</option>
 ${classes.map((c) => `<option value="${esc(c)}" ${c === current?.suite ? "selected" : ""}>${esc(c)}</option>`).join("")}</select>
 <p>Use a trusted emulator. Relay removes temporary test apps after each preview.</p>
 ${
   state.deploymentSupported
     ? `<label class="device-start"><input id="deploy-app" type="checkbox" ${current?.deploy ? "checked" : ""}>Install and launch after Apply</label>
 <p>Updates the normal debug app on this emulator and keeps its data. Undo restores files only.</p>
 ${
   state.postLaunchSupported
     ? `<div id="check-config" hidden>
 <label class="device-start"><input id="check-app" type="checkbox" ${current?.postLaunch?.length ? "checked" : ""}>Verify after launch</label>
 <p>Run a sequence of actions and checks on the installed app.</p>
 <div id="step-editor" hidden>${repairSetting(current?.autoRepair)}
 <p>Use Android view IDs without the package prefix. End with a text or visibility check. Test values are saved locally. Avoid secrets and actions that change real data.</p>
 <ol id="app-rows"></ol><button id="add-step" class="btn" type="button">${icon("Plus", 15)}Add step</button>
 </div></div>`
     : ""
 }`
     : ""
 }`
 }
 <div class="device-actions">${current ? actionButton("device-off", "Square", "Turn off emulator tests") : ""}
 <span class="fill"></span>${actionButton("settings", "ChevronLeft", "Back")}${noChoice ? actionButton("device-choose", "RotateCcw", "Refresh", "primary") : actionButton("device-save", "Check", "Save", "primary")}</div></div>`,
  );
  if (noChoice) return;
  if (state.postLaunchSupported) editSteps(current);
  const select = $("#target-avd"),
    auto = $("#auto-start"),
    help = $("#startup-help");
  function describe() {
    help.textContent = !select.value
      ? "Select a device to see startup options."
      : auto.disabled
        ? "This running emulator is not listed by the local SDK. Start it manually before testing."
        : auto.checked
          ? "Relay waits up to 3 minutes for Android and leaves the emulator open after tests."
          : "Start the selected emulator yourself before previewing changes.";
  }
  function update() {
    auto.disabled = !installed.includes(select.value);
    auto.checked = !auto.disabled && (select.value !== current?.name || Boolean(current?.autoStart));
    describe();
  }
  select.addEventListener("change", update);
  auto.addEventListener("change", describe);
  update();
}
function deviceSetting() {
  const { device, plan } = state.testing;
  if (plan !== "android") return "";
  return `<div class="setting"><b>${icon("Play", 16)}Emulator tests · ${device ? "On" : "Off"}</b>
 <p>${device ? esc(device.name.replaceAll("_", " ")) + " · " + esc(device.suite?.split(".").at(-1) || "All instrumentation tests") + (device.autoStart ? " · Auto-start on" : " · Manual start") + (deployEnabled() ? " · Install and launch after Apply" : "") + (appSteps().length ? ` · Verify after launch (${appSteps().length} steps)${device.autoRepair ? " · Auto-repair on" : ""}` : "") : "Run Android tests on a virtual device. Relay can start it when needed."}</p>
 ${actionButton("device-choose", "Settings", device ? "Configure emulator" : "Set up emulator")}</div>`;
}
function commandSettings() {
  const c = commandPlan();
  show(
    "Project commands",
    `<div class="device-settings command-settings">
  <p>Use installed command-line tools for this repository. Each command runs in a fresh copy and must exit with code 0 to pass.</p>
  <p>AI edits also generate edge cases for eligible standalone Python and JavaScript functions. Relay runs them in temporary folders with Python or Node.js.</p>
  <label for="project-test">Test the original project and draft</label>
  <input id="project-test" maxlength="500" autocomplete="off" value="${esc(c?.test || "")}" placeholder="node --test">
  <label for="project-verify">Verify after Apply</label>
  <input id="project-verify" maxlength="500" autocomplete="off" value="${esc(c?.verify || "")}" placeholder="node tests/smoke.js">
  <p>Examples include <code>python3 -m unittest discover</code> and <code>go test ./...</code>. Use a project test script for multiple operations. No shell operators.</p>
  ${repairSetting(c?.autoRepair)}
  <p class="device-warning">Only enable this for code you trust. Commands run with your local permissions and replace the current test plan. Keep credentials out of commands and output. ${state.external ? "The configured model may receive code and failure details." : ""}</p>
  <div class="device-actions">${actionButton("settings", "ChevronLeft", "Back")}<span class="fill"></span>${actionButton("save-commands", "Check", "Enable commands", "primary")}</div>
  </div>`,
    true,
  );
}
function testSetting() {
  const { plan, available, label } = state.testing;
  const custom =
    state.recoverySupported && !state.demo
      ? actionButton("commands", "SquareTerminal", "Configure commands")
      : "";
  if (commandPlan()) {
    const c = commandPlan();
    return `<div class="setting"><b>${icon("ListChecks")}Project commands · On</b>
    <p>Tests <code>${esc(c.test)}</code></p><p>After Apply <code>${esc(c.verify)}</code></p>
    <p>Generated edge cases for supported Python and JavaScript functions · On</p>
    <p>Repair after Apply ${c.autoRepair ? "on" : "off"}</p>${custom} ${actionButton("tests-off", "Square", "Turn off project tests")}</div>`;
  }
  if (!plan && !available)
    return state.demo
      ? ""
      : `<div class="setting"><b>${icon("ListChecks")}Project tests</b><p>Choose your own test and verification commands for this project.</p>${custom}</div>`;
  return `<div class="setting"><b>${icon("ListChecks")}Project tests · ${plan ? "On" : "Off"}</b>
    <p>${esc(label)} · ${(plan || available) === "android" ? "Runs unit tests and builds both APKs offline." : "Runs unittest discovery. AI edits also generate edge cases for eligible standalone Python functions."}</p>
    <p>Relay tests a copy before approval. Failed AI edits get up to two repair attempts. Exact replacements are tested without rewriting them.</p>
    ${actionButton(plan ? "tests-off" : "tests-confirm", plan ? "Square" : "Play", plan ? "Turn off project tests" : "Enable project tests")} ${custom}</div>`;
}
function settings() {
  show(
    "Settings",
    `<div class="setting"><b>${icon("Cpu")}Coding model</b><p>${esc(state.model || "Examples only")} · ${state.external ? "Configured API endpoint" : "Local inference"}</p>
 <p>${state.external ? "Selected file contents, queries and retrieved passages are shared with the configured endpoint." : state.model ? "The model runs on this computer. Source files and retrieved passages stay local." : "See the README for local model and API setup."}</p></div>
 <div class="setting"><b>${icon("Folder")}Workspace</b><code>${esc(state.root)}</code><p>To connect a different repository, restart Relay with <code>--repo /path/to/project</code>.</p></div>
 ${testSetting()}${deviceSetting()}
 <div class="setting"><b>${icon("ShieldCheck")}Review before writing</b><p>Agents propose edits. Only Apply changes writes to your workspace. Relay checks for newer edits before writing.</p></div>
 <button class="btn" data-action="toggle-rail">${icon("PanelLeft")}Toggle sidebar</button>`,
  );
}
function guide() {
  show(
    "Quick guide",
    `<div class="guide"><p>Start with a guided example or run your own task. Guided examples use fixed edits and real tests. New tasks use the configured model.</p>
 ${Object.entries({
   Planner: "Finds files and searches indexed documents through MCP.",
   Developer:
     "Drafts an edit to one existing file per model request. Follow-ups build on the previous proposal.",
   Reviewer:
     "Checks the diff. Enable Project tests in Settings to test drafts, generate edge cases for standalone Python and JavaScript functions, and repair failures. Android projects can also run tests on a configured emulator.",
 })
   .map(([role, desc]) => `<div>${avatar(role)}<p><strong>${role}</strong>${desc}</p></div>`)
   .join("")}
 <p>Choose Edit files for a single patch across several files. AI edit handles a shared request or separate instructions starting with each filename. Replace text changes every literal match. Inspect the proposed changes before approving. Edit request always starts from the current files on disk.</p>
 <p>Use Review files to check up to ${state.reviewLimits.files} files together. Choose a file in the report to read the exact version Relay reviewed. This action never edits or executes the selected code.</p>
 <p>Inspect the diff, checks and sources, then apply changes or download a patch. Use Undo changes to restore files if they still match.</p>
 <p>Use ⌘ K or Ctrl K for a new task. Press Enter to send a follow-up, Shift Enter for a new line, and Esc to close a panel.</p></div>`,
  );
}
function toolsView() {
  show(
    "MCP tools",
    `<p class="connected"><span class="light"></span>Relay workspace · Connected over stdio</p>
 ${task ? `<h3>Tool calls in this task</h3>${task.calls.map((c) => `<div class="call"><code>${esc(c.name)}</code><span>${esc(c.detail)}</span><small>${c.role}</small></div>`).join("") || "<p>No calls recorded.</p>"}` : ""}
 <h3>Available tools</h3>${state.tools.map((t) => `<div class="catalog"><code>${esc(t.name)}</code><p>${esc(t.description)}</p></div>`).join("")}`,
    true,
  );
}
function library() {
  show(
    "Knowledge base",
    `<p>Search the passages available to the planner. Add a text PDF, Markdown or TXT file up to 8 MB.</p>
 <form class="search" id="doc-search">${icon("Search")}<input type="search" name="q" placeholder="Search indexed documents" aria-label="Search documents" required><button class="btn">Search</button></form>
 <div id="hits"></div><div class="list-label"><h3>Documents (${state.docs.length})</h3>${actionButton("upload", "Plus", "Add document")}</div>
 ${state.docs.map((d) => `<div class="docrow">${fileIcon(d.name)}<b>${esc(d.name)}</b><small>${d.chunks} passage${d.chunks === 1 ? "" : "s"}</small><button class="ib" data-action="remove" data-id="${d.doc}" aria-label="Remove ${esc(d.name)}">${icon("Trash2", 16)}</button></div>`).join("")}
 <p class="note">Relay stores extracted text locally. Removing a document leaves citations in existing tasks.</p>`,
    true,
  );
}
function allTasks() {
  show(
    "All tasks",
    `<div class="search">${icon("Search")}<input type="search" id="query" aria-label="Search tasks" placeholder="Search tasks" autofocus></div><div id="results"></div>`,
    true,
  );
  const query = $("#query");
  function filter() {
    $("#results").innerHTML =
      state.tasks
        .filter((t) => t.title.toLowerCase().includes(query.value.toLowerCase()))
        .map(
          (t) =>
            `<button class="task-row" data-action="open" data-id="${t.id}">${statusIcon(t)}<span>${esc(t.title)}</span>${badge(t)}</button>`,
        )
        .join("") || "<p>No matching tasks.</p>";
  }
  query.oninput = filter;
  filter();
  query.focus();
}
function repo() {
  show(
    state.repo,
    `<p>${state.demo ? "This is a local copy of the sample repository." : "Connected source directory."} Choose a file to inspect its current contents.</p>
 <code class="path">${esc(state.root)}</code><div class="tree">${state.files.map((p, i) => `<button data-action="file" data-id="${i}">${fileIcon(p)}${esc(p)}${icon("ChevronRight", 14)}</button>`).join("")}</div>`,
    true,
  );
}
async function change(action) {
  const id = task.id;
  const response = await api("/api/tasks/" + id + "/" + action, "POST");
  await overview();
  await openTask(id);
  if (response.deployment) {
    mobileReview(true);
    toast(
      commandPlan()
        ? "Verifying the applied files…"
        : action === "verify-app"
          ? "Rebuilding the app for verification…"
          : action === "retry-deploy"
            ? "Retrying deployment…"
            : "Files applied. Building the debug app…",
    );
    return;
  }
  toast(
    {
      apply: "Changes applied to " + state.repo + ".",
      undo: "Original files restored.",
      discard: "Proposal discarded.",
      stop: "Task stopped.",
    }[action],
  );
}
function confirm(title, body, action, label, extra = "") {
  show(
    title,
    `<p>${body}</p>${extra}<div class="confirm"><button data-action="close" class="btn">Cancel</button><button data-action="${action}" class="btn primary">${label}</button></div>`,
  );
}
function more() {
  if (task.kind === "review") {
    show(
      "Review details",
      `<h3>${esc(task.title)}</h3><p>${esc(task.engine || state.model)} · ${esc(new Date(task.created * 1000).toLocaleString())}</p>
       <div class="menu">${actionButton("tools", "SquareTerminal", "Inspect tool calls")}
       ${["reviewed", "partial"].includes(task.status) ? `<a class="btn" href="/api/tasks/${task.id}/report">${icon("Download", 16)}Export report</a>` : ""}</div>`,
    );
    return;
  }
  show(
    "Task details",
    `<h3>${esc(task.title)}</h3>
 <p>${esc(task.engine || state.model)} · ${esc(new Date(task.created * 1000).toLocaleString())}</p>
 ${task.sample ? "<p>This guided task uses a fixed example patch. Start a new task to use the model.</p>" : ""}
 <div class="menu">${actionButton("retry", "SquarePen", "Edit as new task")}${actionButton("tools", "SquareTerminal", "Inspect tool calls")}
 ${["applied", "blocked", "ready"].includes(task.status) ? `<a class="btn" href="/api/tasks/${task.id}/patch">${icon("Download", 16)}Export patch</a>` : ""}
 ${["ready", "blocked"].includes(task.status) ? actionButton("discard", "Trash2", "Discard proposal") : ""}</div>`,
  );
}
function toggleSidebar() {
  if (matchMedia("(max-width: 1100px)").matches) document.body.classList.toggle("opened");
  else document.body.classList.toggle("collapsed");
}
async function decideFinding(index, reason) {
  const id = task.id;
  const result = await api(`/api/reviews/${id}/findings/${index}`, "POST", { reason });
  if (id !== active) return;
  task.findings[Number(index)].dismissed = result.dismissed;
  modal.close();
  drawReview();
}
async function click(action, id, el) {
  switch (action) {
    case "sidebar":
      toggleSidebar();
      break;
    case "toggle-rail":
      modal.close();
      toggleSidebar();
      break;
    case "open":
      await overview();
      await openTask(id);
      break;
    case "all":
      await overview();
      allTasks();
      break;
    case "edit-files":
    case "edit-review": {
      const path = $("#target")?.value;
      const selection = action === "edit-review" ? task.paths : path ? [path] : [];
      const focus = $("#request")?.value || "";
      await overview();
      chooseFiles(state, show, selection, focus, {});
      break;
    }
    case "review-files":
    case "review-again": {
      const repeat = action === "review-again";
      const path = $("#target")?.value;
      const focus = repeat ? task.request : $("#request")?.value || "";
      await overview();
      if (!state.model) return settings();
      chooseFiles(state, show, repeat ? task.paths : path ? [path] : [], focus.slice(0, 600));
      break;
    }
    case "dismiss": {
      const item = task.findings[Number(id)];
      show(
        "Dismiss finding",
        `<p>${esc(item.message)}</p>
        <form id="reason-form" data-index="${id}"><label for="reason">Reason for dismissal</label>
        <textarea id="reason" name="reason" maxlength="600" rows="4" required autofocus placeholder="What did you check?"></textarea>
        <small>The original finding and your note stay in the report.</small>
        <div class="confirm"><button type="button" class="btn" data-action="close">Cancel</button><button class="btn primary">Dismiss finding</button></div></form>`,
      );
      break;
    }
    case "reopen":
      await decideFinding(id, null);
      break;
    case "snapshot": {
      const source = task,
        path = source.paths[Number(id.split(":")[0])];
      const r = await api(`/api/tasks/${source.id}/snapshot?path=${encodeURIComponent(path)}`);
      if (active === source.id) showSnapshot(source, id, r.text, show);
      break;
    }
    case "new":
      newTask();
      break;
    case "retry":
      if (task.kind === "edit") {
        await overview();
        chooseFiles(state, show, task.paths, task.find == null ? task.request : "", task);
      } else newTask(task.request, task.path);
      break;
    case "suggest":
      $("#request").value =
        "In dispatch/events.py, raise TypeError if the event name is not a string. Keep the current return value.";
      $("#target").value = "dispatch/events.py";
      $("#request").focus();
      break;
    case "tools":
      toolsView();
      break;
    case "docs":
      await overview();
      library();
      break;
    case "device-choose":
      await chooseEmulator();
      break;
    case "device-save":
    case "device-off": {
      const useDevice = action === "device-save";
      const emulator = useDevice ? $("#target-avd").value : "";
      const suite = useDevice ? $("#target-suite").value : "";
      if (useDevice && (!emulator || suite === "?")) return toast("Select the emulator and test suite.");
      const autoStart = useDevice && $("#auto-start").checked;
      const deploy = useDevice && Boolean($("#deploy-app")?.checked);
      state.testing = await api("/api/testing", "POST", {
        plan: "android",
        emulator,
        suite,
        autoStart,
        ...(state.deploymentSupported ? { deploy } : {}),
        ...(deploy && state.postLaunchSupported ? { postLaunch: readSteps() } : {}),
        ...(deploy && state.recoverySupported
          ? { autoRepair: Boolean($("#check-app")?.checked && $("#auto-repair")?.checked) }
          : {}),
      });
      nav();
      drawTask();
      settings();
      break;
    }
    case "commands":
      commandSettings();
      break;
    case "save-commands": {
      const testCommand = $("#project-test").value.trim(),
        verifyCommand = $("#project-verify").value.trim();
      if (!testCommand || !verifyCommand) return toast("Enter both commands.");
      state.testing = await api("/api/testing", "POST", {
        plan: "commands",
        testCommand,
        verifyCommand,
        autoRepair: $("#auto-repair").checked,
      });
      nav();
      drawTask();
      settings();
      break;
    }
    case "tests-confirm":
      confirm(
        "Enable tests for this project?",
        `Enable automatic testing for <b>${esc(state.repo)}</b> on this computer? Only enable it for code you trust. Build scripts, tests and generated code run with your local permissions in a temporary directory. This does not isolate the rest of your computer.${state.external ? " Failure details and code may be sent to your configured model." : ""}`,
        "tests-on",
        "Enable tests",
        `<code class="path">${esc(state.root)}</code>`,
      );
      break;
    case "tests-off":
    case "tests-on":
      state.testing = await api("/api/testing", "POST", {
        plan: action === "tests-on" ? state.testing.available : "",
      });
      nav();
      drawTask();
      settings();
      break;
    case "settings":
      settings();
      break;
    case "help":
      guide();
      break;
    case "repo":
      await overview();
      repo();
      break;
    case "file": {
      const file = state.files[id],
        result = await api("/api/file?path=" + encodeURIComponent(file));
      formPin = file;
      show(
        file,
        `<div class="file-actions">${actionButton("repo", "ArrowLeft", "Files")}${actionButton("new-file", "Plus", "New task")}</div><pre>${esc(result.text)}</pre>`,
        true,
      );
      break;
    }
    case "new-file":
      newTask("", formPin);
      break;
    case "more":
      more();
      break;
    case "activity":
      mobileReview(false);
      break;
    case "inspect":
      mobileReview(true);
      break;
    case "tab":
      tab = id;
      drawReview();
      mobileReview(true);
      $("#review").scrollTop = 0;
      break;
    case "context":
    case "fold":
    case "fold-all": {
      const y = $("#review").scrollTop;
      if (action === "context") expanded.add(+id);
      else if (action === "fold") folded.has(+id) ? folded.delete(+id) : folded.add(+id);
      else if (folded.size === task.files.length) folded.clear();
      else task.files.forEach((_, i) => folded.add(i));
      drawReview();
      $("#review").scrollTop = y;
      break;
    }
    case "focus-file":
      tab = "changes";
      folded.delete(+id);
      drawReview();
      mobileReview(true);
      $("#file-" + id).scrollIntoView({ block: "start" });
      break;
    case "expand":
      $("#panels").classList.toggle("expanded");
      drawReview();
      break;
    case "close":
      modal.close();
      break;
    case "attach":
      show(
        "Target a file",
        `<label for="target">Choose the file to edit in this follow-up</label>${picker(pin)}<div class="confirm">${actionButton("pin", "Check", "Use selection", "primary")}</div>`,
      );
      break;
    case "pin":
      pin = $("#target").value;
      modal.close();
      $("#pin").innerHTML = pin
        ? `<button type="button" class="chip" data-action="unpin">${esc(pin)} ${icon("X", 14)}</button>`
        : "";
      break;
    case "unpin":
      pin = "";
      $("#pin").innerHTML = "";
      break;
    case "verify-app":
    case "retry-deploy":
      if (task.deployment.kind === "commands") {
        if (!commandPlan()) return toast("Enable the tested project commands first.");
        confirm(
          "Run verification again?",
          "Relay checks that the tested files still match before running the saved command.",
          "yes-" + action,
          "Verify again",
          confirmSteps(),
        );
        break;
      }
      confirm(
        action === "verify-app" ? "Rebuild and verify?" : "Retry deployment?",
        `Relay will rebuild the applied files, install <b>${esc(task.verification.applicationId)}</b> on <b>${esc(task.deployment.name.replaceAll("_", " "))}</b> and launch it again. The source files stay unchanged.`,
        "yes-" + action,
        action === "verify-app" ? "Rebuild &amp; verify" : "Retry deployment",
        confirmSteps(),
      );
      break;
    case "apply":
      confirm(
        deployEnabled() ? "Apply and launch?" : commandPlan() ? "Apply and verify?" : "Apply changes?",
        `Update ${task.files.length} file${task.files.length === 1 ? "" : "s"} in <b>${esc(state.repo)}</b>. ${task.verification ? "The tested patch is ready. Relay will verify that the source and tests still match." : "Relay checks that each original file is unchanged before writing."}`,
        "yes-apply",
        deployEnabled() ? "Apply &amp; launch" : commandPlan() ? "Apply &amp; verify" : "Apply changes",
        `${deployEnabled() ? `<p>Relay will then install and open <b>${esc(task.verification.applicationId)}</b> on <b>${esc(state.testing.device.name.replaceAll("_", " "))}</b>. This replaces any matching debug build. Undo restores files only.</p>${confirmSteps()}` : confirmSteps()}<code class="path">${esc(state.root)}</code>${task.files.map((f) => `<div class="docrow">${fileIcon(f.name)}${esc(f.name)}${stat(f.added, f.removed)}</div>`).join("")}`,
      );
      break;
    case "undo":
      confirm(
        "Undo changes?",
        "Restore the previous contents of the files changed by this task?" +
          (task.deployment && task.deployment.kind !== "commands"
            ? " The installed app will stay on the emulator."
            : ""),
        "yes-undo",
        "Restore files",
      );
      break;
    case "discard":
      confirm(
        "Discard proposal?",
        "This will close the proposal and keep the task in your history. Your files stay unchanged.",
        "yes-discard",
        "Discard",
      );
      break;
    case "stop":
      await change("stop");
      break;
    case "yes-retry-deploy":
    case "yes-verify-app":
    case "yes-apply":
    case "yes-undo":
    case "yes-discard":
      await change(action.slice(4));
      break;
    case "upload":
      $("#upload").click();
      break;
    case "remove":
      confirm(
        "Remove document?",
        "Remove " +
          esc(state.docs.find((d) => d.doc === id).name) +
          " from future searches? Existing tasks keep their citations.",
        "yes-remove",
        "Remove",
      );
      modal.dataset.remove = id;
      break;
    case "yes-remove":
      await api("/api/docs/" + modal.dataset.remove, "DELETE");
      await overview();
      nav();
      library();
      break;
  }
}
document.addEventListener("click", async (event) => {
  const el = event.target.closest("[data-action]");
  if (!el) return;
  try {
    await click(el.dataset.action, el.dataset.id, el);
  } catch (e) {
    toast(e.message);
  }
});
$("#upload").addEventListener("change", async (event) => {
  const f = event.target.files[0];
  if (!f) return;
  const data = new FormData();
  data.set("file", f);
  event.target.value = "";
  try {
    if (f.size > 8 * 1024 * 1024) throw Error("The file exceeds 8 MB.");
    toast("Indexing " + f.name + "…");
    await api("/api/docs", "POST", data);
    await overview();
    nav();
    if (modal.open) library();
    toast("Document indexed.");
  } catch (e) {
    toast(e.message);
  }
});
document.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target,
    values = new FormData(form);
  try {
    if (form.id === "doc-search") {
      const search = ++lastSearch;
      const hits = (await api("/api/docs/search?q=" + encodeURIComponent(values.get("q")))).sources;
      if (search === lastSearch && $("#hits"))
        $("#hits").innerHTML = hits.map(source).join("") || "<p>No matching passages.</p>";
      return;
    }
    if (form.id === "edit-form") {
      if (form.dataset.busy) return;
      const exact = form.dataset.mode === "exact";
      const input = exact
        ? { find: values.get("find"), replacement: values.get("replacement") }
        : { request: values.get("request").trim() };
      if (!exact && !input.request) return toast("Describe the change first.");
      if (exact && input.find === input.replacement) return toast("Enter different replacement text.");
      form.dataset.busy = "true";
      const result = await api("/api/edits", "POST", { ...input, paths: values.getAll("paths") });
      await overview();
      await openTask(result.id);
      return;
    }
    if (form.id === "reason-form") {
      await decideFinding(form.dataset.index, values.get("reason"));
      return;
    }
    if (!state.model) {
      settings();
      return;
    }
    const text = values.get("request").trim();
    if (form.id === "review-form") {
      if (form.dataset.busy) return;
      form.dataset.busy = "true";
      const paths = values.getAll("paths");
      const result = await api("/api/reviews", "POST", { paths, request: text });
      await overview();
      await openTask(result.id);
      return;
    }
    if (!text) {
      toast("Describe a change first.");
      return;
    }
    const follow = form.id === "follow";
    if (form.dataset.busy) return;
    form.dataset.busy = "true";
    const result = await api("/api/tasks", "POST", {
      request: text,
      parent: follow ? task.id : null,
      path: (follow ? pin : values.get("path")) || null,
    });
    await overview();
    await openTask(result.id);
  } catch (e) {
    toast(e.message);
  } finally {
    delete form.dataset.busy;
  }
});
document.addEventListener("keydown", (e) => {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
    e.preventDefault();
    newTask();
  }
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing && e.target.closest("#follow textarea")) {
    e.preventDefault();
    $("#follow").requestSubmit();
  }
  if (e.key === "Escape" && !modal.open) {
    document.body.classList.remove("opened");
    if ($("#panels")?.classList.contains("expanded")) {
      $("#panels").classList.remove("expanded");
      drawReview();
    }
  }
});
modal.addEventListener("click", (e) => {
  if (e.target === modal && e.clientX !== 0) {
    const r = modal.getBoundingClientRect();
    if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) modal.close();
  }
});
window.addEventListener("hashchange", async () => {
  const id = location.hash.slice(1);
  if (!/^[a-f0-9]{32}$/.test(id) || active === id) return;
  try {
    await overview();
    if (location.hash === "#" + id && state.tasks.some((t) => t.id === id)) await openTask(id, false);
  } catch (e) {
    toast(e.message);
  }
});
async function init() {
  try {
    await overview();
    const pick = state.tasks.find((t) => t.id === location.hash.slice(1)) || state.tasks[0];
    await openTask(pick?.id, false);
  } catch (e) {
    $("#task").innerHTML =
      `<div class="waiting">Unable to connect to Relay. ${esc(e.message)}<button class="btn" id="reload">Reconnect</button></div>`;
    $("#reload").onclick = init;
  }
}
init();

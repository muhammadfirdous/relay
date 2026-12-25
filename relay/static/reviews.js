import { $, icon, base, esc, avatar, fileIcon } from "./ui.js";

function chooseFiles(state, show, selected = [], focus = "", edit = null) {
  const { files } = state;
  const limits = edit ? state.editLimits : state.reviewLimits;
  const literal = edit && (edit.find != null || !state.model);
  const mode = edit ? "edit" : "review";
  const choices = edit
    ? `<div class="edit-modes" role="group" aria-label="Edit mode">
    <button type="button" id="mode-ai" ${state.model ? "" : "disabled"}>${icon("Sparkles", 15)}AI edit</button>
    <button type="button" id="mode-exact">${icon("SquarePen", 15)}Replace text</button></div>`
    : "";
  const fields = edit
    ? `<div id="ai-fields">
    <label class="label" for="rv-focus">What should change?</label>
    <textarea id="rv-focus" rows="4" name="request" maxlength="1600" placeholder="Describe one change across the files, or start each instruction with its filename…">${esc(focus)}</textarea>
    <small>Up to ${limits.chars.toLocaleString()} characters per file. Use a filename followed by a colon for file-specific instructions.</small></div>
    <div id="exact-fields">
    <div><label class="label" for="edit-find">Find</label><textarea id="edit-find" name="find" maxlength="800" rows="2" placeholder="Exact text">${esc(edit.find ?? "")}</textarea></div>
    <div><label class="label" for="edit-replace">Replace with</label><textarea id="edit-replace" name="replacement" maxlength="1600" rows="2" placeholder="Leave blank to remove">${esc(edit.replacement ?? "")}</textarea></div>
    <small>Matches are case sensitive. Files without matches stay unchanged.</small></div>`
    : `<label class="label" for="rv-focus">Review focus <small>Optional</small></label>
    <textarea id="rv-focus" rows="2" name="request" maxlength="600" placeholder="Look for logic errors and mismatches between files…">${esc(focus)}</textarea>`;
  show(
    edit ? "Edit files" : "Review files",
    `<form id="${mode}-form">
    ${choices}
    <p class="rv-hint">${icon("ShieldCheck", 16)}${edit ? (state.testing.plan ? (state.testing.device ? "Gradle + emulator" : esc(state.testing.label)) + " · Auto-test on" : "Preview before applying") : "Read-only review"} · Up to ${limits.files} files and ${limits.bytes / 1000} KB total</p>
    <div class="search">${icon("Search")}<input id="rv-filter" type="search" aria-label="Filter project files" placeholder="Filter by name, folder or extension" autofocus></div>
    <div class="rv-tools"><b id="rv-count" aria-live="polite"></b>
      <button type="button" id="rv-all">Select all</button><button type="button" id="rv-clear">Clear</button></div>
    <div class="rv-choices" role="group" aria-label="Project files">${files
      .map(
        (path) =>
          `<label class="rv-file" title="${esc(path)}">
       <input type="checkbox" name="paths" value="${esc(path)}" ${selected.includes(path) ? "checked" : ""}>
       ${fileLabel(path)}</label>`,
      )
      .join("")}
      <p id="rv-none" hidden>No matching files.</p></div>
    ${fields}
    ${state.external ? '<p id="rv-api">The selected source and document excerpts will go to your configured API.</p>' : ""}
    <div class="form-footer"><span id="rv-engine">${icon("Cpu", 15)}${esc(state.model)}</span>
       <button class="btn primary" type="submit" id="rv-run">${edit ? icon("FileDiff") + "Preview changes" : icon("FileSearch") + "Run review"}</button></div>
  </form>`,
    true,
  );
  const form = $(`#${mode}-form`),
    boxes = Array.from(form.querySelectorAll('[name="paths"]'));
  const visible = () => boxes.filter((b) => !b.closest("label").hidden);
  const update = () => {
    const count = boxes.filter((b) => b.checked).length,
      list = visible();
    $("#rv-count").textContent = `${count} of ${limits.files} selected`;
    $("#rv-run").disabled = !count;
    $("#rv-clear").disabled = !count;
    $("#rv-none").hidden = !!list.length;
    const free = limits.files - count;
    $("#rv-all").textContent =
      list.filter((b) => !b.checked).length > free && free > 0
        ? `Select ${free} more`
        : $("#rv-filter").value
          ? "Select matches"
          : "Select all";
    $("#rv-all").disabled = !free || list.every((b) => b.checked);
    for (const box of boxes) box.disabled = !box.checked && !free;
  };
  $("#rv-filter").oninput = (e) => {
    const q = e.target.value.toLowerCase().trim();
    for (const b of boxes) b.closest("label").hidden = !b.value.toLowerCase().includes(q);
    update();
  };
  $("#rv-filter").onkeydown = (e) => {
    if (e.key === "Enter") e.preventDefault();
  };
  $("#rv-all").onclick = () => {
    const n = limits.files - boxes.filter((b) => b.checked).length;
    visible()
      .filter((b) => !b.checked)
      .slice(0, n)
      .forEach((b) => (b.checked = true));
    update();
  };
  $("#rv-clear").onclick = () => {
    boxes.forEach((b) => (b.checked = false));
    update();
  };
  if (edit) {
    function setMode(exact) {
      form.dataset.mode = exact ? "exact" : "ai";
      $("#mode-ai").setAttribute("aria-pressed", String(!exact));
      $("#mode-exact").setAttribute("aria-pressed", String(exact));
      $("#exact-fields").hidden = !exact;
      $("#ai-fields").hidden = exact;
      $("#rv-focus").required = !exact;
      $("#edit-find").required = exact;
      if ($("#rv-api")) $("#rv-api").hidden = exact;
      $("#rv-engine").innerHTML = exact
        ? icon("HardDrive", 15) + "Local replacement"
        : icon("Cpu", 15) + esc(state.model);
    }
    $("#mode-ai").onclick = () => setMode(false);
    $("#mode-exact").onclick = () => setMode(true);
    setMode(literal);
  }
  form.onchange = update;
  update();
  $("#rv-filter").focus();
}
function fileLabel(path) {
  const folder = path.split("/").slice(0, -1).join("/");
  return `${fileIcon(path)}<span><b>${esc(base(path))}</b>${folder ? `<small>${esc(folder)}</small>` : ""}</span>`;
}
function reviewScope(t) {
  const count = t.paths.length,
    total = t.coverage.reduce((n, f) => n + f.lines, 0);
  return `<div class="feed rv-scope">
    <div class="prompt">${esc(t.request)}</div>
    <div class="rv-heading">${avatar("Planner")}<strong>Selected files</strong><small>${count} file${count === 1 ? "" : "s"}${total ? ` · ${total.toLocaleString()} lines` : ""}</small></div>
    ${t.paths.map((path, i) => `<button class="rv-file" data-action="snapshot" data-id="${i}" title="${esc(path)}" ${t.coverage.length ? "" : "disabled"}>${fileLabel(path)}${icon("ChevronRight", 14)}</button>`).join("")}
    </div><div class="rv-bottom">${icon("ShieldCheck", 16)}Read only${t.status !== "running" ? `<button data-action="edit-review" class="btn">${icon("SquarePen", 15)}Edit selected files</button>` : ""}</div>`;
}
function reviewReport(t) {
  const running = t.status === "running",
    done = ["reviewed", "partial"].includes(t.status);
  const open = t.findings.filter((f) => !f.dismissed).length;
  const summary = running
    ? t.total
      ? `Reviewing pass ${Math.min(t.passes + 1, t.total)} of ${t.total}`
      : t.phase === "Queued"
        ? "Waiting for the model"
        : "Reading source files"
    : !done
      ? t.error || "Review stopped"
      : t.status === "partial"
        ? "Review incomplete"
        : open
          ? `${open} potential issue${open === 1 ? "" : "s"}`
          : t.findings.length
            ? "No open findings"
            : t.warnings.length || t.checks.some((c) => !c.ok)
              ? "Review needs attention"
              : "No issues flagged";
  const notes = t.notes
    .map(
      (note, i) => `<div class="rv-note">
    <b>${note.cross ? "Across all files" : `Model pass ${i + 1}`}</b><small> · ${note.paths.length} file${note.paths.length === 1 ? "" : "s"}</small>
    <details><summary>${note.cross ? "Compared selected excerpts from all files" : "Reviewed source code"}</summary>${note.paths.map((p) => `<div>${esc(p)}</div>`).join("")}</details>
    </div>`,
    )
    .join("");
  const findings = t.findings
    .map(
      (f, index) => `<article class="doc rv-finding">
    <button class="rv-link" data-action="snapshot" data-id="${t.paths.indexOf(f.path)}:${f.line}">
    ${fileIcon(f.path)}${esc(base(f.path))} · line ${f.line}${icon("ArrowUpRight", 14)}</button>
    <small>${esc(f.origin)}</small><p>${esc(f.message)}</p><pre>${esc(f.code)}</pre>
    ${f.related ? `<button class="rv-link" data-action="snapshot" data-id="${t.paths.indexOf(f.related)}">Compare ${esc(base(f.related))}${icon("ArrowUpRight", 14)}</button>` : ""}
    ${
      f.dismissed
        ? `<p class="rv-dismissed"><strong>Dismissed</strong> · ${esc(f.dismissed)}</p>
      <button class="chip" data-action="reopen" data-id="${index}">${icon("RotateCcw", 14)}Reopen</button>`
        : `${f.suggestion ? `<p><strong>Suggested fix</strong> ${esc(f.suggestion)}</p>` : ""}
    ${done ? `<button class="chip" data-action="dismiss" data-id="${index}">${icon("X", 14)}Dismiss</button>` : ""}`
    }</article>`,
    )
    .join("");
  return `<div class="reader rv-report">
    <div class="rv-heading">${avatar("Reviewer")}<strong>Reviewer</strong>
    <button data-action="tools" class="chip" title="Inspect tool calls">${icon("Cable", 14)}${t.calls.length} calls</button></div>
    <h2 role="status">${running ? `<span class="spin">${icon("LoaderCircle")}</span>` : ""}${esc(summary)}</h2>
    <p>${running ? "You can return to this review from Recent tasks." : done ? (open ? "Open a finding to inspect the source. Relay did not run the project." : t.findings.length ? "Review notes are saved with the original findings below." : "This is a source review. Relay did not run the project or its tests.") : "Run a new review to try again."}</p>
    ${t.warnings.map((w) => `<p class="rv-warning">${esc(w)}</p>`).join("")}
    ${open ? findings : ""}
    ${t.checks.length ? `<div class="rv-checks">${t.checks.map((c) => `<div class="${c.ok ? "rv-ok" : "rv-bad"}">${icon(c.ok ? "CircleCheck" : "TriangleAlert", 17)}<span><strong>${esc(c.name)}</strong><small>${esc(c.detail)}</small></span></div>`).join("")}</div>` : ""}
    ${!open && findings ? `<h3>Dismissed findings · ${t.findings.length}</h3>${findings}` : ""}
    ${notes ? `<h3>Model coverage</h3>${notes}` : ""}
    </div>`;
}
function showSnapshot(t, id, text, show) {
  const [index, line] = id.split(":").map(Number),
    path = t.paths[index];
  const lines = text.split(/\r\n|\r|\n/);
  const code = lines
    .map((s, i) => `<span ${line === i + 1 ? 'id="rv-line"' : ""}><i>${i + 1}</i>${esc(s)}</span>`)
    .join("");
  show(
    base(path),
    `<small class="rv-caption">Review snapshot · ${esc(path)}</small><pre class="rv-source" tabindex="0">${code}</pre>`,
    true,
  );
  $("#rv-line")?.scrollIntoView({ block: "center" });
}

export { chooseFiles, reviewScope, reviewReport, showSnapshot };

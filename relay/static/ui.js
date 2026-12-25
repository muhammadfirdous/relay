import { icons } from "./icons.js";
export const $ = (s) => document.querySelector(s);
export const esc = (s = "") =>
  String(s).replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );
export const icon = (name, size = 17) =>
  `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${icons[name] || ""}</svg>`;
export const ib = (action, name, label) =>
  `<button type="button" class="ib" data-action="${action}" title="${label}" aria-label="${label}">${icon(name)}</button>`;
export const base = (path) => path.split("/").pop();
export const fileIcon = (path) =>
  path.endsWith(".py")
    ? '<img width="16" height="16" alt="" src="/static/icons/python.svg">'
    : path.toLowerCase().endsWith(".pdf")
      ? `<span class="pdf">${icon("FileText", 15)}</span>`
      : icon("FileCode", 16);

const faces = {
  Planner: [
    "...XX....XX...",
    "....X....X....",
    "..XXXXXXXXXX..",
    ".XXXXXXXXXXXX.",
    ".XX..XXXX..XX.",
    "XXX..XXXX..XXX",
    "XXX..XXXX..XXX",
    ".XXXXXXXXXXXX.",
    "..XXXXXXXXXX..",
    "...XX....XX...",
    "..XX......XX..",
  ],
  Developer: [
    ".....XXXX.....",
    "......XX......",
    "..XXXXXXXXXX..",
    ".XXXXXXXXXXXX.",
    "XXXXXXXXXXXXXX",
    "XX..........XX",
    "XX..XX..XX..XX",
    "XX..........XX",
    ".XXXXXXXXXXXX.",
    "...X.X..X.X...",
    "..XX.X..X.XX..",
  ],
  Reviewer: [
    "......XX......",
    "....XXXXXX....",
    "..XXXXXXXXXX..",
    ".XXXXXXXXXXXX.",
    ".XX..XXXX..XX.",
    ".XX..XXXX..XX.",
    ".XXXXXXXXXXXX.",
    ".XXXX....XXXX.",
    ".XXXXXXXXXXXX.",
    ".XXX.XXXX.XXX.",
    ".XX...XX...XX.",
  ],
};
export function avatar(role) {
  let path = "";
  faces[role].forEach((row, y) =>
    [...row].forEach((cell, x) => {
      if (cell === "X") path += `M${x} ${y}h1v1h-1z`;
    }),
  );
  return `<svg class="face ${role}" viewBox="0 0 14 11" aria-hidden="true" shape-rendering="crispEdges"><path d="${path}" fill="currentColor"/></svg>`;
}
export const statuses = {
  reviewed: "Reviewed",
  partial: "Incomplete",
  ready: "Ready for review",
  applied: "Applied",
  running: "Working",
  failed: "Failed",
  cancelled: "Stopped",
  blocked: "Needs revision",
  discarded: "Discarded",
};
export const badge = (t) => `<span class="badge ${t.status}"><i></i>${statuses[t.status]}</span>`;
export const statusIcon = (t) =>
  icon(
    {
      reviewed: "FileSearch",
      partial: "TriangleAlert",
      ready: "GitPullRequest",
      applied: "CircleCheck",
      running: "LoaderCircle",
      failed: "CircleX",
      blocked: "TriangleAlert",
      cancelled: "Square",
      discarded: "CircleDashed",
    }[t.status],
    15,
  );
export const source = (s) =>
  `<article class="doc"><b>${fileIcon(s.name)}${esc(s.name)}<small>Page ${s.page}</small></b><p>${esc(s.text)}</p></article>`;
export const stat = (add, del) => `<span class="stats"><span>+${add}</span><span>−${del}</span></span>`;

function lines(file, index, expanded) {
  // Keep a little context next to each change. Reveal the entire file on demand.
  let html = "";
  for (let n = 0; n < file.rows.length; n++) {
    const [old, neo, sign, code] = file.rows[n];
    if (sign === " " && !expanded && (n === 0 || file.rows[n - 1][2] === " ")) {
      let end = n;
      while (end < file.rows.length && file.rows[end][2] === " ") end++;
      if (end - n >= 6) {
        const skip = end - n - 1;
        html += `<button class="show-context" data-action="context" data-id="${index}">${icon("ChevronDown", 13)}Show ${skip} unchanged lines</button>`;
        n += skip - 1;
        continue;
      }
    }
    html += `<div class="line ${sign === "+" ? "add" : sign === "-" ? "del" : ""}"><span>${old ?? ""}</span><span>${neo ?? ""}</span><span>${sign}</span><code>${code}</code></div>`;
  }
  return html;
}
export function changes(t, folded, expanded) {
  return t.files
    .map(
      (f, i) => `<div class="filebox" id="file-${i}">
  <button data-action="fold" data-id="${i}" class="filebar" aria-expanded="${!folded.has(i)}">
   ${icon(folded.has(i) ? "ChevronRight" : "ChevronDown", 15)}${fileIcon(f.name)}
   <span class="filename">${esc(f.name).replaceAll("/", "/<wbr>")}</span> ${stat(f.added, f.removed)}
  </button>
  ${folded.has(i) ? "" : `<div class="hscroll" tabindex="0" aria-label="Changes to ${esc(f.name)}"><div class="diff">${lines(f, i, expanded.has(i))}</div></div>`}
 </div>`,
    )
    .join("");
}
function edgeReport(e) {
  if (!e) return "";
  const rows = e.rows
    .map((row) => {
      const args = row.args.map((x) => JSON.stringify(x)).join(", ");
      const observed = row.error || JSON.stringify(row.actual);
      return `<li class="${row.ok ? "passed" : "failed"}">
       ${icon(row.ok ? "CircleCheck" : "CircleX", 15)}
       <div><small>${esc(row.path)} · ${row.ok ? "Passed" : "Failed"}</small>
       <code>${esc(row.name)}(${esc(args)})</code>
       <span>Expected <code>${esc(JSON.stringify(row.expected))}</code> · Got <code>${esc(observed)}</code></span></div>
    </li>`;
    })
    .join("");
  return `<details class="edge-report" ${e.failed ? "open" : ""}><summary>Generated edge cases · ${e.total - e.failed} of ${e.total} passed</summary><ul>${rows}</ul></details>`;
}

function runBody(r) {
  if (r.edges) return esc(r.summary) + edgeReport(r.edges);
  const e = r.emulator;
  if (!e)
    return (
      esc(r.summary) +
      (r.detail ? `<pre>${esc(r.detail).replaceAll(/\.(?=[A-Za-z_])/g, ".<wbr>")}</pre>` : "")
    );
  const status = e.skipped ? `${e.skipped} skipped` : e.failed ? `${e.failed} failed` : `${e.total} passed`;
  const lines = e.cases.map((c) => esc(c.split(".").slice(-2).join("."))).join("<br>");
  const compact = r.detail
    .split("\n")
    .map((l) => (e.cases.includes(l) ? l.split(".").at(-1) : l))
    .join("\n");
  return `<div class="device-result"><span>Unit · ${esc(r.unitTotal)} passed</span>
 <details><summary>Emulator · ${esc(status)}</summary>
 <div>${esc(e.serial)} · API ${esc(e.api)} · ${esc(e.seconds)}s<br>${lines}</div></details></div>
 ${compact ? `<pre>${esc(compact)}</pre>` : ""}`;
}
function testHistory(t) {
  const runs = t.runs || [];
  const last = runs.at(-1);
  const success = !!t.verification && last?.ok;
  const active = t.status === "running";
  const title = success
    ? `${last.total} test${last.total === 1 ? "" : "s"} passed`
    : active
      ? "Testing the draft"
      : t.status === "cancelled"
        ? "Testing stopped"
        : "Tests need attention";
  const target = t.testDevice;
  const custom = t.commandPlan;
  const startup = t.emulatorStartup;
  const boot =
    startup?.mode === "started"
      ? `Started automatically in ${esc(startup.seconds)}s`
      : startup?.mode === "waited"
        ? `Waited ${esc(startup.seconds)}s for startup`
        : "Already running";
  const subtitle = custom
    ? `Preview · ${esc(custom.test)}<br>After Apply · ${esc(custom.verify)}`
    : target
      ? `${esc(target.name.replaceAll("_", " "))} · ${esc(target.suite?.split(".").at(-1) || "All instrumentation tests")}`
      : t.testPlan === "android"
        ? "Gradle runs unit tests and builds the debug app and test APK. This run does not include an emulator."
        : "Python unittest runs against a temporary copy of this project.";
  return `<section class="test-history" aria-label="Project tests">
 <div class="test-heading ${success ? "is-passing" : active ? "is-active" : "is-blocked"}"><div><div class="test-kicker">${custom ? "Project commands" : target ? "Android Gradle + emulator" : t.testPlan === "android" ? "Android Gradle" : "Python unittest"}</div><h2>${custom && success ? (last.edges ? "Command and edge cases passed" : "Test command passed") : esc(title)}</h2></div>
 ${success ? icon("CircleCheck", 27) : active ? icon("LoaderCircle", 24) : icon("TriangleAlert", 24)}</div>
 <p>${subtitle}${startup ? `<span class="device-started">${icon("CircleCheck", 14)} ${boot} · ${esc(startup.serial)}</span>` : ""}</p>
 ${t.edgeTests?.length ? `<p>Relay generated these checks from the request and original code. Review the expected values before applying. <a href="/api/tasks/${esc(t.id)}/edge-tests" download>Download cases</a></p>` : ""}
 ${(t.edgeNotes || []).map((note) => `<p>${esc(note)}</p>`).join("")}
 <div class="test-runs">${runs
   .map((r) => {
     const label = r.label.split(" ·")[0];
     const fixIndex = label === "First draft" ? 0 : Number(label.match(/^Repair (\d+)/)?.[1]);
     const fix = r.ok ? null : t.repairs?.[fixIndex];
     const edits = fix?.diff.split("\n").filter((l) => /^[+-]/.test(l) && !/^(---|\+\+\+)/.test(l));
     return `<div class="test-run ${r.ok ? "good" : "broken"}">
 <div class="run-title">${icon(r.ok ? "CircleCheck" : "CircleX", 18)}<strong>${esc(r.label)}</strong><small>${r.seconds > 0 ? esc(r.seconds + "s") : ""}</small></div>
 <div class="run-body">${runBody(r)}
 ${
   fix
     ? `<div class="repair-caption">${icon("Sparkles", 14)}Auto-fix · ${esc(base(fix.path))}</div>
 <div class="repair-diff">${edits.map((l) => `<code class="${l[0] === "+" ? "fixed" : "fault"}">${esc(l[0] + " " + l.slice(1).trimStart())}</code>`).join("")}</div>`
     : ""
 }
 </div></div>`;
   })
   .join("")}</div>
 ${active ? `<p aria-live="polite">${esc(t.progress || "Waiting for the draft…")}</p>` : ""}
 </section>`;
}
export const stepNames = { enter: "Enter text", tap: "Tap", text: "Check text", visible: "Check visibility" };

export function stepList(steps) {
  return `<ol class="app-steps">${steps
    .map((step, i) => {
      const status = step.status;
      const symbol = status === "passed" ? "CircleCheck" : status === "failed" ? "CircleX" : "Play";
      const value =
        step.action === "text" || step.action === "enter"
          ? `<span class="step-value">${step.value ? esc(step.value) : "Empty text"}</span>`
          : "";
      return `<li class="${status || "planned"}"><span class="step-index" aria-label="${esc(status || "Step")} ${i + 1}">${status ? icon(symbol, 16) : i + 1}</span><div><span>${esc(stepNames[step.action])}</span> <code>${esc(step.id)}</code>${value}</div></li>`;
    })
    .join("")}</ol>`;
}

function recoveryReport(d) {
  const r = d.recovery;
  if (!r) return "";
  return `<details class="recovery-log" ${d.status === "failed" ? "open" : ""}><summary>${esc(r.attempts.length)} repair attempt${r.attempts.length === 1 ? "" : "s"} · ${d.repaired ? "Correction saved" : r.status === "running" ? "In progress" : "No correction saved"}</summary>
  <strong>Initial failure</strong><pre>${esc(r.cause)}</pre>
  ${r.attempts
    .map((a) => {
      const result = a.test?.emulator;
      const changes = a.diff
        ?.split("\n")
        .filter((s) => /^[+-]/.test(s) && !s.startsWith("+++") && !s.startsWith("---"))
        .map((s) => `<code class="${s.startsWith("+") ? "fixed" : "fault"}">${esc(s)}</code>`)
        .join("");
      return `<strong>Attempt ${a.number} · ${esc(a.status)}${a.path ? " · " + esc(base(a.path)) : ""}</strong>
    ${changes ? `<div class="repair-diff">${changes}</div>` : ""}
    ${edgeReport(a.edges)}
    ${a.error ? `<pre>${esc(a.error)}</pre>` : ""}
    ${a.test?.ok ? `<p>${result ? `${a.test.total} unit tests · ${result.total} emulator tests` : "Test command passed"}${a.verify?.ok ? " · Verification passed" : ""}</p>` : ""}`;
    })
    .join("")}
  </details>`;
}
function deploymentResult(d, canVerify) {
  if (!d) return "";
  const failed = d.status === "failed",
    launched = d.status === "launched";
  const report = d.interaction;
  if (d.kind === "commands") {
    const passed = d.status === "verified";
    const title = failed
      ? "Verification failed"
      : passed
        ? d.repaired
          ? "Repaired and verified"
          : "Verification passed"
        : d.recovery
          ? "Repairing the change…"
          : "Verifying the applied files…";
    return `<section role="status" class="deployment ${failed ? "broken" : passed ? "launched" : ""}"><h2>${icon(failed ? "CircleX" : passed ? "CircleCheck" : "Play", 18)}${title}</h2>
      <p>${esc(d.message)}${d.seconds != null ? ` · ${d.seconds}s` : ""}</p>${recoveryReport(d)}
      ${failed || passed ? `<button class="btn" data-action="${failed ? "retry-deploy" : "verify-app"}">${icon("RotateCcw", 15)}Verify again</button>` : ""}</section>`;
  }
  const title = d.repaired
    ? "App repaired and verified"
    : d.recovery?.status === "running"
      ? "Repairing the app…"
      : report
        ? failed
          ? "Post-launch check failed"
          : launched
            ? "App launched and verified"
            : "Checking the app…"
        : failed
          ? "Deployment failed"
          : launched
            ? d.update
              ? "App updated and launched"
              : "App installed and launched"
            : "Deploying app…";
  const target = [d.name.replaceAll("_", " "), d.serial, d.seconds != null ? `${d.seconds}s` : ""]
    .filter(Boolean)
    .map(esc)
    .join(" · ");
  return `<section class="deployment ${failed ? "broken" : launched ? "launched" : ""}" role="status">
  <h2>${icon(failed ? "CircleX" : launched ? "CircleCheck" : "Play", 18)}${title}</h2>
  <p>${target}</p><code>${esc(d.applicationId)}</code>
  <p>${failed ? (d.launched ? "App launched. " : "Files applied. ") : ""}${esc(d.message)}</p>
  ${recoveryReport(d)}
  ${report ? `<div class="step-count">${report.passed} of ${report.total} steps passed${report.seconds != null ? ` · ${report.seconds}s` : ""}</div>${stepList(report.steps)}` : ""}
  ${canVerify && launched ? `<button data-action="verify-app" class="btn">${icon("Play", 15)}Rebuild &amp; verify</button>` : ""}
  ${failed ? `<button data-action="retry-deploy" class="btn">${icon("RotateCcw", 15)}Retry deployment</button>` : ""}
  </section>`;
}
export function checks(t, canVerify = false) {
  return `<div class="reader">${deploymentResult(t.deployment, canVerify)}${t.testPlan ? testHistory(t) : ""}<h2>Review checks</h2>
 <p>${t.testPlan ? "Apply requires a passing draft and unchanged project inputs." : t.sample ? "Unit tests ran against the proposed example files in a temporary directory." : "This preview has static checks only. You can enable project tests in Settings for supported projects."}</p>
 ${t.checks.map((c) => `<div class="checkrow"><span class="${c.ok ? "ok" : "bad"}">${icon(c.ok ? "CircleCheck" : "CircleX", 19)}</span><div><strong>${esc(c.name)}</strong><small>${esc(c.detail)}</small></div></div>`).join("") || "<p>No checks recorded yet.</p>"}</div>`;
}
export function sources(t) {
  return `<div class="reader"><h2>Retrieved sources</h2>${t.sources.map(source).join("") || "<p>No matching passages in the knowledge base.</p>"}
 <button data-action="docs" class="btn">${icon("Library")}Open knowledge base</button></div>`;
}

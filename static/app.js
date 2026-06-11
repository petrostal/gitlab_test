const preflightDetails = document.getElementById("preflight-details");
const mtrBadge = document.getElementById("mtr-badge");
const mtrBlock = document.getElementById("mtr-block");
const mtrShell = document.getElementById("mtr-shell");
const mtrCommands = document.getElementById("mtr-commands");
const refreshPreflight = document.getElementById("refresh-preflight");
const startRun = document.getElementById("start-run");
const runForm = document.getElementById("run-form");
const formMessage = document.getElementById("form-message");
const runPanel = document.getElementById("run-panel");
const runStatus = document.getElementById("run-status");
const runMeta = document.getElementById("run-meta");
const runLinks = document.getElementById("run-links");
const commandsBody = document.getElementById("commands-body");
const tail = document.getElementById("tail");
const imageInput = document.getElementById("image");
const registryInput = document.getElementById("registry_host");
const commandPreview = document.getElementById("command-preview");
const copyCommandPreview = document.getElementById("copy-command-preview");
const commandPreviewMessage = document.getElementById("command-preview-message");

let preflightState = null;
let currentRunId = null;
let pollTimer = null;

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function badgeClass(installed) {
  return installed ? "badge" : "badge bad";
}

function shQuote(value) {
  const text = String(value ?? "");
  if (text.length === 0) return "''";
  if (/^[A-Za-z0-9_@%+=:,./-]+$/.test(text)) return text;
  return `'${text.replaceAll("'", `'"'"'`)}'`;
}

function normalizeHostForPreview(rawValue, fallback) {
  let value = String(rawValue || fallback || "").trim();
  if (value.includes("://")) {
    try {
      value = new URL(value).host;
    } catch {
      value = value.replace(/^[A-Za-z][A-Za-z0-9+.-]*:\/\//, "");
    }
  }
  value = value.replace(/^\/+|\/+$/g, "");
  if (value.includes("/")) value = value.split("/")[0];
  let networkHost = value;
  const hostParts = value.split(":");
  if (hostParts.length === 2 && /^\d+$/.test(hostParts[1])) {
    networkHost = hostParts[0];
  }
  return { host: value || fallback || "", networkHost: networkHost || value || fallback || "" };
}

function intFromInput(id, fallback, minimum, maximum) {
  const element = document.getElementById(id);
  const parsed = Number.parseInt(element.value, 10);
  if (Number.isNaN(parsed)) return fallback;
  return Math.max(minimum, Math.min(maximum, parsed));
}

function runtimePreviewCommands(runtime) {
  if (runtime === "podman") {
    return [
      ['podman version', '01-runtime-version.txt'],
      ['podman info', '02-runtime-info.txt'],
      ['podman --log-level=debug pull "$IMAGE"', '60-image-pull.txt'],
    ];
  }
  if (runtime === "containerd") {
    return [
      ['ctr version', '01-runtime-version.txt'],
      ['ctr plugins ls', '02-runtime-info.txt'],
      ['ctr images pull "$IMAGE"', '60-image-pull.txt'],
    ];
  }
  return [
    ['docker version', '01-runtime-version.txt'],
    ['docker info', '02-runtime-info.txt'],
    ['docker --debug pull "$IMAGE"', '60-image-pull.txt'],
  ];
}

function logged(command, filename) {
  return `${command} 2>&1 | tee "$OUT_DIR/${filename}"`;
}

function buildCommandPreview() {
  const payload = payloadFromForm();
  const registry = normalizeHostForPreview(payload.registry_host, "registry.gitlab.com");
  const gitlab = normalizeHostForPreview(payload.gitlab_host, "gitlab.com");
  const image = payload.image || "registry.gitlab.com/group/project/image:tag";
  const testedUser = payload.tested_username || "unknown-user";
  const networkProfile = payload.network_profile || "vpn";
  const runtime = payload.runtime || "docker";
  const pingCount = intFromInput("ping_count", 100, 5, 500);
  const mtrCount = intFromInput("mtr_count", 100, 5, 500);
  const curlRepeats = intFromInput("curl_repeats", 5, 1, 50);
  const pullTimeoutSeconds = intFromInput("pull_timeout_seconds", 900, 30, 7200);

  const lines = [
    "# Manual equivalent of the web-app diagnostics.",
    "# Update the form above to refresh these values.",
    "# Run this block in sh, bash, or zsh.",
    'export PATH="/opt/homebrew/sbin:/usr/local/sbin:/opt/homebrew/bin:/usr/local/bin:$PATH"',
    `IMAGE=${shQuote(image)}`,
    `REGISTRY_HOST=${shQuote(registry.host)}`,
    `REGISTRY_NET_HOST=${shQuote(registry.networkHost)}`,
    `GITLAB_HOST=${shQuote(gitlab.host)}`,
    `GITLAB_NET_HOST=${shQuote(gitlab.networkHost)}`,
    `TESTED_USERNAME=${shQuote(testedUser)}`,
    `NETWORK_PROFILE=${shQuote(networkProfile)}`,
    `RUNTIME=${shQuote(runtime)}`,
    `PING_COUNT=${pingCount}`,
    `MTR_COUNT=${mtrCount}`,
    `CURL_REPEATS=${curlRepeats}`,
    `PULL_TIMEOUT_SECONDS=${pullTimeoutSeconds}`,
    'RUN_ID="$(date -u +%Y%m%dT%H%M%SZ)-${TESTED_USERNAME}-${NETWORK_PROFILE}-${RUNTIME}"',
    'OUT_DIR="artifacts/manual-${RUN_ID}"',
    'mkdir -p "$OUT_DIR"',
    'printf "%s\\n" "IMAGE=$IMAGE" "REGISTRY_HOST=$REGISTRY_HOST" "GITLAB_HOST=$GITLAB_HOST" "TESTED_USERNAME=$TESTED_USERNAME" "NETWORK_PROFILE=$NETWORK_PROFILE" "RUNTIME=$RUNTIME" "PING_COUNT=$PING_COUNT" "MTR_COUNT=$MTR_COUNT" "CURL_REPEATS=$CURL_REPEATS" "PULL_TIMEOUT_SECONDS=$PULL_TIMEOUT_SECONDS" | tee "$OUT_DIR/00-input.txt"',
    'date -u | tee "$OUT_DIR/00-start-time.txt"',
    'hostname 2>&1 | tee "$OUT_DIR/00-hostname.txt"',
    'uname -a 2>&1 | tee "$OUT_DIR/00-uname.txt"',
    'echo "$SHELL" 2>&1 | tee "$OUT_DIR/00-shell.txt"',
    'env | grep -iE "proxy|vpn|http|https|no_proxy" 2>&1 | tee "$OUT_DIR/00-proxy-env.txt" || true',
    'command -v mtr 2>&1 | tee "$OUT_DIR/00-mtr-path.txt" || { echo "mtr is required"; exit 1; }',
    "",
  ];

  lines.push(
    "",
    logged('scutil --proxy', '03-scutil-proxy.txt'),
    logged('ifconfig', '04-ifconfig.txt'),
    logged('netstat -rn', '05-netstat-rn.txt'),
    logged('route get "$REGISTRY_NET_HOST"', '06-route-registry.txt'),
    logged('sudo -n mtr -rwzc "$MTR_COUNT" "$REGISTRY_NET_HOST"', '40-mtr-registry.txt'),
    logged('sudo -n mtr -rwzc "$MTR_COUNT" "$GITLAB_NET_HOST"', '41-mtr-gitlab.txt'),
    "",
  );

  for (const [command, filename] of runtimePreviewCommands(runtime).slice(0, 2)) {
    lines.push(logged(command, filename));
  }

  lines.push(
    "",
    logged('dig "$REGISTRY_NET_HOST" +stats', '10-dns-registry-default.txt'),
    logged('dig @1.1.1.1 "$REGISTRY_NET_HOST" +stats', '10-dns-registry-cloudflare.txt'),
    logged('dig @8.8.8.8 "$REGISTRY_NET_HOST" +stats', '10-dns-registry-google.txt'),
    'i=1; while [ "$i" -le 10 ]; do date -u; dig +short "$REGISTRY_NET_HOST"; i=$((i + 1)); sleep 2; done 2>&1 | tee "$OUT_DIR/12-dns-consistency.txt"',
    "",
    logged(runtimePreviewCommands(runtime)[2][0], runtimePreviewCommands(runtime)[2][1]),
    "",
    logged('ping -c "$PING_COUNT" "$REGISTRY_NET_HOST"', '20-ping-registry.txt'),
    logged('ping -c "$PING_COUNT" "$GITLAB_NET_HOST"', '21-ping-gitlab.txt'),
    logged('traceroute "$REGISTRY_NET_HOST"', '30-traceroute-registry.txt'),
    logged('traceroute "$GITLAB_NET_HOST"', '31-traceroute-gitlab.txt'),
    "",
    logged('curl -vkI --connect-timeout 10 "https://$REGISTRY_HOST/v2/"', '50-curl-registry-v2-head.txt'),
    logged(`curl -o /dev/null -sS --connect-timeout 10 -w 'dns=%{time_namelookup} connect=%{time_connect} tls=%{time_appconnect} firstbyte=%{time_starttransfer} total=%{time_total} code=%{http_code}\\n' "https://$REGISTRY_HOST/v2/"`, '51-curl-registry-v2-timing.txt'),
    `i=1; while [ "$i" -le "$CURL_REPEATS" ]; do date -u; curl -o /dev/null -sS --connect-timeout 10 -w 'dns=%{time_namelookup} connect=%{time_connect} tls=%{time_appconnect} firstbyte=%{time_starttransfer} total=%{time_total} code=%{http_code}\\n' "https://$REGISTRY_HOST/v2/"; i=$((i + 1)); sleep 1; done 2>&1 | tee "$OUT_DIR/52-curl-registry-v2-timing-repeated.txt"`,
    "",
    'tar -czf "${OUT_DIR}.tar.gz" "$OUT_DIR"',
    'echo "Manual artifact archive: ${OUT_DIR}.tar.gz"',
  );

  if (!payload.image) {
    lines.unshift("# IMAGE is still empty in the form. Fill it before running this block.");
  }
  commandPreview.textContent = lines.join("\n");
}

function renderPreflight(data) {
  preflightState = data;
  const tools = data.tools || {};
  const runtimes = data.runtimes || {};
  const rows = [];

  rows.push(`<div class="tool-list"><strong>Network tools</strong>`);
  for (const name of ["mtr", "dig", "curl", "ping", "traceroute"]) {
    const item = tools[name] || {};
    rows.push(
      `<div class="tool-row"><span>${escapeHtml(name)}</span><span class="${badgeClass(item.installed)}">${item.installed ? "found" : "missing"}</span></div>` +
      `<div class="tool-path">${escapeHtml(item.path || item.version || "")}</div>`
    );
  }
  rows.push(`</div>`);

  rows.push(`<div class="tool-list"><strong>Container runtimes</strong>`);
  for (const name of ["docker", "podman", "containerd"]) {
    const item = runtimes[name] || {};
    rows.push(
      `<div class="tool-row"><span>${escapeHtml(name)}</span><span class="${badgeClass(item.installed)}">${item.installed ? "found" : "missing"}</span></div>` +
      `<div class="tool-path">${escapeHtml(item.path || "")}</div>`
    );
  }
  rows.push(`</div>`);

  preflightDetails.innerHTML = rows.join("");
  const mtrInstalled = Boolean(tools.mtr && tools.mtr.installed);
  const detectedShell = (tools.mtr && tools.mtr.detected_shell) || data.detected_shell || {};
  const installCommands = (tools.mtr && tools.mtr.install_commands) || ["brew install mtr"];
  mtrBadge.textContent = mtrInstalled ? "mtr ready" : "mtr missing";
  mtrBadge.className = mtrInstalled ? "badge" : "badge bad";
  mtrBlock.classList.toggle("hidden", mtrInstalled);
  mtrShell.textContent = `Detected shell: ${detectedShell.path || "unknown"}. Run these commands, then click Recheck tools.`;
  mtrCommands.textContent = installCommands.join("\n");
  startRun.disabled = !mtrInstalled;
  if (!mtrInstalled) {
    formMessage.textContent = "Install mtr before starting diagnostics.";
  } else if (formMessage.textContent === "Install mtr before starting diagnostics.") {
    formMessage.textContent = "";
  }
}

async function loadPreflight() {
  mtrBadge.textContent = "checking";
  mtrBadge.className = "badge muted";
  const response = await fetch("/api/preflight");
  if (!response.ok) {
    throw new Error(`preflight failed: ${response.status}`);
  }
  renderPreflight(await response.json());
}

function payloadFromForm() {
  const formData = new FormData(runForm);
  const payload = {};
  for (const [key, value] of formData.entries()) {
    payload[key] = value;
  }
  return payload;
}

function renderRun(run) {
  runPanel.classList.remove("hidden");
  runStatus.textContent = run.status || "unknown";
  runStatus.className = "badge muted";
  if (run.status === "completed") runStatus.className = "badge";
  if (run.status === "failed") runStatus.className = "badge bad";
  if (run.status === "running") runStatus.className = "badge warn";

  runMeta.innerHTML = [
    `<div>Run ID: <code>${escapeHtml(run.id)}</code></div>`,
    `<div>Current step: <code>${escapeHtml(run.current_step || "")}</code></div>`,
    `<div>Run directory: <code>${escapeHtml(run.run_dir || "")}</code></div>`,
    run.error ? `<div>Error: <code>${escapeHtml(run.error)}</code></div>` : "",
  ].join("");

  const links = [];
  if (run.summary_path) links.push(`<div>Summary: <code>${escapeHtml(run.summary_path)}</code></div>`);
  if (run.archive_path) {
    links.push(`<div>Archive: <code>${escapeHtml(run.archive_path)}</code></div>`);
    links.push(`<div><a href="/api/runs/${encodeURIComponent(run.id)}/download">Download Jira archive</a></div>`);
  }
  runLinks.innerHTML = links.join("");

  commandsBody.innerHTML = (run.commands || []).map((command) => {
    let exitCode = command.exit_code;
    if (command.skipped) exitCode = "skipped";
    if (command.timed_out) exitCode = "timeout";
    return `<tr>
      <td>${escapeHtml(command.label)}</td>
      <td>${escapeHtml(exitCode ?? "")}</td>
      <td>${escapeHtml(command.duration_seconds ?? "")}</td>
      <td><code>${escapeHtml(command.filename)}</code></td>
    </tr>`;
  }).join("");

  tail.textContent = (run.tail || []).join("\n");
  tail.scrollTop = tail.scrollHeight;
}

async function pollRun(runId) {
  const response = await fetch(`/api/runs/${encodeURIComponent(runId)}`);
  if (!response.ok) {
    throw new Error(`run poll failed: ${response.status}`);
  }
  const run = await response.json();
  renderRun(run);
  if (run.status === "completed" || run.status === "failed") {
    clearInterval(pollTimer);
    pollTimer = null;
    startRun.disabled = !(preflightState && preflightState.tools && preflightState.tools.mtr && preflightState.tools.mtr.installed);
    formMessage.textContent = run.status === "completed" ? "Diagnostics completed." : "Diagnostics failed. Review generated artifacts.";
  }
}

runForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  formMessage.textContent = "Starting diagnostics...";
  startRun.disabled = true;
  try {
    const response = await fetch("/api/runs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payloadFromForm()),
    });
    const body = await response.json();
    if (!response.ok) {
      throw new Error(body.error || `request failed: ${response.status}`);
    }
    currentRunId = body.id;
    renderRun(body);
    if (pollTimer) clearInterval(pollTimer);
    pollTimer = setInterval(() => pollRun(currentRunId).catch((error) => {
      formMessage.textContent = error.message;
    }), 2000);
    await pollRun(currentRunId);
  } catch (error) {
    formMessage.textContent = error.message;
    startRun.disabled = !(preflightState && preflightState.tools && preflightState.tools.mtr && preflightState.tools.mtr.installed);
  }
});

refreshPreflight.addEventListener("click", () => {
  loadPreflight().catch((error) => {
    formMessage.textContent = error.message;
  });
});

imageInput.addEventListener("blur", () => {
  const value = imageInput.value.trim();
  const firstPart = value.split("/")[0];
  if (firstPart && (firstPart.includes(".") || firstPart.includes(":") || firstPart === "localhost")) {
    registryInput.value = firstPart;
    buildCommandPreview();
  }
});

runForm.addEventListener("input", () => {
  buildCommandPreview();
});

runForm.addEventListener("change", () => {
  buildCommandPreview();
});

copyCommandPreview.addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(commandPreview.textContent);
    commandPreviewMessage.textContent = "Commands copied.";
  } catch {
    const range = document.createRange();
    range.selectNodeContents(commandPreview);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    commandPreviewMessage.textContent = "Select and copy the highlighted commands.";
  }
});

loadPreflight().catch((error) => {
  formMessage.textContent = error.message;
});

buildCommandPreview();

"use strict";

let csrf = "";
let sampleTimer = 0;
const hostSnapshots = {};
const hostSummaries = {};
const hostHistory = {};

const PHP_CHOICES = ["8.1", "8.2", "8.3", "8.4"];

function el(tag, attrs, children) {
  const node = document.createElement(tag);
  Object.entries(attrs || {}).forEach(function (entry) {
    const key = entry[0];
    const value = entry[1];
    if (key === "text") node.textContent = value;
    else if (key === "disabled") node.disabled = Boolean(value);
    else node.setAttribute(key, value);
  });
  (children || []).forEach(function (child) {
    node.append(child);
  });
  return node;
}

function formatBytes(value) {
  if (value == null || Number.isNaN(value)) return "—";
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let size = Number(value);
  let index = 0;
  while (size >= 1024 && index < units.length - 1) {
    size /= 1024;
    index += 1;
  }
  return size.toFixed(index === 0 ? 0 : 1) + " " + units[index];
}

function formatWhen(epoch) {
  if (!epoch) return "";
  const formatted = new Date(epoch * 1000).toLocaleString("en-US", {
    timeZone: "America/New_York",
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
  return formatted + " ET";
}

function splitIps(list) {
  function isPrivate(ip) {
    if (ip.indexOf("10.") === 0 || ip.indexOf("192.168.") === 0) return true;
    const match = /^172\.(\d+)\./.exec(ip);
    return Boolean(match && Number(match[1]) >= 16 && Number(match[1]) <= 31);
  }
  return {
    public: (list || []).filter(function (ip) { return !isPrivate(ip); }),
    private: (list || []).filter(isPrivate),
  };
}

async function api(path, options) {
  const settings = options || {};
  const headers = new Headers(settings.headers || {});
  if (csrf) headers.set("X-CSRF-Token", csrf);
  if (settings.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const response = await fetch(path, {
    method: settings.method || "GET",
    headers: headers,
    body: settings.body,
    credentials: "same-origin",
  });
  const data = await response.json().catch(function () { return {}; });
  if (!response.ok) {
    if (response.status === 401 && path !== "/api/login") showLogin();
    const error = new Error(data.error || "Request failed");
    error.status = response.status;
    throw error;
  }
  return data;
}

function banner(text) {
  const node = document.getElementById("banner");
  node.hidden = !text;
  node.textContent = text || "";
}

const loginView = document.getElementById("login-view");

function setCovered(covered) {
  document.body.classList.toggle("auth-locked", covered);
  Array.from(document.body.children).forEach(function (node) {
    if (node === loginView) return;
    if (covered) node.setAttribute("inert", "");
    else node.removeAttribute("inert");
  });
}

function showLogin() {
  csrf = "";
  const fleet = document.getElementById("fleet-view");
  if (!loginView.isConnected) document.body.insertBefore(loginView, fleet);
  loginView.hidden = false;
  fleet.hidden = true;
  document.getElementById("refresh").hidden = true;
  document.getElementById("logout").hidden = true;
  setCovered(true);
  const field = loginView.querySelector("[name=username]");
  if (field) field.focus();
}

function showFleet() {
  loginView.hidden = true;
  loginView.remove();
  setCovered(false);
  document.getElementById("fleet-view").hidden = false;
  document.getElementById("refresh").hidden = false;
  document.getElementById("logout").hidden = false;
}

function confirmAction(options) {
  return new Promise(function (resolve) {
    const root = document.getElementById("modal-root");
    const previous = document.activeElement;
    const dialog = el("div", {
      class: "modal",
      role: "dialog",
      "aria-modal": "true",
      "aria-labelledby": "modal-title",
    });
    dialog.append(el("h2", { id: "modal-title", text: options.title }));
    (options.paragraphs || []).forEach(function (text) {
      dialog.append(el("p", { text: text }));
    });
    if (options.command) {
      dialog.append(el("code", { class: "mono", text: options.command }));
    }
    if (options.extra) dialog.append(options.extra);
    let input = null;
    if (options.typed) {
      input = el("input", { id: "confirm-input", autocomplete: "off", "aria-describedby": "modal-title" });
      const label = el("label", { text: "Type " + options.typed + " to confirm" }, [input]);
      dialog.append(label);
    }
    const cancel = el("button", { type: "button", class: "quiet", text: "Cancel" });
    const run = el("button", { type: "button", class: "danger", text: "Run" });
    if (input) run.disabled = true;
    dialog.append(el("div", { class: "row" }, [cancel, run]));
    const backdrop = el("div", { class: "backdrop" }, [dialog]);

    function close(value) {
      document.removeEventListener("keydown", onKey);
      root.replaceChildren();
      if (previous && previous.focus) previous.focus();
      resolve(value);
    }

    function onKey(event) {
      if (event.key === "Escape") {
        event.preventDefault();
        close(null);
        return;
      }
      if (event.key !== "Tab") return;
      const items = dialog.querySelectorAll("button, input, textarea, select");
      if (!items.length) return;
      const first = items[0];
      const last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }

    cancel.addEventListener("click", function () { close(null); });
    backdrop.addEventListener("click", function (event) {
      if (event.target === backdrop) close(null);
    });
    run.addEventListener("click", function () { close(options.extraValue ? options.extraValue() : true); });
    if (input) {
      input.addEventListener("input", function () {
        run.disabled = input.value !== options.typed;
      });
    }
    document.addEventListener("keydown", onKey);
    root.replaceChildren(backdrop);
    (input || cancel).focus();
  });
}

function jobCard(title) {
  document.getElementById("jobs-empty").hidden = true;
  const card = el("article", { class: "job" });
  card.append(el("h3", { text: title }));
  card.append(el("p", { class: "muted job-status", text: "Running" }));
  card.append(el("div", { class: "packages" }));
  card.append(el("pre", { text: "" }));
  document.getElementById("jobs").prepend(card);
  return card;
}

function renderJob(card, job) {
  card.querySelector("pre").textContent = job.output || "";
  const status = card.querySelector(".job-status");
  if (!job.done) {
    status.textContent = "Running";
    return;
  }
  card.dataset.state = job.ok ? "ok" : "fail";
  status.textContent = job.ok ? "Finished" : "Failed";
  status.className = job.ok ? "ok job-status" : "error job-status";
  const packages = card.querySelector(".packages");
  packages.replaceChildren();
  if (Array.isArray(job.packages)) {
    if (job.packages.length) {
      packages.append(el("p", { text: "Upgraded packages" }));
      const list = el("ul");
      job.packages.forEach(function (name) { list.append(el("li", { text: name })); });
      packages.append(list);
    } else if (job.ok) {
      packages.append(el("p", { text: "No packages were upgraded." }));
    }
  }
  if (job.summary) packages.append(el("p", { class: "muted", text: job.summary }));
  if (job.export_path) packages.append(el("p", { text: "Export: " + job.export_path }));
}

async function watchJob(jobId, card) {
  for (;;) {
    const job = await api("/api/jobs/" + jobId);
    renderJob(card, job);
    if (job.done) return job;
    await new Promise(function (resolve) { setTimeout(resolve, 1000); });
  }
}

async function runAction(label, section, path, payload, title) {
  const card = jobCard(title);
  try {
    const accepted = await api(path, { method: "POST", body: JSON.stringify(payload) });
    await watchJob(accepted.job_id, card);
    await loadHost(label, section, true);
  } catch (error) {
    card.dataset.state = "fail";
    card.querySelector(".job-status").textContent = "Failed";
    card.querySelector(".job-status").className = "error job-status";
    card.querySelector("pre").textContent = error.message;
  }
}

function traefikCommand(op, flags) {
  const args = [];
  if (flags.api) args.push("-a");
  if (flags.buffering) args.push("-b");
  if (flags.clear_logs) args.push("-c");
  if (flags.dev) args.push("-d");
  if (flags.log_level) args.push("-l", flags.log_level);
  if (flags.adminer) args.push("-m", flags.adminer);
  if (flags.portainer) args.push("-p");
  if (flags.staging) args.push("-s");
  const start = "/srv/rhdwp/rhdwpTraefik" + (args.length ? " " + args.join(" ") : "");
  if (op === "stop") return "/srv/rhdwp/rhdwpTraefik -k";
  if (op === "restart") return "/srv/rhdwp/rhdwpTraefik -k && " + start;
  return start;
}

function readFlags(scope) {
  function checked(name) {
    return Boolean(scope.querySelector('[name="' + name + '"]').checked);
  }
  return {
    api: checked("api"),
    buffering: checked("buffering"),
    clear_logs: checked("clear_logs"),
    dev: checked("dev"),
    portainer: checked("portainer"),
    staging: checked("staging"),
    log_level: scope.querySelector('[name="log_level"]').value,
    adminer: scope.querySelector('[name="adminer"]').value.trim(),
  };
}

const SIZE_UNITS = {
  "": 1,
  b: 1,
  k: 1000,
  kb: 1000,
  m: 1000 ** 2,
  mb: 1000 ** 2,
  g: 1000 ** 3,
  gb: 1000 ** 3,
  t: 1000 ** 4,
  tb: 1000 ** 4,
  ki: 1024,
  kib: 1024,
  mi: 1024 ** 2,
  mib: 1024 ** 2,
  gi: 1024 ** 3,
  gib: 1024 ** 3,
  ti: 1024 ** 4,
  tib: 1024 ** 4,
};

function parseSize(text) {
  if (!text) return null;
  const match = /^\s*([0-9]*\.?[0-9]+)\s*([A-Za-z]*)\s*$/.exec(String(text));
  if (!match) return null;
  const unit = match[2].toLowerCase();
  if (!Object.prototype.hasOwnProperty.call(SIZE_UNITS, unit)) return null;
  return Number(match[1]) * SIZE_UNITS[unit];
}

function parseIoTotal(text) {
  if (!text) return null;
  const parts = String(text).split("/");
  let total = 0;
  let seen = false;
  parts.forEach(function (part) {
    const size = parseSize(part);
    if (size == null) return;
    total += size;
    seen = true;
  });
  return seen ? total : null;
}

function cpuValue(container) {
  if (typeof container.cpu_percent === "number") return container.cpu_percent;
  const match = /^\s*([0-9]*\.?[0-9]+)\s*%\s*$/.exec(container.cpu || "");
  return match ? Number(match[1]) : null;
}

function memoryValue(container) {
  if (typeof container.mem_used === "number") return container.mem_used;
  const raw = container.mem_usage || "";
  const used = raw.indexOf("/") === -1 ? raw : raw.split("/")[0];
  return parseSize(used);
}

function pidValue(container) {
  if (typeof container.pids === "number" && Number.isFinite(container.pids)) return container.pids;
  const parsed = Number(String(container.pids == null ? "" : container.pids).trim());
  return Number.isFinite(parsed) ? parsed : null;
}

const CONTAINER_COLUMNS = [
  { id: "service", label: "Service", kind: "text", value: function (row) { return row.service || ""; } },
  { id: "name", label: "Container", kind: "text", value: function (row) { return row.name || ""; } },
  { id: "cpu", label: "CPU", kind: "number", value: cpuValue },
  { id: "memory", label: "Memory", kind: "number", value: memoryValue },
  { id: "net", label: "Net I/O", kind: "number", value: function (row) { return parseIoTotal(row.net_io); } },
  { id: "block", label: "Block I/O", kind: "number", value: function (row) { return parseIoTotal(row.block_io); } },
  { id: "pids", label: "PIDs", kind: "number", value: pidValue },
];

function containerRow(container) {
  const row = el("tr");
  const service = el("td");
  service.append(el("div", { text: container.service || "—" }));
  service.append(el("div", { class: "image", text: container.image || "" }));
  row.append(service);
  row.append(el("td", { text: container.name || "—" }));
  row.append(el("td", { text: container.cpu || "—" }));
  const memory = el("td");
  memory.append(el("div", { text: container.mem_usage || "—" }));
  if (container.mem_percent) memory.append(el("div", { class: "image", text: container.mem_percent }));
  row.append(memory);
  row.append(el("td", { text: container.net_io || "—" }));
  row.append(el("td", { text: container.block_io || "—" }));
  row.append(el("td", { text: container.pids == null || container.pids === "" ? "—" : String(container.pids) }));
  return row;
}

function containerTable(containers) {
  const wrap = el("div", { class: "table-wrap" });
  if (!containers.length) {
    wrap.append(el("p", { class: "muted", text: "No running containers." }));
    return wrap;
  }
  const state = { key: "", dir: "asc" };
  const table = el("table");
  const head = el("tr");
  CONTAINER_COLUMNS.forEach(function (column) {
    const button = el("button", { type: "button", class: "sort-btn" });
    button.append(el("span", { text: column.label }));
    button.append(el("span", { class: "sort-mark", "aria-hidden": "true" }));
    button.addEventListener("click", function () {
      if (state.key === column.id) state.dir = state.dir === "asc" ? "desc" : "asc";
      else {
        state.key = column.id;
        state.dir = "asc";
      }
      paint();
    });
    head.append(el("th", { scope: "col", "aria-sort": "none" }, [button]));
  });
  table.append(el("thead", {}, [head]));
  const body = el("tbody");
  table.append(body);

  function paint() {
    const headers = head.querySelectorAll("th");
    CONTAINER_COLUMNS.forEach(function (column, index) {
      let sort = "none";
      if (column.id === state.key) sort = state.dir === "desc" ? "descending" : "ascending";
      headers[index].setAttribute("aria-sort", sort);
    });
    const column = CONTAINER_COLUMNS.find(function (item) { return item.id === state.key; });
    const ordered = containers.map(function (container, index) {
      return { container: container, index: index, value: column ? column.value(container) : null };
    });
    if (column) {
      ordered.sort(function (left, right) {
        const leftMissing = left.value == null || left.value === "";
        const rightMissing = right.value == null || right.value === "";
        if (leftMissing || rightMissing) {
          if (leftMissing && rightMissing) return left.index - right.index;
          return leftMissing ? 1 : -1;
        }
        let compared = column.kind === "number"
          ? left.value - right.value
          : String(left.value).localeCompare(String(right.value), undefined, { sensitivity: "base" });
        if (state.dir === "desc") compared = -compared;
        if (compared === 0) return left.index - right.index;
        return compared;
      });
    }
    body.replaceChildren.apply(body, ordered.map(function (item) { return containerRow(item.container); }));
  }

  paint();
  wrap.append(table);
  return wrap;
}

function rollupText(rollup) {
  if (!rollup) return "0 containers";
  return rollup.containers + " running · CPU sum " + rollup.cpu_percent + "% · memory " + formatBytes(rollup.mem_used);
}

async function guarded(label, section, options, path, payload, title) {
  const accepted = await confirmAction(options);
  if (!accepted) return;
  await runAction(label, section, path, payload, title);
}

function siteActions(host, section, group) {
  const site = group.site || {};
  const name = group.id;
  const sudo = Boolean(host.meta && host.meta.sudo_nopasswd);
  const box = el("div", { class: "actions" });
  const base = "/api/hosts/" + encodeURIComponent(host.label) + "/sites/" + encodeURIComponent(name);

  if (!sudo) {
    box.append(el("p", {
      class: "warn",
      text: "Passwordless sudo is not available on this host. apt, Traefik, and rhdwpStack actions will not run. Plugin updates and database exports use Docker only.",
    }));
  }

  if (site.has_compose) {
    box.append(actionButton("Update all plugins", async function () {
      await guarded(host.label, section, {
        title: "Update plugins on " + name,
        paragraphs: ["Runs wp-cli in this stack. Installed plugins are upgraded."],
        command: "docker compose run --rm -T wp-cli wp plugin update --all",
      }, base + "/plugin-update", { confirm: name }, "Plugins " + name);
    }));
    box.append(actionButton("Export database", async function () {
      await guarded(host.label, section, {
        title: "Export database for " + name,
        paragraphs: ["Writes a SQL dump into this stack's extra/ directory."],
        command: "docker compose run --rm -T wp-cli wp db export -",
      }, base + "/db-export", { confirm: name }, "Export " + name);
    }));
  }

  if (site.has_stack) {
    const limit = el("input", { name: "limit", value: site.memory || "64M", "aria-label": "WP_MEMORY_LIMIT" });
    const maximum = el("input", { name: "maximum", value: site.max_memory || "256M", "aria-label": "WP_MAX_MEMORY_LIMIT" });
    box.append(el("label", { class: "field", text: "WP_MEMORY_LIMIT" }, [limit]));
    box.append(el("label", { class: "field", text: "WP_MAX_MEMORY_LIMIT" }, [maximum]));
    box.append(actionButton("Set memory", async function () {
      await guarded(host.label, section, {
        title: "Change memory on " + name,
        paragraphs: ["Recreates the stack with rhdwpStack -m."],
        command: "./rhdwpStack -m " + limit.value.trim() + ":" + maximum.value.trim(),
      }, base + "/memory", { confirm: name, limit: limit.value.trim(), maximum: maximum.value.trim() }, "Memory " + name);
    }, !sudo));

    box.append(actionButton("Shuffle salts", async function () {
      await guarded(host.label, section, {
        title: "Shuffle salts on " + name,
        paragraphs: ["Restarts the stack and logs every WordPress session out."],
        command: "./rhdwpStack -l",
        typed: name,
      }, base + "/salts", { confirm: name }, "Salts " + name);
    }, !sudo));

    const redisOn = site.redis === "true";
    box.append(actionButton(redisOn ? "Disable Redis" : "Enable Redis", async function () {
      await guarded(host.label, section, {
        title: (redisOn ? "Disable" : "Enable") + " Redis on " + name,
        paragraphs: ["Rebuilds the stack with rhdwpStack -e REDIS=..."],
        command: "./rhdwpStack -e REDIS=" + (redisOn ? "false" : "true"),
      }, base + "/redis", { confirm: name, enabled: !redisOn }, "Redis " + name);
    }, !sudo));

    const debugOn = site.debug === "1" || site.debug === "true" || site.debug === "on";
    box.append(actionButton(debugOn ? "Turn debug off" : "Turn debug on", async function () {
      const paragraphs = ["Sets WORDPRESS_DEBUG with rhdwpStack -d and restarts the stack."];
      if (debugOn) paragraphs.push("Turning debug off deletes site_files/wp-content/debug.log.");
      await guarded(host.label, section, {
        title: "Debug " + (debugOn ? "off" : "on") + " for " + name,
        paragraphs: paragraphs,
        command: "./rhdwpStack -d " + (debugOn ? "off" : "on"),
      }, base + "/debug", { confirm: name, mode: debugOn ? "off" : "on" }, "Debug " + name);
    }, !sudo));

    box.append(actionButton("View debug.log", async function () {
      const card = jobCard("debug.log " + name);
      try {
        const data = await api(base + "/debug-log");
        const note = data.bytes ? formatBytes(data.bytes) : "empty";
        card.querySelector(".job-status").textContent = data.truncated ? note + ", last 120KB" : note;
        card.querySelector("pre").textContent = data.text || "(no debug.log)";
        card.dataset.state = "ok";
      } catch (error) {
        card.dataset.state = "fail";
        card.querySelector("pre").textContent = error.message;
      }
    }));

    const versions = PHP_CHOICES.slice();
    if (site.php && versions.indexOf(site.php) === -1) versions.unshift(site.php);
    const select = el("select", { "aria-label": "PHP version" });
    versions.forEach(function (version) {
      const option = el("option", { value: version, text: version });
      if (version === site.php) option.selected = true;
      select.append(option);
    });
    box.append(el("label", { class: "field", text: "PHP version" }, [select]));
    box.append(actionButton("Change PHP", async function () {
      await guarded(host.label, section, {
        title: "Change PHP on " + name,
        paragraphs: ["Rebuilds the stack image tag with rhdwpStack -e PHP_VER=..."],
        command: "./rhdwpStack -e PHP_VER=" + select.value,
      }, base + "/php", { confirm: name, version: select.value }, "PHP " + name);
    }, !sudo));

    box.append(actionButton("Edit .env", async function () {
      let content = "";
      try {
        const data = await api(base + "/env");
        content = data.content || "";
      } catch (error) {
        banner(error.message);
        return;
      }
      const area = el("textarea", { "aria-label": ".env for " + name });
      area.value = content;
      const saved = await confirmAction({
        title: "Edit .env for " + name,
        paragraphs: [
          "Saves the file and runs rhdwpStack -q, which rewrites .env to the stack's canonical keys and recreates containers.",
          "Command substitution and statement separators are rejected.",
          sudo ? "" : "This host has no passwordless sudo, so the reload will fail until that is granted.",
        ].filter(Boolean),
        command: "write .env && ./rhdwpStack -q",
        typed: name,
        extra: area,
        extraValue: function () { return area.value; },
      });
      if (typeof saved !== "string") return;
      await runAction(host.label, section, base + "/env", { confirm: name, content: saved }, "Env " + name);
    }));
  }

  const facts = [
    site.virtual_host ? "host " + site.virtual_host : "",
    site.php ? "PHP " + site.php : "",
    "Redis " + (site.redis || "unset"),
    "debug " + (site.debug || "unset"),
    site.debug_log_bytes ? "log " + formatBytes(site.debug_log_bytes) : "",
  ].filter(Boolean).join(" · ");
  if (facts) box.prepend(el("p", { class: "muted", text: facts }));
  return box;
}

function actionButton(label, onClick, disabled) {
  const button = el("button", { type: "button", text: label, disabled: Boolean(disabled) });
  button.addEventListener("click", onClick);
  return button;
}

function traefikActions(host, section) {
  const box = el("div", { class: "actions" });
  const sudo = Boolean(host.meta && host.meta.sudo_nopasswd);
  const flags = el("div", { class: "checks" });
  [
    ["api", "Traefik API (-a)"],
    ["buffering", "Buffering (-b)"],
    ["clear_logs", "Clear logs (-c)"],
    ["dev", "Development (-d)"],
    ["portainer", "Portainer (-p)"],
    ["staging", "Staging certs (-s)"],
  ].forEach(function (item) {
    const input = el("input", { type: "checkbox", name: item[0] });
    flags.append(el("label", { text: item[1] }, [input]));
  });
  const level = el("select", { name: "log_level", "aria-label": "Log level" });
  level.append(el("option", { value: "", text: "Log level unchanged" }));
  ["DEBUG", "PANIC", "FATAL", "ERROR", "WARN", "INFO"].forEach(function (name) {
    level.append(el("option", { value: name, text: name }));
  });
  const adminer = el("input", { name: "adminer", placeholder: "adminer dirname", "aria-label": "Adminer project" });
  box.append(flags);
  box.append(el("label", { class: "field", text: "Log level (-l)" }, [level]));
  box.append(el("label", { class: "field", text: "Adminer (-m)" }, [adminer]));
  ["stop", "start", "restart"].forEach(function (op) {
    box.append(actionButton(op.charAt(0).toUpperCase() + op.slice(1), async function () {
      const chosen = readFlags(box);
      const paragraphs = [
        "Uses /srv/rhdwp/rhdwpTraefik. Start recreates the Traefik compose project, including down -v, which is how that script boots the proxy.",
      ];
      if (chosen.clear_logs) paragraphs.push("Clear logs (-c) deletes Traefik logs.");
      if (chosen.staging) paragraphs.push("Staging (-s) switches certificate issuance to the Let's Encrypt staging server.");
      if (op === "stop") paragraphs.push("Stop uses -k only. The checkboxes apply to start and restart.");
      await guarded(host.label, section, {
        title: "Traefik " + op + " on " + host.label,
        paragraphs: paragraphs,
        command: traefikCommand(op, chosen),
        typed: host.label,
      }, "/api/hosts/" + encodeURIComponent(host.label) + "/traefik", {
        confirm: host.label,
        op: op,
        flags: chosen,
      }, "Traefik " + op + " " + host.label);
    }, !sudo));
  });
  return box;
}

function renderGroup(host, section, group) {
  const details = el("details", { class: "stack", "data-stack": group.title + " " + group.id });
  if (group.kind === "traefik") details.open = true;
  const summary = el("summary");
  summary.append(el("strong", { text: group.title }));
  summary.append(el("span", { class: "muted", text: rollupText(group.rollup) }));
  details.append(summary);
  const body = el("div", { class: "body" });
  body.append(containerTable(group.containers || []));
  if (group.kind === "traefik") body.append(traefikActions(host, section));
  if (group.kind === "site") body.append(siteActions(host, section, group));
  details.append(body);
  return details;
}

function noteHostSample(host) {
  if (!host || !host.label) return;
  hostSnapshots[host.label] = host;
  const history = hostHistory[host.label] || { cpu: [], ram: [] };
  const cpu = host.rollup && typeof host.rollup.cpu_percent === "number" ? host.rollup.cpu_percent : null;
  const meta = host.meta || {};
  let ram = null;
  if (meta.mem_total) {
    ram = ((meta.mem_total - (meta.mem_available || 0)) / meta.mem_total) * 100;
  }
  const stamp = host.collected_at || 0;
  const last = history.cpu.length ? history.cpu[history.cpu.length - 1] : null;
  if (!last || last.t !== stamp) {
    history.cpu.push({ t: stamp, v: cpu });
    history.ram.push({ t: stamp, v: ram });
    history.cpu = history.cpu.slice(-24);
    history.ram = history.ram.slice(-24);
  }
  hostHistory[host.label] = history;
  paintOverviewCard(host.label);
}

function sparkline(series, tone) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 120 32");
  svg.setAttribute("class", "spark " + tone);
  svg.setAttribute("aria-hidden", "true");
  const values = series.map(function (point) { return point.v; }).filter(function (value) {
    return typeof value === "number";
  });
  if (!values.length) return svg;
  const peak = Math.max.apply(null, values.concat([1]));
  const floor = Math.min.apply(null, values.concat([0]));
  const span = peak - floor || 1;
  const width = 120;
  if (series.length === 1 && typeof series[0].v === "number") {
    const height = Math.max(((series[0].v - floor) / span) * 26, 1.5);
    const bar = document.createElementNS("http://www.w3.org/2000/svg", "rect");
    bar.setAttribute("x", "2");
    bar.setAttribute("width", "116");
    bar.setAttribute("y", (30 - height).toFixed(1));
    bar.setAttribute("height", height.toFixed(1));
    bar.setAttribute("rx", "2");
    bar.setAttribute("fill", "currentColor");
    bar.setAttribute("opacity", "0.35");
    svg.append(bar);
  }
  const coords = series.map(function (point, index) {
    const value = typeof point.v === "number" ? point.v : floor;
    const x = series.length === 1 ? width / 2 : (index * width) / (series.length - 1);
    const y = 30 - ((value - floor) / span) * 26;
    return x.toFixed(1) + "," + y.toFixed(1);
  });
  const line = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
  line.setAttribute("fill", "none");
  line.setAttribute("stroke", "currentColor");
  line.setAttribute("stroke-width", "1.6");
  line.setAttribute("points", coords.join(" "));
  svg.append(line);
  const end = coords[coords.length - 1].split(",");
  const dot = document.createElementNS("http://www.w3.org/2000/svg", "circle");
  dot.setAttribute("cx", end[0]);
  dot.setAttribute("cy", end[1]);
  dot.setAttribute("r", "2.4");
  dot.setAttribute("fill", "currentColor");
  svg.append(dot);
  return svg;
}

function overviewCard(summary) {
  hostSummaries[summary.label] = summary;
  const card = el("button", {
    type: "button",
    class: "overview-card",
    "data-overview-host": summary.label,
  });
  card.addEventListener("click", function () {
    const tab = document.getElementById("tab-" + summary.label);
    if (!tab) return;
    selectHostTab(tab);
    tab.focus();
  });
  paintOverviewCard(summary.label, card, summary);
  return card;
}

function paintOverviewCard(label, existing, summary) {
  const card = existing || Array.from(document.querySelectorAll("[data-overview-host]")).find(function (node) {
    return node.dataset.overviewHost === label;
  });
  if (!card) return;
  const host = hostSnapshots[label] || {};
  const info = summary || hostSummaries[label] || {};
  const meta = host.meta || {};
  const rollup = host.rollup || {};
  const history = hostHistory[label] || { cpu: [], ram: [] };
  const stacks = (host.groups || []).filter(function (group) { return group.kind === "site"; }).length;
  const reachable = host.error ? "Unreachable" : (host.collected_at ? "Reachable" : "Collecting");
  const status = [host.status || info.status || "", host.region || info.region || "", host.type || info.type || "", reachable].filter(Boolean).join(" · ");
  const cpuText = typeof rollup.cpu_percent === "number" ? rollup.cpu_percent.toFixed(1) + "%" : "—";
  let ramText = "—";
  if (meta.mem_total) {
    const used = meta.mem_total - (meta.mem_available || 0);
    ramText = Math.round((used / meta.mem_total) * 100) + "% · " + formatBytes(used) + " / " + formatBytes(meta.mem_total);
  }
  card.classList.toggle("bad", Boolean(host.error));
  card.replaceChildren();
  card.append(el("strong", { text: label }));
  card.append(el("span", { class: "muted", text: status }));
  if (host.error) card.append(el("span", { class: "error", text: host.error }));
  const stats = el("span", { class: "overview-stats" });
  if (host.collected_at) {
    stats.append(el("span", { text: (rollup.containers || 0) + " containers" }));
    stats.append(el("span", { text: stacks + " stacks" }));
    stats.append(el("span", { text: meta.sudo_nopasswd ? "sudo ready" : "sudo needs a password" }));
    const traefik = (host.groups || []).find(function (group) { return group.kind === "traefik"; });
    if (traefik) {
      stats.append(el("span", { text: (traefik.rollup && traefik.rollup.containers) ? "Traefik up" : "Traefik down" }));
    }
  } else if (!host.error) {
    stats.append(el("span", { text: "Collecting stats…" }));
  }
  card.append(stats);
  const cpuRow = el("span", { class: "spark-row" });
  cpuRow.append(el("span", { text: "CPU sum " + cpuText }));
  cpuRow.append(sparkline(history.cpu, "cpu"));
  const ramRow = el("span", { class: "spark-row" });
  ramRow.append(el("span", { text: "RAM " + ramText }));
  ramRow.append(sparkline(history.ram, "ram"));
  card.append(cpuRow);
  card.append(ramRow);
}

function renderHost(section, host) {
  const body = section.querySelector(".host-body");
  body.replaceChildren();
  if (host.error) body.append(el("p", { class: "error", text: host.error }));
  if (host.warnings) body.append(el("p", { class: "warn", text: host.warnings }));
  const meta = host.meta || {};
  const bits = [
    meta.hostname || "",
    meta.cpus ? meta.cpus + " CPUs" : "",
    meta.load ? "load " + meta.load.map(function (n) { return Number(n).toFixed(2); }).join(" ") : "",
    meta.mem_total ? "RAM free " + formatBytes(meta.mem_available) + " / " + formatBytes(meta.mem_total) : "",
    rollupText(host.rollup),
    host.collected_at ? formatWhen(host.collected_at) : "",
  ].filter(Boolean);
  body.append(el("p", { class: "muted", text: bits.join(" · ") }));
  const apt = actionButton("Upgrade packages", async function () {
    await guarded(host.label, section, {
      title: "Upgrade packages on " + host.label,
      paragraphs: [
        "Runs sudo apt update && sudo apt upgrade -y --show-upgraded.",
        "A noninteractive apt frontend is set so a config prompt cannot hang the job. Passwordless sudo is required.",
      ],
      command: "sudo apt update && sudo apt upgrade -y --show-upgraded",
      typed: host.label,
    }, "/api/hosts/" + encodeURIComponent(host.label) + "/apt-upgrade", { confirm: host.label }, "Apt " + host.label);
  }, !meta.sudo_nopasswd);
  body.append(el("div", { class: "actions" }, [apt]));
  (host.groups || []).forEach(function (group) {
    body.append(renderGroup(host, section, group));
  });
  noteHostSample(host);
  applyFilter();
}

function hostShell(summary) {
  const ips = splitIps(summary.ipv4);
  const section = el("section", { class: "host", "data-host": summary.label });
  const header = el("header");
  const titles = el("div");
  titles.append(el("h2", { text: summary.label }));
  const line = [
    summary.fqdn,
    summary.status,
    summary.region,
    summary.type,
    ips.public.length ? "public " + ips.public.join(", ") : "",
    ips.private.length ? "private " + ips.private.join(", ") : "",
  ].filter(Boolean).join(" · ");
  titles.append(el("p", { class: "muted", text: line }));
  header.append(titles);
  const refresh = el("button", { type: "button", class: "quiet", text: "Refresh host" });
  refresh.addEventListener("click", function () { loadHost(summary.label, section, true); });
  header.append(refresh);
  section.append(header);
  section.append(el("div", { class: "host-body" }, [el("p", { class: "muted", text: "Collecting container stats…" })]));
  return section;
}

async function loadHost(label, section, force) {
  const path = "/api/hosts/" + encodeURIComponent(label) + (force ? "?refresh=1" : "");
  try {
    const host = await api(path);
    renderHost(section, host);
  } catch (error) {
    const body = section.querySelector(".host-body");
    body.replaceChildren(el("p", { class: "error", text: error.message }));
    hostSnapshots[label] = { label: label, error: error.message };
    paintOverviewCard(label);
  }
}

async function loadHosts() {
  banner("");
  const data = await api("/api/hosts");
  if (data.error) banner(data.error);
  const root = document.getElementById("hosts");
  const hosts = data.hosts || [];
  const current = document.querySelector("[role='tab'][aria-selected='true']");
  const keep = current ? current.dataset.host : "";
  root.replaceChildren();
  if (!hosts.length) {
    root.append(el("p", { text: "No Linodes are tagged dockerized." }));
    return;
  }
  const labels = hosts.map(function (summary) { return summary.label; });
  let active = "overview";
  if (keep && (keep === "overview" || labels.indexOf(keep) !== -1)) active = keep;
  const tablist = el("div", {
    class: "host-tabs",
    role: "tablist",
    "aria-label": "Hosts",
    id: "host-tabs",
  });
  tablist.addEventListener("keydown", onHostTabKeydown);
  const panels = el("div", { class: "host-panels" });
  function addTab(id, labelText, panel) {
    const selected = id === active;
    const tab = el("button", {
      type: "button",
      class: "host-tab",
      role: "tab",
      id: "tab-" + id,
      "aria-controls": "panel-" + id,
      "aria-selected": selected ? "true" : "false",
      tabindex: selected ? "0" : "-1",
      "data-host": id,
      text: labelText,
    });
    tab.addEventListener("click", function () { selectHostTab(tab); });
    tablist.append(tab);
    panel.id = "panel-" + id;
    panel.setAttribute("role", "tabpanel");
    panel.setAttribute("aria-labelledby", "tab-" + id);
    panel.hidden = !selected;
    panels.append(panel);
  }
  const overview = el("section", { class: "overview", "data-host": "overview" });
  overview.append(el("h2", { text: "Overview" }));
  overview.append(el("p", { class: "muted", text: "Totals come from the latest collection. Each graph adds a sample about once a minute while this page is open." }));
  const grid = el("div", { class: "overview-grid", id: "overview-grid" });
  hosts.forEach(function (summary) { grid.append(overviewCard(summary)); });
  overview.append(grid);
  addTab("overview", "Overview", overview);
  const sections = {};
  hosts.forEach(function (summary) {
    const section = hostShell(summary);
    sections[summary.label] = section;
    addTab(summary.label, summary.label, section);
  });
  root.append(tablist);
  root.append(panels);
  hosts.forEach(function (summary) {
    loadHost(summary.label, sections[summary.label], false);
  });
  if (sampleTimer) clearInterval(sampleTimer);
  sampleTimer = setInterval(function () {
    const fleet = document.getElementById("fleet-view");
    if (!fleet || fleet.hidden) return;
    hosts.forEach(function (summary) {
      const section = document.getElementById("panel-" + summary.label);
      if (section) loadHost(summary.label, section, false);
    });
  }, 60000);
}

function selectHostTab(tab) {
  const list = tab.closest("[role='tablist']");
  if (!list) return;
  list.querySelectorAll("[role='tab']").forEach(function (item) {
    const selected = item === tab;
    item.setAttribute("aria-selected", selected ? "true" : "false");
    item.tabIndex = selected ? 0 : -1;
    const panel = document.getElementById(item.getAttribute("aria-controls"));
    if (panel) panel.hidden = !selected;
  });
}

function onHostTabKeydown(event) {
  const current = event.target.closest("[role='tab']");
  if (!current) return;
  const tabs = Array.from(current.closest("[role='tablist']").querySelectorAll("[role='tab']"));
  const index = tabs.indexOf(current);
  if (index < 0) return;
  let next = null;
  if (event.key === "ArrowRight") next = tabs[(index + 1) % tabs.length];
  else if (event.key === "ArrowLeft") next = tabs[(index - 1 + tabs.length) % tabs.length];
  else if (event.key === "Home") next = tabs[0];
  else if (event.key === "End") next = tabs[tabs.length - 1];
  if (!next) return;
  event.preventDefault();
  selectHostTab(next);
  next.focus();
}

function applyFilter() {
  const query = document.getElementById("filter").value.trim().toLowerCase();
  document.querySelectorAll("[data-stack]").forEach(function (node) {
    const host = node.closest("[data-host]");
    const hostName = host ? host.dataset.host.toLowerCase() : "";
    const name = (node.dataset.stack || "").toLowerCase();
    node.hidden = Boolean(query) && name.indexOf(query) === -1 && hostName.indexOf(query) === -1;
  });
  document.querySelectorAll("[data-overview-host]").forEach(function (card) {
    const name = (card.dataset.overviewHost || "").toLowerCase();
    card.hidden = Boolean(query) && name.indexOf(query) === -1;
  });
  document.querySelectorAll("[role='tab']").forEach(function (tab) {
    if (!query) {
      tab.classList.remove("tab-match");
      return;
    }
    const hostName = (tab.dataset.host || "").toLowerCase();
    if (hostName === "overview") {
      let match = "overview".indexOf(query) !== -1;
      document.querySelectorAll("[data-overview-host]").forEach(function (card) {
        if ((card.dataset.overviewHost || "").toLowerCase().indexOf(query) !== -1) match = true;
      });
      tab.classList.toggle("tab-match", match);
      return;
    }
    const panel = document.getElementById(tab.getAttribute("aria-controls"));
    let match = hostName.indexOf(query) !== -1;
    if (panel) {
      panel.querySelectorAll("[data-stack]").forEach(function (node) {
        if ((node.dataset.stack || "").toLowerCase().indexOf(query) !== -1) match = true;
      });
    }
    tab.classList.toggle("tab-match", match);
  });
}

async function boot() {
  try {
    const me = await api("/api/me");
    csrf = me.csrf;
    showFleet();
    await loadHosts();
  } catch (error) {
    showLogin();
  }
}

document.getElementById("login-form").addEventListener("submit", async function (event) {
  event.preventDefault();
  const form = event.currentTarget;
  const error = document.getElementById("login-error");
  error.textContent = "";
  try {
    const result = await api("/api/login", {
      method: "POST",
      body: JSON.stringify({
        username: form.username.value,
        password: form.password.value,
      }),
    });
    csrf = result.csrf;
    form.password.value = "";
    showFleet();
    await loadHosts();
  } catch (err) {
    error.textContent = err.message;
  }
});

document.getElementById("logout").addEventListener("click", async function () {
  try { await api("/api/logout", { method: "POST", body: "{}" }); } catch (error) { /* signed out locally */ }
  showLogin();
});

document.getElementById("refresh").addEventListener("click", function () {
  loadHosts().catch(function (error) { banner(error.message); });
});

document.getElementById("filter").addEventListener("input", applyFilter);

boot();

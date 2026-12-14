const API_BASE = "http://127.0.0.1:8000";
const DASHBOARD_BASE = "http://127.0.0.1:3000";
const API_TOKEN = "change-me-locally";

const tabsListEl = document.getElementById("tabs-list");
const filterInput = document.getElementById("tab-filter");
const apiStatusEl = document.getElementById("api-status");
const bannerEl = document.getElementById("banner");
const statsEl = document.getElementById("tab-stats");

let openTabs = [];
let registeredTargets = [];
let latchedByTab = {};

function showBanner(kind, text) {
  bannerEl.className = `banner ${kind}`;
  bannerEl.textContent = text;
}

function setApiStatus(ok, label) {
  apiStatusEl.innerHTML = `<span class="dot ${ok ? "ok" : "err"}"></span>${label}`;
}

function attachSreMonitorInPage(ingestUrl) {
  if (window.__AUTONOMOUS_SRE_INSTALLED__) {
    try {
      var again = document.createElement("div");
      again.textContent = "Autonomous SRE Active";
      again.style.cssText =
        "position:fixed;bottom:16px;right:16px;z-index:2147483647;" +
        "background:#0b0e14;color:#5ce17e;border:1px solid rgba(48,209,88,0.45);" +
        "padding:8px 14px;border-radius:999px;font:600 12px/1.2 -apple-system,sans-serif;";
      (document.body || document.documentElement).appendChild(again);
      setTimeout(function () {
        again.remove();
      }, 2200);
    } catch (_) {}
    return "already_installed";
  }
  window.__AUTONOMOUS_SRE_INSTALLED__ = true;

  function parseTarget(rawUrl) {
    try {
      var u = new URL(rawUrl, location.href);
      return { host: u.host || location.host, path: (u.pathname || "/") + (u.search || "") };
    } catch (_) {
      return { host: location.host || "unknown", path: String(rawUrl || "/") };
    }
  }

  function send(payload) {
    try {
      var body = JSON.stringify(payload);
      if (navigator.sendBeacon) {
        navigator.sendBeacon(ENDPOINT_URL, new Blob([body], { type: "application/json" }));
      } else {
        fetch(ENDPOINT_URL, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: body,
          keepalive: true,
          mode: "cors",
        }).catch(function () {});
      }
    } catch (_) {}
  }

  var ENDPOINT_URL = ingestUrl;

  send({
    source: "browser_sdk",
    level: "info",
    event_type: "page_attached",
    message: "Attached Autonomous SRE to " + (document.title || location.host) + " (" + location.pathname + ")",
    url: location.href,
    meta: {
      title: document.title || location.host,
      target_host: location.host,
      path: location.pathname,
    },
  });

  window.addEventListener("error", function (e) {
    send({
      source: "browser_sdk",
      level: "error",
      event_type: "js_error",
      message: (e && e.message) || "Uncaught JS error",
      url: location.href,
      stack: e && e.error && e.error.stack ? String(e.error.stack).slice(0, 800) : "",
      meta: { target_host: location.host, path: location.pathname },
    });
  });

  window.addEventListener("unhandledrejection", function (e) {
    var r = e && e.reason;
    send({
      source: "browser_sdk",
      level: "error",
      event_type: "unhandled_rejection",
      message: r && r.message ? r.message : String(r || "Unhandled promise rejection"),
      url: location.href,
      stack: r && r.stack ? String(r.stack).slice(0, 800) : "",
      meta: { target_host: location.host, path: location.pathname },
    });
  });

  var origFetch = window.fetch;
  if (typeof origFetch === "function") {
    window.fetch = function (input, init) {
      var reqUrl = typeof input === "string" ? input : (input && input.url) || "";
      if (reqUrl.indexOf("/connect/ingest/") !== -1) {
        return origFetch.apply(this, arguments);
      }
      var method = ((init && init.method) || (input && input.method) || "GET").toUpperCase();
      var parsed = parseTarget(reqUrl);
      var t0 = performance.now();
      return origFetch
        .apply(this, arguments)
        .then(function (res) {
          var ms = Math.round(performance.now() - t0);
          var lvl = !res.ok ? "error" : ms > 2000 ? "warning" : "info";
          var etype = !res.ok ? "fetch_error" : "net_call";
          send({
            source: "browser_sdk",
            level: lvl,
            event_type: etype,
            message: method + " " + parsed.host + parsed.path + " -> " + res.status + " (" + ms + "ms)",
            url: reqUrl,
            meta: {
              method: method,
              status: res.status,
              duration_ms: ms,
              target_host: parsed.host,
              path: parsed.path,
            },
          });
          return res;
        })
        .catch(function (err) {
          var ms = Math.round(performance.now() - t0);
          send({
            source: "browser_sdk",
            level: "error",
            event_type: "fetch_error",
            message:
              method +
              " " +
              parsed.host +
              parsed.path +
              " failed: " +
              (err && err.message ? err.message : err),
            url: reqUrl,
            meta: {
              method: method,
              status: 0,
              duration_ms: ms,
              target_host: parsed.host,
              path: parsed.path,
            },
          });
          throw err;
        });
    };
  }

  var origOpen = XMLHttpRequest && XMLHttpRequest.prototype && XMLHttpRequest.prototype.open;
  var origSend = XMLHttpRequest && XMLHttpRequest.prototype && XMLHttpRequest.prototype.send;
  if (origOpen && origSend) {
    XMLHttpRequest.prototype.open = function (method, url) {
      this.__sreMethod = String(method || "GET").toUpperCase();
      this.__sreUrl = String(url || "");
      return origOpen.apply(this, arguments);
    };
    XMLHttpRequest.prototype.send = function () {
      var xhr = this;
      var rawUrl = xhr.__sreUrl || "";
      if (rawUrl.indexOf("/connect/ingest/") === -1) {
        var t0 = performance.now();
        var method = xhr.__sreMethod || "GET";
        var parsed = parseTarget(rawUrl);
        xhr.addEventListener("loadend", function () {
          var ms = Math.round(performance.now() - t0);
          var st = Number(xhr.status || 0);
          var ok = st >= 200 && st < 400;
          send({
            source: "browser_sdk",
            level: !ok ? "error" : ms > 2000 ? "warning" : "info",
            event_type: ok ? "net_call" : "xhr_error",
            message: method + " " + parsed.host + parsed.path + " -> " + (st || "ERR") + " (" + ms + "ms)",
            url: rawUrl,
            meta: {
              method: method,
              status: st,
              duration_ms: ms,
              target_host: parsed.host,
              path: parsed.path,
            },
          });
        });
      }
      return origSend.apply(this, arguments);
    };
  }

  try {
    var badge = document.createElement("div");
    badge.textContent = "Autonomous SRE Connected";
    badge.style.cssText =
      "position:fixed;bottom:16px;right:16px;z-index:2147483647;" +
      "background:#0b0e14;color:#5ce17e;border:1px solid rgba(48,209,88,0.45);" +
      "padding:8px 14px;border-radius:999px;font:600 12px/1.2 -apple-system,sans-serif;" +
      "box-shadow:0 8px 24px rgba(0,0,0,0.45);transition:opacity 0.4s;";
    (document.body || document.documentElement).appendChild(badge);
    setTimeout(function () {
      badge.style.opacity = "0";
      setTimeout(function () {
        badge.remove();
      }, 450);
    }, 2800);
  } catch (_) {}

  return "installed";
}

async function apiFetch(path, options = {}) {
  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      "X-API-Token": API_TOKEN,
      ...(options.headers || {}),
    },
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data?.error?.message || `HTTP ${res.status}`);
  }
  return data;
}

function getHostname(url) {
  try {
    return new URL(url).hostname;
  } catch {
    return url;
  }
}

function findMatchingTarget(tab) {
  const mapped = latchedByTab[String(tab.id)];
  if (mapped) {
    const stillExists = registeredTargets.find((t) => t.id === mapped.targetId);
    if (stillExists) return stillExists;
  }
  const host = getHostname(tab.url);
  return registeredTargets.find((t) => {
    if (t.url === tab.url) return true;
    return getHostname(t.url) === host;
  });
}

async function latchTab(tab, btn) {
  btn.disabled = true;
  btn.textContent = "Latching…";
  try {
    let target = findMatchingTarget(tab);
    if (!target) {
      const host = getHostname(tab.url);
      const created = await apiFetch("/connect/targets", {
        method: "POST",
        body: JSON.stringify({
          name: host,
          url: tab.url,
          kind: "webapp",
        }),
      });
      target = created.target;
      registeredTargets.unshift(target);
    }

    await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      world: "MAIN",
      func: attachSreMonitorInPage,
      args: [target.ingest_url],
    });

    latchedByTab[String(tab.id)] = {
      targetId: target.id,
      ingestUrl: target.ingest_url,
    };
    await chrome.storage.local.set({ latchedByTab });
    showBanner("ok", `Latched onto ${getHostname(tab.url)}! Errors & failed fetches now stream live.`);
    renderTabs();
  } catch (err) {
    showBanner("err", `Could not latch tab: ${err.message}`);
    btn.disabled = false;
    btn.textContent = "Latch & Monitor";
  }
}

async function diagnoseTab(targetId, btn) {
  btn.disabled = true;
  btn.textContent = "Analyzing…";
  try {
    const res = await apiFetch(`/connect/targets/${targetId}/diagnose`, {
      method: "POST",
    });
    chrome.tabs.create({ url: `${DASHBOARD_BASE}/incidents/${res.incident_id}` });
  } catch (err) {
    showBanner("err", `AI diagnosis failed: ${err.message}`);
    btn.disabled = false;
    btn.textContent = "AI Diagnose";
  }
}

function renderTabs() {
  const q = (filterInput.value || "").trim().toLowerCase();
  const visible = openTabs.filter((t) => {
    if (!q) return true;
    return (
      (t.title || "").toLowerCase().includes(q) ||
      (t.url || "").toLowerCase().includes(q)
    );
  });

  const latchedCount = openTabs.filter((t) => Boolean(latchedByTab[String(t.id)])).length;
  statsEl.textContent = `${openTabs.length} live tab${openTabs.length === 1 ? "" : "s"} · ${latchedCount} latched`;

  if (visible.length === 0) {
    tabsListEl.innerHTML = `<div class="empty">No matching live website tabs found.</div>`;
    return;
  }

  tabsListEl.innerHTML = "";
  for (const tab of visible) {
    const matched = findMatchingTarget(tab);
    const isLatched = Boolean(latchedByTab[String(tab.id)] && matched);

    const card = document.createElement("div");
    card.className = `tab-card ${isLatched ? "latched" : ""}`;

    const meta = document.createElement("div");
    meta.className = "tab-meta";

    const img = document.createElement("img");
    img.className = "favicon";
    img.src =
      tab.favIconUrl ||
      "data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'><circle cx='8' cy='8' r='6' fill='%230a84ff'/></svg>";
    img.alt = "";

    const text = document.createElement("div");
    text.className = "tab-text";
    const titleDiv = document.createElement("div");
    titleDiv.className = "tab-title";
    titleDiv.textContent = tab.title || getHostname(tab.url);

    const hostDiv = document.createElement("div");
    hostDiv.className = "tab-host";
    hostDiv.textContent = `${getHostname(tab.url)}${matched && matched.last_http_status ? ` · HTTP ${matched.last_http_status}` : ""}`;

    text.appendChild(titleDiv);
    text.appendChild(hostDiv);
    meta.appendChild(img);
    meta.appendChild(text);

    const actions = document.createElement("div");
    actions.className = "actions";

    if (isLatched && matched) {
      const badge = document.createElement("span");
      badge.className = "pill-latched";
      badge.textContent = "Latched";
      actions.appendChild(badge);

      const diagBtn = document.createElement("button");
      diagBtn.className = "btn btn-diag";
      diagBtn.textContent = "AI Diagnose";
      diagBtn.addEventListener("click", () => diagnoseTab(matched.id, diagBtn));
      actions.appendChild(diagBtn);
    } else {
      const latchBtn = document.createElement("button");
      latchBtn.className = "btn btn-primary";
      latchBtn.textContent = "Latch & Monitor";
      latchBtn.addEventListener("click", () => latchTab(tab, latchBtn));
      actions.appendChild(latchBtn);
    }

    card.appendChild(meta);
    card.appendChild(actions);
    tabsListEl.appendChild(card);
  }
}

async function init() {
  const stored = await chrome.storage.local.get(["latchedByTab"]);
  latchedByTab = stored.latchedByTab || {};

  const allTabs = await chrome.tabs.query({});
  openTabs = allTabs.filter((t) => {
    if (!t.url || !t.id) return false;
    if (!/^https?:\/\//i.test(t.url)) return false;
    if (t.url.startsWith("http://127.0.0.1:3000") || t.url.startsWith("http://localhost:3000")) {
      return false;
    }
    return true;
  });

  try {
    const res = await apiFetch("/connect/targets");
    registeredTargets = res.targets || [];
    setApiStatus(true, "Connected to 127.0.0.1:8000");
  } catch (err) {
    setApiStatus(false, "API offline (start local stack)");
    showBanner("err", `Cannot reach Autonomous SRE API on 127.0.0.1:8000 (${err.message}).`);
  }

  renderTabs();
}

filterInput.addEventListener("input", renderTabs);
init();

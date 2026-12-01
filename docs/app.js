/* EU Tech & AI Jobs — zero-dependency dashboard.
 *
 * Security: every string from third-party ATS payloads is rendered through DOM APIs
 * (textContent / Text nodes). Markup is never built from data. Apply links are only
 * used when they parse as http(s) URLs.
 */
"use strict";

(function () {
  const PAGE_SIZE = 100;
  const STORE = { saved: "eutj-saved", applied: "eutj-applied", theme: "eutj-theme" };
  const FRESH_HOURS = { "24h": 24, "3d": 72, "7d": 168, "14d": 336 };
  const VISA_POSITIVE = new Set(["likely", "confirmed"]);
  const SENIORITY_ORDER = [
    "Intern / Working Student",
    "Junior / New Grad",
    "Mid-Level",
    "Senior",
    "Staff / Principal / Lead",
    "Manager / Director",
    "Unspecified",
  ];
  const WORKPLACE_ORDER = ["Remote", "Hybrid", "On-site", "Unknown"];
  const ATS_LABELS = {
    greenhouse: "Greenhouse",
    lever: "Lever",
    ashby: "Ashby",
    smartrecruiters: "SmartRecruiters",
    personio: "Personio",
  };
  const FLAGS = {
    Germany: "🇩🇪", Netherlands: "🇳🇱", "United Kingdom": "🇬🇧", Switzerland: "🇨🇭", Austria: "🇦🇹",
    France: "🇫🇷", Ireland: "🇮🇪", Sweden: "🇸🇪", Denmark: "🇩🇰", Norway: "🇳🇴", Finland: "🇫🇮",
    Iceland: "🇮🇸", Spain: "🇪🇸", Portugal: "🇵🇹", Italy: "🇮🇹", Belgium: "🇧🇪", Luxembourg: "🇱🇺",
    Poland: "🇵🇱", Czechia: "🇨🇿", Estonia: "🇪🇪", Lithuania: "🇱🇹", Latvia: "🇱🇻", Hungary: "🇭🇺",
    Romania: "🇷🇴", Croatia: "🇭🇷", Slovakia: "🇸🇰", Slovenia: "🇸🇮", Greece: "🇬🇷", Bulgaria: "🇧🇬",
    "Remote (Europe)": "🇪🇺", "Remote (Global)": "🌍",
  };
  // Preset chips map onto ordinary filters, so they deep-link and combine naturally.
  const PRESETS = {
    new24: ["fresh", "24h"],
    visa: ["visa", true],
    intern: ["seniority", "Intern / Working Student"],
    ai: ["role", "AI / ML"],
    remote: ["remote", true],
    salary: ["salary", true],
  };
  const TEXT_KEYS = ["q", "country", "role", "seniority", "workplace", "fresh", "sort"];
  const BOOL_KEYS = ["visa", "remote", "salary", "saved", "hideApplied"];

  let jobs = [];
  let stats = null;
  let syncTime = null;
  let state = defaultState();
  let limit = PAGE_SIZE;
  const saved = loadSet(STORE.saved);
  const applied = loadSet(STORE.applied);

  // --- helpers ---------------------------------------------------------------------------

  function $(id) {
    return document.getElementById(id);
  }

  /** Create an element. Children (strings or nodes) are appended as text/DOM nodes only. */
  function el(tag, props, children) {
    const node = document.createElement(tag);
    if (props) {
      for (const [key, value] of Object.entries(props)) {
        if (value === null || value === undefined || value === false) continue;
        if (key === "class") node.className = value;
        else if (key === "text") node.textContent = value;
        else if (key.startsWith("on") && typeof value === "function") {
          node.addEventListener(key.slice(2), value);
        } else node.setAttribute(key, value === true ? "" : String(value));
      }
    }
    for (const child of [].concat(children === undefined ? [] : children)) {
      if (child === null || child === undefined || child === false) continue;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return node;
  }

  function safeUrl(value) {
    try {
      const url = new URL(String(value), window.location.href);
      return url.protocol === "https:" || url.protocol === "http:" ? url.href : null;
    } catch (err) {
      return null;
    }
  }

  function loadSet(key) {
    try {
      const parsed = JSON.parse(localStorage.getItem(key) || "[]");
      return new Set(Array.isArray(parsed) ? parsed.map(String) : []);
    } catch (err) {
      return new Set();
    }
  }

  function storeSet(key, set) {
    try {
      localStorage.setItem(key, JSON.stringify(Array.from(set)));
    } catch (err) {
      /* storage may be unavailable (private mode) — tracking just won't persist */
    }
  }

  function defaultState() {
    return {
      q: "", country: "", role: "", seniority: "", workplace: "", fresh: "", sort: "newest",
      visa: false, remote: false, salary: false, saved: false, hideApplied: false,
    };
  }

  function ts(value) {
    const t = Date.parse(value);
    return Number.isNaN(t) ? 0 : t;
  }

  function relative(fromMs, toMs) {
    const minutes = Math.max(0, Math.round((toMs - fromMs) / 60000));
    if (minutes < 60) return minutes <= 1 ? "just now" : minutes + "m ago";
    const hours = Math.round(minutes / 60);
    if (hours < 48) return hours + "h ago";
    return Math.round(hours / 24) + "d ago";
  }

  function utcLabel(value) {
    const d = new Date(ts(value));
    return d.toISOString().replace("T", " ").slice(0, 16) + " UTC";
  }

  // Employer-level, unverified indicator; never shown on intern / working-student roles.
  function isVisa(job) {
    return VISA_POSITIVE.has(job.visa_sponsorship) && job.seniority !== "Intern / Working Student";
  }

  function isRemote(job) {
    return job.workplace_type === "Remote" || String(job.country).startsWith("Remote");
  }

  function isNew24(job) {
    return syncTime - ts(job.published_at) <= 24 * 3600 * 1000;
  }

  function countriesOf(job) {
    return [job.country].concat(job.additional_countries || []);
  }

  let toastTimer = null;
  function toast(message) {
    const box = $("toast");
    box.textContent = message;
    box.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () {
      box.hidden = true;
    }, 1800);
  }

  // --- URL state ---------------------------------------------------------------------------

  function readUrl() {
    const params = new URLSearchParams(window.location.search);
    const next = defaultState();
    for (const key of TEXT_KEYS) if (params.has(key)) next[key] = params.get(key) || "";
    for (const key of BOOL_KEYS) next[key] = params.get(key) === "1";
    if (!["newest", "company", "salary"].includes(next.sort)) next.sort = "newest";
    if (next.fresh && !FRESH_HOURS[next.fresh]) next.fresh = "";
    return next;
  }

  function writeUrl() {
    const params = new URLSearchParams();
    const defaults = defaultState();
    for (const key of TEXT_KEYS) if (state[key] && state[key] !== defaults[key]) params.set(key, state[key]);
    for (const key of BOOL_KEYS) if (state[key]) params.set(key, "1");
    const qs = params.toString();
    history.replaceState(null, "", qs ? "?" + qs : window.location.pathname);
  }

  // --- filtering ---------------------------------------------------------------------------

  function matches(job) {
    if (state.country && !countriesOf(job).includes(state.country)) return false;
    if (state.role && job.role_category !== state.role) return false;
    if (state.seniority && job.seniority !== state.seniority) return false;
    if (state.workplace && job.workplace_type !== state.workplace) return false;
    if (state.fresh && syncTime - ts(job.published_at) > FRESH_HOURS[state.fresh] * 3600 * 1000) {
      return false;
    }
    if (state.visa && !isVisa(job)) return false;
    if (state.remote && !isRemote(job)) return false;
    if (state.salary && !job.salary_range) return false;
    if (state.saved && !saved.has(job.uid)) return false;
    if (state.hideApplied && applied.has(job.uid)) return false;
    if (state.q) {
      const terms = state.q.toLowerCase().split(/\s+/).filter(Boolean);
      if (!terms.every(function (t) { return job._haystack.includes(t); })) return false;
    }
    return true;
  }

  function sortJobs(list) {
    const byNewest = function (a, b) {
      return ts(b.published_at) - ts(a.published_at) || a.uid.localeCompare(b.uid);
    };
    if (state.sort === "company") {
      return list.sort(function (a, b) {
        return a.company_name.localeCompare(b.company_name) || byNewest(a, b);
      });
    }
    if (state.sort === "salary") {
      return list.sort(function (a, b) {
        return (b.salary_range ? 1 : 0) - (a.salary_range ? 1 : 0) || byNewest(a, b);
      });
    }
    return list.sort(byNewest);
  }

  function filtered() {
    return sortJobs(jobs.filter(matches));
  }

  // --- rendering -----------------------------------------------------------------------------

  function renderJob(job, now) {
    const isSaved = saved.has(job.uid);
    const isApplied = applied.has(job.uid);
    const extra = job.additional_countries || [];

    const meta = el("div", { class: "job-meta" }, [
      el("span", { class: "pill", text: job.role_category }),
      job.seniority !== "Unspecified" ? el("span", { class: "pill", text: job.seniority }) : null,
    ]);
    const main = el("div", null, [
      el("p", { class: "job-title", text: job.title }),
      el("div", { class: "job-company", text: job.company_name }),
      meta,
    ]);

    const where = el("div", { class: "job-loc" }, [
      (FLAGS[job.country] || "🏳️") + " " + job.country + " ",
      extra.length
        ? el("span", { class: "pill", title: "Also: " + extra.join(", "), text: "+" + extra.length })
        : null,
      el("small", {
        text: job.location_raw + (job.workplace_type !== "Unknown" ? " · " + job.workplace_type : ""),
      }),
    ]);

    const signals = el("div", { class: "signals" }, [
      isNew24(job) ? el("span", { class: "pill pill-new", text: "NEW 24h" }) : null,
      isVisa(job)
        ? el("span", {
            class: "pill pill-visa",
            title: "Employer-level indicator (unverified) — relocation/visa support varies by role; confirm on the official posting",
            text: "🛂 Visa Likely",
          })
        : null,
      job.salary_range ? el("span", { class: "pill pill-salary", text: "💰 " + job.salary_range }) : null,
      el("span", {
        class: "pill pill-ats",
        title: "Fetched directly from the employer's " + (ATS_LABELS[job.ats_provider] || job.ats_provider) + " board",
        text: "Direct via " + (ATS_LABELS[job.ats_provider] || job.ats_provider),
      }),
    ]);

    const age = el("span", {
      class: "age",
      title: "Published " + utcLabel(job.published_at) + " (date precision: " + job.date_precision + ")",
      text: relative(ts(job.published_at), now),
    });

    const href = safeUrl(job.url);
    const actions = el("div", { class: "actions" }, [
      el("button", {
        type: "button",
        class: "icon-btn",
        "aria-pressed": String(isSaved),
        title: isSaved ? "Remove from saved" : "Save this job",
        "data-action": "save",
        "data-uid": job.uid,
        text: "🔖",
      }),
      el("button", {
        type: "button",
        class: "icon-btn",
        "aria-pressed": String(isApplied),
        title: isApplied ? "Mark as not applied" : "Mark as applied",
        "data-action": "applied",
        "data-uid": job.uid,
        text: "✅",
      }),
      href
        ? el("a", {
            class: "btn btn-primary",
            href: href,
            target: "_blank",
            rel: "noopener noreferrer",
            text: "Apply Direct ↗",
          })
        : null,
    ]);

    return el("article", { class: "job" + (isApplied ? " applied" : "") }, [main, where, signals, age, actions]);
  }

  function showState(title, detail, withClear) {
    const box = $("state");
    box.replaceChildren(
      el("strong", { text: title }),
      el("span", { text: detail }),
      withClear ? el("div", null, [el("br"), el("button", { type: "button", class: "btn", onclick: clearFilters, text: "Clear filters" })]) : null
    );
    box.hidden = false;
  }

  function render() {
    const list = filtered();
    const now = Date.now();
    const fragment = document.createDocumentFragment();
    for (const job of list.slice(0, limit)) fragment.append(renderJob(job, now));
    $("job-list").replaceChildren(fragment);

    const stateBox = $("state");
    if (!list.length) showState("No jobs match these filters", "Try removing a filter or two.", true);
    else stateBox.hidden = true;

    const more = $("btn-more");
    more.hidden = list.length <= limit;
    more.textContent = "Show more (" + (list.length - Math.min(limit, list.length)) + " left)";

    $("kpi-matching").textContent = list.length.toLocaleString("en");
    $("kpi-new").textContent = list.filter(isNew24).length.toLocaleString("en");
    $("kpi-companies").textContent = new Set(list.map(function (j) { return j.company_slug; })).size.toLocaleString("en");

    syncControls();
    writeUrl();
  }

  function syncControls() {
    $("q").value = state.q;
    for (const key of ["country", "role", "seniority", "workplace", "fresh", "sort"]) {
      const select = $("f-" + key);
      if (state[key] && !Array.from(select.options).some(function (o) { return o.value === state[key]; })) {
        select.append(el("option", { value: state[key], text: state[key] + " (0)" }));
      }
      select.value = state[key] || (key === "sort" ? "newest" : "");
    }
    $("f-saved").checked = state.saved;
    $("f-hide-applied").checked = state.hideApplied;
    for (const chip of document.querySelectorAll(".chip[data-preset]")) {
      const [key, value] = PRESETS[chip.dataset.preset];
      const on = state[key] === value;
      chip.classList.toggle("active", on);
      chip.setAttribute("aria-pressed", String(on));
    }
  }

  function fillSelect(id, values, counts) {
    const select = $(id);
    for (const value of values) {
      select.append(el("option", { value: value, text: value + " (" + (counts.get(value) || 0) + ")" }));
    }
  }

  function countBy(fn) {
    const counts = new Map();
    for (const job of jobs) {
      for (const key of [].concat(fn(job))) counts.set(key, (counts.get(key) || 0) + 1);
    }
    return counts;
  }

  function populateFilters() {
    const countries = countBy(countriesOf);
    fillSelect("f-country", Array.from(countries.keys()).sort(function (a, b) {
      return countries.get(b) - countries.get(a) || a.localeCompare(b);
    }), countries);
    const roles = countBy(function (j) { return j.role_category; });
    fillSelect("f-role", Array.from(roles.keys()).sort(), roles);
    const levels = countBy(function (j) { return j.seniority; });
    fillSelect("f-seniority", SENIORITY_ORDER.filter(function (s) { return levels.has(s); }), levels);
    const places = countBy(function (j) { return j.workplace_type; });
    fillSelect("f-workplace", WORKPLACE_ORDER.filter(function (w) { return places.has(w); }), places);
  }

  function renderHeader() {
    const status = $("sync-status");
    status.textContent = "Live • Synced " + relative(syncTime, Date.now());
    status.title = "Last sync " + utcLabel(new Date(syncTime).toISOString());
    const links = (stats && stats.links) || {};
    const ctas = { "cta-star": links.repo_url, "cta-add": links.add_company_url, "cta-referral": links.referral_url };
    for (const [id, url] of Object.entries(ctas)) {
      const href = url ? safeUrl(url) : null;
      if (href) $(id).href = href;
      else $(id).hidden = true;
    }
    if (stats && stats.headline) {
      const filteredOut = Number(stats.headline.ghost_and_noise_filtered) || 0;
      const compact = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });
      $("kpi-filtered").textContent = compact.format(filteredOut);
      $("kpi-filtered-box").title =
        filteredOut.toLocaleString("en") + " of " +
        (Number(stats.headline.raw_jobs_scanned) || 0).toLocaleString("en") +
        " scanned postings filtered out: older (>14d), non-European, non-English, or off-target";
    }
  }

  // --- actions -------------------------------------------------------------------------------

  function update(patch) {
    Object.assign(state, patch);
    limit = PAGE_SIZE;
    render();
  }

  function clearFilters() {
    state = defaultState();
    limit = PAGE_SIZE;
    render();
  }

  function csvField(value) {
    let text = value === null || value === undefined ? "" : String(value);
    if (/^[=+\-@\t\r]/.test(text)) text = "'" + text; // spreadsheet formula-injection guard
    return '"' + text.replace(/"/g, '""') + '"';
  }

  function exportCsv() {
    const header = [
      "title", "company", "country", "additional_countries", "location", "role_category", "seniority",
      "workplace_type", "salary_range", "visa_sponsorship", "published_at", "ats_provider", "url",
    ];
    const rows = filtered().map(function (j) {
      return [
        j.title, j.company_name, j.country, (j.additional_countries || []).join("; "), j.location_raw,
        j.role_category, j.seniority, j.workplace_type, j.salary_range || "", j.visa_sponsorship,
        j.published_at, j.ats_provider, j.url,
      ];
    });
    const csv = [header].concat(rows).map(function (r) { return r.map(csvField).join(","); }).join("\r\n") + "\r\n";
    const blob = new Blob(["﻿" + csv], { type: "text/csv;charset=utf-8" });
    const link = el("a", {
      href: URL.createObjectURL(blob),
      download: "eu-tech-jobs-" + new Date().toISOString().slice(0, 10) + ".csv",
    });
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(function () { URL.revokeObjectURL(link.href); }, 1000);
    toast("Exported " + rows.length + " jobs to CSV");
  }

  function copyLink() {
    const url = window.location.href;
    const done = function () { toast("Filtered link copied"); };
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(url).then(done, function () { fallbackCopy(url, done); });
    } else {
      fallbackCopy(url, done);
    }
  }

  function fallbackCopy(text, done) {
    const area = el("textarea", { readonly: true, style: "position:fixed;left:-9999px" });
    area.value = text;
    document.body.append(area);
    area.select();
    try {
      document.execCommand("copy");
      done();
    } catch (err) {
      toast("Copy failed — select the address bar instead");
    }
    area.remove();
  }

  function toggleTracking(kind, uid) {
    const set = kind === "save" ? saved : applied;
    if (set.has(uid)) set.delete(uid);
    else set.add(uid);
    storeSet(kind === "save" ? STORE.saved : STORE.applied, set);
    render();
  }

  function toggleTheme() {
    const root = document.documentElement;
    const next = root.getAttribute("data-theme") === "light" ? "dark" : "light";
    root.setAttribute("data-theme", next);
    try {
      localStorage.setItem(STORE.theme, next);
    } catch (err) {
      /* ignore */
    }
  }

  function bindEvents() {
    let searchTimer = null;
    $("q").addEventListener("input", function (event) {
      clearTimeout(searchTimer);
      const value = event.target.value;
      searchTimer = setTimeout(function () { update({ q: value.trim() }); }, 120);
    });
    for (const key of ["country", "role", "seniority", "workplace", "fresh", "sort"]) {
      $("f-" + key).addEventListener("change", function (event) {
        const patch = {};
        patch[key] = event.target.value;
        update(patch);
      });
    }
    $("f-saved").addEventListener("change", function (e) { update({ saved: e.target.checked }); });
    $("f-hide-applied").addEventListener("change", function (e) { update({ hideApplied: e.target.checked }); });
    for (const chip of document.querySelectorAll(".chip[data-preset]")) {
      chip.addEventListener("click", function () {
        const [key, value] = PRESETS[chip.dataset.preset];
        const patch = {};
        patch[key] = state[key] === value ? defaultState()[key] : value;
        update(patch);
      });
    }
    $("job-list").addEventListener("click", function (event) {
      const button = event.target.closest("button[data-action]");
      if (button) toggleTracking(button.dataset.action, button.dataset.uid);
    });
    $("btn-clear").addEventListener("click", clearFilters);
    $("btn-csv").addEventListener("click", exportCsv);
    $("btn-copy").addEventListener("click", copyLink);
    $("btn-more").addEventListener("click", function () {
      limit += PAGE_SIZE;
      render();
    });
    $("theme-toggle").addEventListener("click", toggleTheme);
    document.addEventListener("keydown", function (event) {
      const tag = (document.activeElement && document.activeElement.tagName) || "";
      if (event.key === "/" && !["INPUT", "SELECT", "TEXTAREA"].includes(tag)) {
        event.preventDefault();
        $("q").focus();
      } else if (event.key === "Escape" && document.activeElement === $("q")) {
        $("q").blur();
        update({ q: "" });
      }
    });
    window.addEventListener("popstate", function () {
      state = readUrl();
      render();
    });
  }

  // --- boot ----------------------------------------------------------------------------------

  async function fetchJson(path) {
    const response = await fetch(path, { cache: "no-cache" });
    if (!response.ok) throw new Error(path + " → HTTP " + response.status);
    return response.json();
  }

  async function init() {
    bindEvents();
    try {
      const [jobsPayload, statsPayload] = await Promise.all([
        fetchJson("./data/jobs.json"),
        fetchJson("./data/weekly_stats.json").catch(function () { return null; }),
      ]);
      stats = statsPayload;
      syncTime = ts(jobsPayload.generated_at) || Date.now();
      jobs = (jobsPayload.jobs || []).filter(function (j) { return j && j.uid && j.title; });
      for (const job of jobs) {
        job._haystack = [job.title, job.company_name, job.location_raw]
          .concat(countriesOf(job))
          .join(" ")
          .toLowerCase();
      }
    } catch (err) {
      $("sync-status").textContent = "Data unavailable";
      showState(
        "Could not load job data",
        "If you opened this file directly, serve the docs/ folder over HTTP (e.g. `python -m http.server`). " + String(err.message || err),
        false
      );
      return;
    }
    renderHeader();
    populateFilters();
    state = readUrl();
    render();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();

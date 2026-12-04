/* EU Tech & AI Jobs — zero-dependency dashboard.
 *
 * Security: every string from third-party ATS payloads is rendered through DOM APIs
 * (textContent / Text nodes). Markup is never built from data. Apply links are only
 * used when they parse as http(s) URLs.
 *
 * Privacy: the skills / CV matcher runs entirely in this page. Pasted CV text is scanned
 * in memory and discarded; only the canonical skill tags the user keeps are stored in
 * localStorage ("eutj-skills"). Nothing is ever sent over the network.
 */
"use strict";

(function () {
  const PAGE_SIZE = 100;
  const STORE = {
    saved: "eutj-saved",
    applied: "eutj-applied",
    theme: "eutj-theme",
    skills: "eutj-skills",
  };
  const FRESH_HOURS = { "24h": 24, "3d": 72, "7d": 168, "14d": 336 };
  const VISA_POSITIVE = new Set(["likely", "confirmed"]);
  const INTERN = "Intern / Working Student";
  const SENIORITY_ORDER = [
    INTERN,
    "Junior / New Grad",
    "Mid-Level",
    "Senior",
    "Staff / Principal / Lead",
    "Manager / Director",
    "Unspecified",
  ];
  const WORKPLACE_ORDER = ["Remote", "Hybrid", "On-site", "Unknown"];
  const EMPLOYMENT_LABELS = {
    full_time: "Full-time",
    part_time: "Part-time",
    contract: "Contract",
    internship: "Internship",
  };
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
  // One-click skill picker (all must be canonical taxonomy tags — checked by a unit test).
  const POPULAR_SKILLS = [
    "Python", "PyTorch", "LLM", "TypeScript", "React", "Go", "Rust", "Java", "Kotlin", "C++",
    "Kubernetes", "AWS", "Docker", "SQL", "FastAPI", "Node.js", "Terraform", "Spark",
  ];
  const VISA_TOOLTIPS = {
    offered: "The job posting itself mentions visa sponsorship — confirm details on the official posting",
    likely: "Employer-level indicator (unverified) — relocation/visa support varies by role; confirm on the official posting",
    no: "The job posting indicates no visa sponsorship or requires existing work authorization",
  };
  // Preset chips map onto ordinary filters, so they deep-link and combine naturally.
  const PRESETS = {
    new24: ["fresh", "24h"],
    visa: ["visa", true],
    intern: ["seniority", INTERN],
    ai: ["role", "AI / ML"],
    remote: ["remote", true],
    salary: ["salary", true],
  };
  const TEXT_KEYS = ["q", "country", "role", "seniority", "workplace", "emp", "tag", "fresh", "sort"];
  const BOOL_KEYS = ["visa", "remote", "salary", "saved", "hideApplied"];
  const SORTS = ["newest", "match", "company", "salary"];

  let jobs = [];
  let stats = null;
  let syncTime = null;
  let state = defaultState();
  let limit = PAGE_SIZE;
  let compiledTaxonomy = [];
  let canonicalTags = [];
  const saved = loadSet(STORE.saved);
  const applied = loadSet(STORE.applied);
  const skills = loadSet(STORE.skills);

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
      q: "", country: "", role: "", seniority: "", workplace: "", emp: "", tag: "", fresh: "",
      sort: "newest", visa: false, remote: false, salary: false, saved: false, hideApplied: false,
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

  /** Same rule as visa_label() in Python: posting evidence first, employer flag second. */
  function visaKind(job) {
    if (job.visa_evidence === "not_offered") return "no";
    if (job.visa_evidence === "offered") return "offered";
    if (VISA_POSITIVE.has(job.visa_sponsorship) && job.seniority !== "Intern / Working Student") {
      return "likely";
    }
    return null;
  }

  function isVisa(job) {
    const kind = visaKind(job);
    return kind === "offered" || kind === "likely";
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

  function tagsOf(job) {
    return job.tech_tags || [];
  }

  let toastTimer = null;
  function toast(message) {
    const box = $("toast");
    box.textContent = message;
    box.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () {
      box.hidden = true;
    }, 2200);
  }

  // --- matching --------------------------------------------------------------------------

  /** Transparent overlap score; jobs without description tags fall back to their title. */
  function matchInfo(job) {
    if (!skills.size) return null;
    let tags = tagsOf(job);
    let titleOnly = false;
    if (!tags.length && compiledTaxonomy.length && window.EUTJSkills) {
      tags = window.EUTJSkills.matchTags(job.title, compiledTaxonomy);
      titleOnly = true;
    }
    if (!tags.length) return null;
    const matched = tags.filter(function (t) { return skills.has(t); });
    const missing = tags.filter(function (t) { return !skills.has(t); }).slice(0, 3);
    const pct = Math.round((100 * matched.length) / Math.max(tags.length, 3));
    return { pct: pct, matched: matched, total: tags.length, missing: missing, titleOnly: titleOnly };
  }

  // --- URL state ---------------------------------------------------------------------------

  function readUrl() {
    const params = new URLSearchParams(window.location.search);
    const next = defaultState();
    for (const key of TEXT_KEYS) if (params.has(key)) next[key] = params.get(key) || "";
    for (const key of BOOL_KEYS) next[key] = params.get(key) === "1";
    if (!SORTS.includes(next.sort)) next.sort = "newest";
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
    if (state.emp && job.employment_type !== state.emp) return false;
    if (state.tag && !tagsOf(job).includes(state.tag)) return false;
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
    if (state.sort === "match" && skills.size) {
      const info = new Map(list.map(function (j) { return [j.uid, matchInfo(j)]; }));
      return list.sort(function (a, b) {
        const x = info.get(a.uid) || { pct: -1, matched: [] };
        const y = info.get(b.uid) || { pct: -1, matched: [] };
        return y.pct - x.pct || y.matched.length - x.matched.length || byNewest(a, b);
      });
    }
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

  function tagChip(tag, highlighted) {
    return el("button", {
      type: "button",
      class: "tag-chip" + (highlighted ? " is-match" : "") + (state.tag === tag ? " is-active" : ""),
      "data-action": "tag",
      "data-tag": tag,
      title: state.tag === tag ? "Remove tech filter" : "Filter by " + tag,
      text: tag,
    });
  }

  function renderMatchPill(info) {
    if (!info) return null;
    const tone = info.pct >= 70 ? "high" : info.pct >= 40 ? "mid" : "low";
    const label = info.pct + "% Match · " + info.matched.length + "/" + info.total + (info.titleOnly ? " · Title match" : "");
    return el("div", { class: "match-row" }, [
      el("span", {
        class: "match-pill match-" + tone,
        title: "Your skills cover " + info.matched.length + " of this job's " + info.total + " detected tags (scored over at least 3)",
        text: label,
      }),
      info.missing.length ? el("span", { class: "missing", text: "Missing: " + info.missing.join(", ") }) : null,
    ]);
  }

  function renderJob(job, now) {
    const isSaved = saved.has(job.uid);
    const isApplied = applied.has(job.uid);
    const extra = job.additional_countries || [];
    const info = matchInfo(job);
    const matchedSet = new Set(info ? info.matched : []);

    const meta = el("div", { class: "job-meta" }, [
      el("span", { class: "pill", text: job.role_category }),
      job.seniority !== "Unspecified" ? el("span", { class: "pill", text: job.seniority }) : null,
      job.employment_type === "part_time" || job.employment_type === "contract"
        ? el("span", { class: "pill pill-emp", text: EMPLOYMENT_LABELS[job.employment_type] })
        : null,
    ]);
    const tags = tagsOf(job).slice(0, 6);
    const main = el("div", null, [
      el("p", { class: "job-title", text: job.title }),
      el("div", { class: "job-company", text: job.company_name }),
      meta,
      tags.length ? el("div", { class: "tag-row" }, tags.map(function (t) { return tagChip(t, matchedSet.has(t)); })) : null,
      renderMatchPill(info),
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

    const visa = visaKind(job);
    const signals = el("div", { class: "signals" }, [
      isNew24(job) ? el("span", { class: "pill pill-new", text: "NEW 24h" }) : null,
      visa
        ? el("span", {
            class: "pill " + (visa === "no" ? "pill-novisa" : "pill-visa"),
            title: VISA_TOOLTIPS[visa],
            text: visa === "offered" ? "🛂 Visa Offered" : visa === "likely" ? "🛂 Visa Likely" : "🚫 No Sponsorship",
          })
        : null,
      job.salary_range
        ? el("span", {
            class: "pill pill-salary",
            title: job.salary_source === "posting" ? "Salary extracted from job posting" : "Salary from ATS",
            text: "💰 " + job.salary_range,
          })
        : null,
      job.language_check === "description_verified"
        ? el("span", {
            class: "pill pill-lang",
            title: "Full job description checked: no mandatory local-language requirement found",
            text: "🗣️ English Verified",
          })
        : null,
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
    const withPay = list.filter(function (j) { return j.salary_range; }).length;
    $("kpi-pay").textContent = list.length ? Math.round((100 * withPay) / list.length) + "%" : "–";

    syncControls();
    renderSkills();
    writeUrl();
  }

  function ensureOption(select, value) {
    if (value && !Array.from(select.options).some(function (o) { return o.value === value; })) {
      select.append(el("option", { value: value, text: value + " (0)" }));
    }
  }

  function syncControls() {
    $("q").value = state.q;
    for (const key of ["country", "role", "seniority", "workplace", "emp", "tag", "fresh", "sort"]) {
      const select = $("f-" + key);
      ensureOption(select, state[key]);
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

  function fillSelect(id, values, counts, labels) {
    const select = $(id);
    for (const value of values) {
      const label = labels ? labels[value] || value : value;
      select.append(el("option", { value: value, text: label + " (" + (counts.get(value) || 0) + ")" }));
    }
  }

  function countBy(fn) {
    const counts = new Map();
    for (const job of jobs) {
      for (const key of [].concat(fn(job))) {
        if (key === null || key === undefined) continue;
        counts.set(key, (counts.get(key) || 0) + 1);
      }
    }
    return counts;
  }

  function byCount(counts) {
    return Array.from(counts.keys()).sort(function (a, b) {
      return counts.get(b) - counts.get(a) || String(a).localeCompare(String(b));
    });
  }

  function populateFilters() {
    const countries = countBy(countriesOf);
    fillSelect("f-country", byCount(countries), countries);
    const roles = countBy(function (j) { return j.role_category; });
    fillSelect("f-role", Array.from(roles.keys()).sort(), roles);
    const levels = countBy(function (j) { return j.seniority; });
    fillSelect("f-seniority", SENIORITY_ORDER.filter(function (s) { return levels.has(s); }), levels);
    const places = countBy(function (j) { return j.workplace_type; });
    fillSelect("f-workplace", WORKPLACE_ORDER.filter(function (w) { return places.has(w); }), places);
    const types = countBy(function (j) { return j.employment_type || null; });
    fillSelect("f-emp", Object.keys(EMPLOYMENT_LABELS).filter(function (t) { return types.has(t); }), types, EMPLOYMENT_LABELS);
    const tags = countBy(tagsOf);
    fillSelect("f-tag", byCount(tags), tags);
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
      const h = stats.headline;
      const filteredOut = Number(h.ghost_and_noise_filtered) || 0;
      const compact = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });
      $("kpi-filtered").textContent = compact.format(filteredOut);
      $("kpi-filtered-box").title =
        filteredOut.toLocaleString("en") + " of " + (Number(h.raw_jobs_scanned) || 0).toLocaleString("en") +
        " scanned postings filtered out: older (>14d), non-European, non-English, or off-target" +
        (h.hidden_local_lang_filtered
          ? " — incl. " + Number(h.hidden_local_lang_filtered).toLocaleString("en") +
            " English-titled ads whose description quietly required a local language"
          : "");
    }
  }

  // --- skills panel --------------------------------------------------------------------------

  function persistSkills() {
    storeSet(STORE.skills, skills);
  }

  function setSkills(next, message) {
    const before = skills.size;
    for (const tag of next) if (canonicalTags.includes(tag)) skills.add(tag);
    persistSkills();
    if (before === 0 && skills.size > 0) state.sort = "match";
    if (message) toast(message);
    limit = PAGE_SIZE;
    render();
  }

  function removeSkill(tag) {
    skills.delete(tag);
    persistSkills();
    if (!skills.size && state.sort === "match") state.sort = "newest";
    render();
  }

  function renderSkills() {
    const popular = $("popular-skills");
    popular.replaceChildren.apply(
      popular,
      POPULAR_SKILLS.filter(function (t) { return canonicalTags.includes(t); }).map(function (t) {
        return el("button", {
          type: "button",
          class: "skill-pill" + (skills.has(t) ? " is-on" : ""),
          "aria-pressed": String(skills.has(t)),
          "data-skill": t,
          text: (skills.has(t) ? "✓ " : "+ ") + t,
        });
      })
    );
    const mine = $("my-skills");
    const list = Array.from(skills).sort(function (a, b) {
      return canonicalTags.indexOf(a) - canonicalTags.indexOf(b);
    });
    mine.replaceChildren.apply(
      mine,
      list.length
        ? list.map(function (t) {
            return el("button", { type: "button", class: "skill-pill is-on", "data-remove": t, title: "Remove " + t, text: t + " ✕" });
          })
        : [el("span", { class: "muted", text: "none yet — pick or paste to start ranking" })]
    );
    const sortSelect = $("f-sort");
    const matchOption = Array.from(sortSelect.options).find(function (o) { return o.value === "match"; });
    if (matchOption) matchOption.disabled = skills.size === 0;
    $("btn-match").classList.toggle("is-on", skills.size > 0);
  }

  function extractFromCv() {
    const area = $("cv-text");
    const text = area.value;
    area.value = ""; // the raw CV text is discarded immediately and never stored
    if (!text.trim()) {
      toast("Paste some text first");
      return;
    }
    const found = window.EUTJSkills ? window.EUTJSkills.matchTags(text, compiledTaxonomy) : [];
    if (!found.length) {
      toast("No known tech skills found — try the skill picker");
      return;
    }
    setSkills(found, "Found " + found.length + " skills — your text was discarded, only tags are kept");
  }

  function toggleMatchPanel() {
    const panel = $("match-panel");
    panel.hidden = !panel.hidden;
    $("btn-match").setAttribute("aria-expanded", String(!panel.hidden));
    if (!panel.hidden) panel.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  // --- actions -------------------------------------------------------------------------------

  function update(patch) {
    Object.assign(state, patch);
    limit = PAGE_SIZE;
    render();
  }

  function clearFilters() {
    const sort = skills.size ? "match" : "newest";
    state = defaultState();
    state.sort = sort;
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
      "employment_type", "workplace_type", "salary_range", "salary_source", "visa", "tech_tags",
      "published_at", "ats_provider", "url",
    ];
    const rows = filtered().map(function (j) {
      return [
        j.title, j.company_name, j.country, (j.additional_countries || []).join("; "), j.location_raw,
        j.role_category, j.seniority, j.employment_type || "", j.workplace_type, j.salary_range || "",
        j.salary_source || "", visaKind(j) || "", tagsOf(j).join("; "), j.published_at, j.ats_provider, j.url,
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
    for (const key of ["country", "role", "seniority", "workplace", "emp", "tag", "fresh", "sort"]) {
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
      if (!button) return;
      if (button.dataset.action === "tag") {
        update({ tag: state.tag === button.dataset.tag ? "" : button.dataset.tag });
      } else {
        toggleTracking(button.dataset.action, button.dataset.uid);
      }
    });
    $("btn-match").addEventListener("click", toggleMatchPanel);
    $("popular-skills").addEventListener("click", function (event) {
      const pill = event.target.closest("button[data-skill]");
      if (!pill) return;
      const tag = pill.dataset.skill;
      if (skills.has(tag)) removeSkill(tag);
      else setSkills([tag]);
    });
    $("my-skills").addEventListener("click", function (event) {
      const pill = event.target.closest("button[data-remove]");
      if (pill) removeSkill(pill.dataset.remove);
    });
    const addTyped = function () {
      const input = $("skill-search");
      const value = input.value.trim().toLowerCase();
      const tag = canonicalTags.find(function (t) { return t.toLowerCase() === value; });
      input.value = "";
      if (tag) setSkills([tag]);
      else if (value) toast("Unknown skill — pick one from the list");
    };
    $("btn-skill-add").addEventListener("click", addTyped);
    $("skill-search").addEventListener("keydown", function (event) {
      if (event.key === "Enter") {
        event.preventDefault();
        addTyped();
      }
    });
    $("btn-extract").addEventListener("click", extractFromCv);
    $("btn-skills-clear").addEventListener("click", function () {
      skills.clear();
      try {
        localStorage.removeItem(STORE.skills);
      } catch (err) {
        /* ignore */
      }
      $("cv-text").value = "";
      if (state.sort === "match") state.sort = "newest";
      toast("Skill profile cleared from this browser");
      render();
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
      const [jobsPayload, statsPayload, taxonomy] = await Promise.all([
        fetchJson("./data/jobs.json"),
        fetchJson("./data/weekly_stats.json").catch(function () { return null; }),
        fetchJson("./data/taxonomy.json").catch(function () { return null; }),
      ]);
      stats = statsPayload;
      if (taxonomy && window.EUTJSkills) {
        compiledTaxonomy = window.EUTJSkills.compile(taxonomy);
        canonicalTags = compiledTaxonomy.map(function (r) { return r.tag; });
      }
      syncTime = ts(jobsPayload.generated_at) || Date.now();
      jobs = (jobsPayload.jobs || []).filter(function (j) { return j && j.uid && j.title; });
      for (const job of jobs) {
        job._haystack = [job.title, job.company_name, job.location_raw]
          .concat(countriesOf(job), tagsOf(job))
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
    // Drop stored skills that are no longer canonical (taxonomy changed).
    for (const tag of Array.from(skills)) if (!canonicalTags.includes(tag)) skills.delete(tag);
    const options = $("skill-options");
    options.replaceChildren.apply(options, canonicalTags.map(function (t) { return el("option", { value: t }); }));
    renderHeader();
    populateFilters();
    state = readUrl();
    if (skills.size && !new URLSearchParams(window.location.search).has("sort")) state.sort = "match";
    render();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();

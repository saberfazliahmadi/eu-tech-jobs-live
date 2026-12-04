/* Shared canonical tech-tag matcher (browser + Node tests).
 *
 * Evaluates the taxonomy from ./data/taxonomy.json, which is generated from
 * src/job_tracker/filters/insights.py — Python and the browser use the exact same patterns.
 * Pure functions, no network, no storage, no DOM access.
 */
"use strict";

(function (root) {
  function compile(taxonomy) {
    return (taxonomy.tags || []).map(function (rule) {
      return {
        tag: rule.tag,
        patterns: rule.patterns.map(function (p) { return new RegExp(p.source, "g" + p.flags); }),
        requires: rule.requires.map(function (p) { return new RegExp(p.source, p.flags); }),
      };
    });
  }

  /** Map of canonical tag -> number of mentions (context rules applied). */
  function counts(text, compiled) {
    const out = new Map();
    if (!text) return out;
    for (const rule of compiled) {
      let hits = 0;
      for (const re of rule.patterns) {
        re.lastIndex = 0;
        const found = text.match(re);
        hits += found ? found.length : 0;
      }
      if (hits && (rule.requires.length === 0 || rule.requires.some(function (r) { return r.test(text); }))) {
        out.set(rule.tag, hits);
      }
    }
    return out;
  }

  /** All canonical tags present in the text, in taxonomy order. */
  function matchTags(text, compiled) {
    const found = counts(text, compiled);
    return compiled.map(function (r) { return r.tag; }).filter(function (t) { return found.has(t); });
  }

  const api = { compile: compile, counts: counts, matchTags: matchTags };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.EUTJSkills = api;
})(typeof self !== "undefined" ? self : this);

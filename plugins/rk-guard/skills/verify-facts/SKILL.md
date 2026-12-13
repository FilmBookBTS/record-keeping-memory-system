---
name: verify-facts
description: Opt-in primary-source fact and claim verification before publishing outward-facing copy, pricing calculations, legal/FTC disclosures, statistics, or platform/tool capability claims. Load only when verifying concrete factual claims—do not load for routine internal turns or Rapid Fire.
background: false
---

# Fact & Claim Verification Skill (`/verify-facts`)

Verify every material factual claim against a primary source before outward-facing publication, pricing/financial decisions, legal/FTC disclosures, or platform/migration decisions. Do not rely on self-rated confidence numbers (e.g., `"9/10"`) as proof—only verifiable evidence counts.

## Procedure
1. **Extract atomic claims:** List every number, date, price, quote, legal/policy requirement, statistic, or tool/platform capability claim in the draft.
2. **Check primary sources:** Verify each claim against an authoritative primary source (official docs, live URL/HTML, repository file:line, command output, or calculation script)—never secondary summaries or model memory.
3. **Label every claim:**
   - **`VERIFIED`** — exact primary source pointer cited (URL + date, `file:line`, or command output).
   - **`INFERRED`** — reasoned from cited verified facts; reasoning stated explicitly.
   - **`UNVERIFIED` / `UNKNOWN`** — no primary source confirmed; list the exact check needed before using or publishing.
4. **Gate:** Remove, soften, or hold any `UNVERIFIED` claim before publishing or committing money. Log any recurring factual trap in the brand's `REGRESSIONS.md`.

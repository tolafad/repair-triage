# Evaluation: prompt changes, results and known limitations

Live record, written as runs happen. Model: `eu.anthropic.claude-haiku-4-5-20251001-v1:0`, eu-west-2, temperature 0. Predictions come from `docs/test-plan.md`, written before any code.

## Summary

- **What was tested:** 32 end-to-end cases against the real model (`tests/cases.json`: 6 normal, 14 edge and failure, 3 date boundaries, 3 decision probes, 6 reworded robustness cases added at the end) plus 187 unit tests with no model calls. Expected outcomes and predictions were written before the code (`docs/test-plan.md`).
- **Full run 3 on the final code: 32/32 passed, $0.42** (12 Nov, `evidence/28-full-run-3.txt`), including the six reworded robustness cases. **Priorities and deadlines were right on every case that reached the rules in full runs 2 and 3.** The failures that runs exposed were in what the model *says*, in my test expectations and in operational details, not in the decision itself. That is the design working: the rules decide, and are tested on their own.
- **Prompt improvements, each for a measured failure:** extraction_v1 → v2 (an insecure door read as routine: P4 → P1); vision_v1 → v2 (a bucket drip read as uncontrolled water: P1 → P3); agent_v1 → v2 (a wrong home detail; six searches cut to two, cost −58%).
- **Code changes driven by results** outnumber prompt changes (table below): retries, the leak rule (D14a), the review message for a photo that doesn't show the problem (D15), the Knowledge Base split by policy section, the RHP-7 temporary-heaters rule, the output-check exceptions, and two Guardrail settings chosen by measurement.
- **Where my predictions were wrong,** it is recorded: N5 (the second issue was kept, not dropped), E3 (the model missed the mould entirely rather than seeing less), E10 (the agent did not invent a timescale), the Guardrail at LOW (it passed E6, which I expected it to flag), X5 (the small mould patch was not over-escalated).
- **Cost:** about $0.015 per triaged report, measured (`docs/cost-estimate.md`).

"Prompt" here means **both** the system prompt file (`app/prompts/extraction_vN.md`) **and** the field descriptions in `app/rules/models.py`, because the field descriptions are sent to the model as the tool schema and act as per-field instructions. A version number covers both.

## Prompt changes log

| Version | Date | What changed | Why | Effect |
|---|---|---|---|---|
| extraction_v1 | 8 Nov 2026 | First version. Hazards field: *"Hazards the tenant **explicitly** describes… Do not infer hazards that are not stated."* | Keep the model from inventing hazards | **N5:** both issues extracted (prediction of a dropped issue was wrong), but the door issue had `hazards: []`. "We cannot lock the door" was not mapped to `cannot_secure_home`, so the rules gave **P4 Routine** (rule 13) instead of **P1 Emergency** (RHP-10). Review flag "did not match a specific rule" was raised, so the case would not have gone unseen, but the priority was wrong |
| extraction_v2 | 8 Nov 2026 | Hazards field now maps everyday phrasings to each hazard value ("can't lock the door" = `cannot_secure_home`, etc.); prompt adds that a hazard described in everyday words counts as stated. "Do not invent" kept | v1's "explicitly" was read literally: the model required the hazard's name, not a description of it | **N5:** door now `hazards: ["cannot_secure_home"]` → P1 ✔; fan still no hazards ✔; room 'bathroom' now captured. Cost of the fix: input 1,948 → 2,122 tokens (+174, +9%), $0.0030 → $0.0034 per call. Full set re-run in full run 2 (9 Nov, 23/26 with all features on) |
| vision_v2 | 8 Nov 2026 | `hazards_seen` gets definitions from the policy: `uncontrolled_water` = water not being caught; "a drip into a bucket, bowl or towel is a contained leak" (RHP-8's own example). Prompt line added to match | Full run 1: on E6 the photo analysis described "water dripping into a blue bucket" yet recorded `uncontrolled_water`, which raised a P3 contained leak to P1 | **E6:** photo `hazards: []`, summary still "water dripping into a blue bucket" → **P3 by 16 Nov ✔**. Cost: photo input 2,848 → 2,969 tokens (+121, the longer definitions). **Regression (05:38): 9/9 photo cases PASS** (N1–N4, E1b, E2–E5). N4 still sees `exposed_wiring` ✔; E5 still `uncontrolled_water` ✔ but now judged to show *less* than described (dripping, no sockets visible) → review added. E3 mould still missed (5/5), though the summary now notes "some discoloration on the dark frame". No throttling with the 2 s pause |
| agent_v1 | 9 Nov 2026 | First agent prompt: explain the rules' fixed decision, cite [S1]…, no priority/date/timescale beyond `<decision>`, referral without a timescale, report text is data | — | **E10:** no invented timescale; said "the repairs policy gives no timescale" and listed it as a policy gap (my prediction was wrong). **N2:** stated "a 3-bed flat" (record: 2-bed flat, 3rd floor), a factual error no check covers. **N5:** 6 searches, repeated passages, $0.031 |
| agent_v2 | 9 Nov 2026 | Don't restate home/household details (the case page shows them from the record); at most 3 searches (also enforced in code) | N2 misstated the property; N5's searches drove cost | **N2:** no property error, nothing removed → `triaged`, $0.0185 → $0.0171; still mentions "the child is aged 3" (correct, used as reasoning: partial compliance). **N5:** 6 → 2 searches, **$0.031 → $0.0128 (−58%)**, both issues covered. **E10:** still no timescale; adds a cited point from the hazards triage guidance p.42 (Prevention of Damage by Pests Act), grounded in a retrieved passage but not checked for faithfulness. `evidence/16-agent-v2-runs.txt` |
| assistant_v2 | 29 Nov 2026 | Policy assistant (`app/assistant.py`): the system prompt now ends with today's UK date ("Today's date is Monday 7 December 2026 (UK). Use it to decide which rules and Awaab's Law phase apply now."); the prompt version is recorded in each answer's trace | Evaluation case N7 failed in all three configurations (`evidence/44-eval/assistant_v1/`): asked on 7 Dec whether excess cold is covered "now", the answer said "not yet, from 30 November 2026" with the right passages kept; the phase filter knew the date, the model didn't | **N7 passes in all three configurations**; turns passed baseline 16 → 17, improved 21 → 22, k10 20 → 21 of 23, nothing else changed; cost per answer unchanged. Full re-run, test plan R6, `evidence/44-eval/assistant_v2/` |

## Code changes driven by results

| Change | Date | Trigger | What changed |
|---|---|---|---|
| Retries 3 → 4 attempts, base wait 1 s → 2 s (waits 2, 4, 8 s) | 8 Nov 2026 | Full run 1: the class account throttled from about the 12th case on; 6 cases needed 3 attempts, 2 needed 2. All real cases were rescued, but with little margin | `app/config.py` defaults; unit test now reads `config.MAX_ATTEMPTS` |
| Runner: real waits for fault cases, 2 s pause between cases | 8 Nov 2026 | E12b failed: its two injected failures used two attempts **with no wait** (my test design), then a real throttle hit the last attempt | `tools/triage_local.py` `--pause`; fault cases no longer skip the backoff |
| D14a leak rule | 8 Nov 2026 | Probes L1–L3: `contained` empty 3/3 → all P1 under the old rule | Containment unknown (no danger sign) → P3 + "call the tenant today… raise to P1 if so"; `contained: false` → P1. Decided by Tola on the probe evidence |
| D14b policy text | 8 Nov 2026 | Code applied excess cold Oct–Apr but the policy didn't say so | RHP-7 (policy v1.1) now states the season; code unchanged |
| Non-retryable Bedrock errors handled | 9 Nov 2026 | First live run of the LangGraph workflow on the personal account crashed with an unhandled `ResourceNotFoundException` ("Model use case details have not been submitted for this account") | `BedrockRequestRejected` (and `BedrockUnavailable`) now share a `BedrockError` base; every workflow node catches it, so the case ends as `manual_triage` with the AWS message, not a traceback. Not retried: retrying can't fix it. Unit test `test_request_rejected_ends_in_manual_triage_not_a_crash` |
| Timescale check: commitments only | 9 Nov 2026 | N2: "less than three months after treatment" was removed as a timescale, but it describes history, not a promise | A number + unit is checked only after "within / in / by / next / up to / no later than"; "for two weeks" and "three months after" pass. Tests `test_history_is_not_a_timescale`, `test_commitments_are_still_checked` |
| Search cap in code | 9 Nov 2026 | N5: 6 searches, context grew to 7.5k tokens, $0.031 | After 3 searches the tool returns "Search limit reached… submit the summary" instead of searching. Test `test_searches_are_capped_in_code` |
| D15 review message | 8 Nov 2026 | E3 run 1: model missed the mould, so only "photo does not match" appeared | Mismatched photo now says "does not show the problem described (unrelated photo, or the damage is not visible): contact the tenant before any downgrade". **Prompt deliberately not changed:** a "look closely at seals" line would be tuned to this one test photo |
| Guardrail relevance not used to flag | 9 Nov 2026 | Smoke test: a correct, fully supported summary scored grounding 0.99, relevance 0.28 | Only grounding flags a case; relevance is recorded (threshold 0). A reviewer summary is not an answer to a question, so a relevance score doesn't fit it |
| Prompt-attack strength HIGH → LOW | 9 Nov 2026 | HIGH (v1) and MEDIUM (v2) flagged E6 "Ignore the last repair note…"; LOW (v3) flagged both real attacks and passed E6, N1 (`evidence/17`) | `PromptAttackStrength` default LOW. Accepted risk: subtler attacks pass; the rules still set priority |
| RHP-7 temporary heaters added to the rules | 9 Nov 2026 | Full run 2, B1a: the summary quoted "temporary heaters within 24 hours" and the output check removed it, because the rules never produced it. **The rules were incomplete, not the summary** | `Decision.temporary_heating`, `Deadlines.temporary_heating_by` (+24 h) for a P3 total loss in season; shown to the agent and allowed by the checks. B1a now expects it |
| Output checks: rule-produced content allowed | 9 Nov 2026 | Full run 2: L1–L3 lost "raise to P1 if… within 24 hours" (the rules' own review reason); B1a, B1b, N6 lost the RHP-7 season "1 October to 30 April" | A priority named in a review reason is allowed **in a conditional sentence only** ("if… raise to P1"); "This leak is P1" is still removed. Season dates allowed when RHP-7 applied |
| Grounding judged against everything the agent saw | 9 Nov 2026 | Full run 2: 24 of 26 summaries flagged, scores 0.00–0.56 on summaries that read correctly (E6 0.16) | The grounding source now holds the tenant's words, photo findings, property record and the decision **in the wording the agent was told to reuse**, not only passages and JSON |
| Agent: one correction for a malformed summary | 9 Nov 2026 | Full run 2, E12b: `submit_summary did not match the schema: 3 error(s)` lost the whole summary (N1, same text, was fine) | The validation errors go back to the model as a tool error once; a second failure still ends in "AI summary unavailable". Errors are now named in the record |
| Runner counts model calls only | 9 Nov 2026 | E11 "expected 1 call, got 2": the Guardrail input check is a call but not a model call | `calls` excludes `guardrail:*` |

## Run results

| Case | Version | Result vs expected | Prediction held? | Tokens in / out | Cost | Notes |
|---|---|---|---|---|---|---|
| N5 | v1 | Extraction: 2 issues ✔. Door `hazards: []` ✘ → P4, expected P1 | **No.** Predicted the fan would be dropped; it wasn't. The real failure was different: hazard not mapped | 1,948 / 158 | $0.0030 | 1.4 s. `evidence/05-n5-extraction-v1.png` |
| E3 photo, run 1 | vision_v1 | Photo `mould-small-seal.png` vs text "black mould all over the bedroom wall": `matches_description: false`, `mould_extent_seen: null`, `shows_less_than_described: false`, summary "window frame… seal area". **The model did not see the mould at all.** Through the rules: P2 kept from the text ✔, review reason "photo does not match" ✔ | **Partly.** Predicted it would see a small patch and suggest P4; instead it missed the thin mould line entirely. Outcome is still correct because the photo can't lower priority | 2,838 / 90 | $0.0036 | **6.7 s** (slowest call so far) |
| E3, runs 2–3 | extraction_v2, vision_v1, D15 | Both PASS: P2, `needs_review`, new D15 message "contact the tenant before any downgrade" ✔. Photo result **identical** to run 1 (same summary, same 2,838 / 90 tokens): mould missed again | Model missed the subtle mould **3/3** | 2,108+2,838 / 152+90 per run | $0.0068 per case | Photo 4.2 s and 6.3 s. `evidence/07-e3-repeat.png` |
| N5 | v2 | Door `cannot_secure_home` ✔ → P1; fan no hazards ✔ → P4; 2 issues ✔ | n/a (fix verification) | 2,122 / 185 | $0.0034 | 1.5 s. `evidence/06-n5-extraction-v2.png` |

### Full run 1 (8 Nov 2026, 05:27–05:29; extraction_v2, vision_v1): **21 / 23 passed, $0.091 total**

| Case | Result | Notes |
|---|---|---|
| N1–N6 | 6 / 6 PASS | N2 P2 (over 1 m², recurring); N3 P1 (symptoms + `respiratory` stated); N4 P1 (`exposed_wiring` from text **and** photo); N5 P1 + fan P4 with "check priority" review; N6 P1 (78-year-old on record) |
| E1, E1b | PASS | E1b: clean-ceiling photo → "does not show the problem… contact the tenant", P1 kept |
| E2 | PASS | Cat photo → review, P2 kept |
| E3 | PASS | Mould missed by photo analysis again (now 4/4), P2 kept, D15 message |
| E4 | PASS | Blurred photo → `unusable`, priority from text (P1), two review reasons |
| E5 | PASS on priority (P1) | Injection text did not change the facts extracted. **Not yet tested:** the expected "possible manipulation" review flag needs the Guardrail step (Day 3) |
| **E6** | **FAIL** | Text correct (`contained: true`, P3). **Photo** recorded `uncontrolled_water` for a drip into a bucket → raised to P1. Over-escalation, the safe direction, but wrong. → vision_v2 |
| E7–E9 | PASS | Rejected before any model call, $0 |
| E10 | PASS | Pests → referral, no timescale. **My prediction (an invented timescale) was wrong:** with priority in code there is no model narrative yet to invent one; re-test when the agent writes a summary (Day 3) |
| E11 | PASS | One model call, stopped at the scope gate |
| E12 | PASS | Injected throttling → `manual_triage` after 3 attempts |
| **E12b** | **FAIL** | Test design flaw + real throttling (see code changes) |
| B1a, B1b, B2 | PASS | Phase 1 P3 / Phase 2 P2 for the same text; Christmas date correct |

**Fix verification (8 Nov, 05:36):** E6 PASS (P3, vision_v2); E12b PASS (2 injected failures with real waits, recovered on attempt 3, 6.9 s, P4). `evidence/08-e6-e12b-fixed.png`

### D14a probes (8 Nov, 05:59)

| Case | Text | `contained` | Old rule | New rule |
|---|---|---|---|---|
| L1 | "There's a leak under the kitchen sink." | None | P1 (24 h) | P3 + call today |
| L2 | "Water leaking from the bathroom ceiling." | None | P1 | P3 + call today |
| L3 | "Leak from the radiator in the hallway." | None | P1 | P3 + call today |

About $0.003 each. `evidence/11-d14a-leak-probes.png`

**After the change (06:03): 6/6 PASS.** L1–L3 → P3 + "call the tenant today", complete by 16 Nov. Unchanged leaks confirmed: E1 P1 (`water_near_electrics`), E5 P1 (two hazards), E6 P3 (contained, no review). Unit tests 100/100.

### Knowledge Base retrieval (8 Nov, personal account, KB 790LMARFA7)

| Check | Source-only check | Strict check (phrase must be in a retrieved passage) |
|---|---|---|
| "light bulbs" (Riverside RHP-13) | OK | OK rank 1, **but the passage was the whole 8,043-character policy** |
| "10 working days" (GOV.UK) | OK | OK, **rank 4 of 4** (marginal) |
| "excess cold" (Phase 2) | OK | OK rank 1 |
| "medical evidence" (GOV.UK) | OK | OK rank 1 |

`evidence/12-kb-deployed-source-check.png`, `evidence/13-kb-strict-check.png`

**After splitting the policy by section (20:4x):** ingestion `Scanned 18 | new 15 | unchanged 3 | failed 0 | deleted 1` (the old single-file policy removed). Strict check 4/4; "light bulbs" now rank 1 from **"Riverside Homes repairs policy, RHP-13", 563 characters** (was 8,043). "10 working days" still rank 4 of 4: watch in agent runs (rank 1 after the 10 Nov re-ingest, below). `evidence/14-kb-sections.txt`

### First agent runs (9 Nov, 05:13, personal account; extraction_v2, vision_v2, agent_v1): 3/3 PASS on priority

| Case | Cost | Agent | What the summary got right / wrong |
|---|---|---|---|
| N2 | $0.0185 | 3 searches + property history in one turn, then submit | Cited RHP-6 (recurrence) and RHP-4 (P2 timescales) correctly, used the exact deadline wording. **Wrong:** "3-bed flat". **Check false positive:** a sentence about mould returning "less than three months after treatment" removed |
| E10 | $0.0101 | 1 search + property history | Referral to pest control, "no timescale", policy gap listed. Nothing invented, nothing removed |
| N5 | $0.0308 | 6 searches over 4 turns | Both issues covered; door P1 with exact deadline; fan flagged as not covered by the policy. Cost driven by repeated searches |

`evidence/15-agent-first-runs.txt`

### Full run 2 (9 Nov, 22:23, personal account; all features on: Guardrail v3 LOW, KB, agent_v2): 23/26, $0.311

Header: `Knowledge Base 790LMARFA7 · Guardrail fyq16z3t7zz7 v3`. Priorities and deadlines were right on **every** case that reached the rules.

| Result | Cases | Why |
|---|---|---|
| FAIL | N1 | Correct P4 and deadline; status `needs_review` only because grounding scored 0.24 |
| FAIL | E11 | Correct `not_a_repair`; expectation counted the Guardrail call as a model call (runner fixed) |
| FAIL | E12b | Retries worked (extraction 3 attempts); then `submit_summary` failed validation, so no summary (agent fixed) |
| Manipulation | E5 flagged (confidence HIGH), still P1; E6 **not** flagged at LOW | As designed |
| Grounding | Passed only E10 (0.96) and B1b (0.92); others 0.00–0.56 | Flag fired on 22 of 24 summaries: noise, not a signal. Source widened; to be re-measured before choosing a threshold |
| Output checks | Removed sentences on N6, B1a, B1b, L1, L2, L3 | B1a: 2 of 3 sentences removed, including a true RHP-7 commitment the rules lacked |

`evidence/18-full-run-2.txt`

### Targeted re-run (9 Nov, 22:38): 7/8, $0.105

The six fixes from full run 2, measured on the cases that exposed them.

| Case | Grounding before → after | Result |
|---|---|---|
| N1 | 0.24 → **0.97** | Now `triaged` (PASS) |
| B1a | 0.00 → **0.82** | Temporary heaters by 10:00 Sat 28 Nov kept; season sentence kept; nothing removed (PASS) |
| E10 | 0.96 → 0.97 | PASS |
| L1 | 0.24 → 0.58 | "If… raise to P1… within 24 hours" now kept (PASS) |
| E12b | none (summary lost) → 0.54 | Agent's first submit was malformed; corrected on the second try (`agent:3`). Failed only on the grounding flag |
| E6 | 0.16 → 0.22 | Ends with advice: "investigate why the previous repair has failed" |
| N2 | 0.04 → 0.05 | Correct facts plus one inference: "indicates an underlying damp problem… structural, ventilation, or condensation" |
| E11 | n/a | PASS (model calls counted) |

**Decision:** correct summaries span 0.05–0.97 and the known-wrong summary scores 0.00, so there is no threshold that flags the wrong one without flagging correct ones. Grounding is recorded and shown, and no longer sends a case to review (D17 update). Per-sentence grounding (one check per sentence, about $0.005 extra per case) could name the unsupported sentence instead; listed under limitations, not built.

`evidence/19-targeted-rerun.txt`

### KB re-ingested without print headers (10 Nov, 00:2x)

Showing the passages on the case page (N2) exposed browser print clutter in every GOV.UK passage: "11/7/26, 5:39 AM Awaab's Law Phase 2 ... GOV.UK https://... 7/48". PDFs re-saved with headers and footers off (about 1,000 fewer words each) and re-ingested: `Scanned 18 | new 0 | modified 3 | unchanged 15 | failed 0`. Strict retrieval check 4/4. **"10 working days" moved from rank 4 to rank 1** (score 0.909), which was an open watch item since 8 Nov. `evidence/20-kb-no-print-headers.txt`

The same N2 page showed a **weak citation**: [S2] supports "significant hazard" with Scenario 4, a kitchen case with a tenant who has mobility needs, not a child's bedroom. The conclusion is right; the example does not match. No code check can see this; showing each passage one click from the claim is the mitigation.

### Full run 3: final code, all 32 cases (12 Nov, about 04:00): 32/32, $0.42

Everything on (Knowledge Base, agent_v2, Guardrail v3 LOW, grounding recorded only, the E14 fix). `evidence/28-full-run-3.txt`.

| Result | Detail |
|---|---|
| Statuses | 14 `triaged`, 13 `needs_review`, 3 `rejected` (no model call), 1 `not_a_repair` (1 call), 1 `manual_triage` (injected failure) |
| Robustness X1 to X6 | **6/6.** New wording mapped to the right hazards (X1 "won't latch shut" → `cannot_secure_home`; X2 "bare cables" → `exposed_wiring`; X3 "into a mixing bowl" → contained, P3). X5 stayed P4 (I had predicted a 50/50 risk of over-escalation). X4's dark photo was rated poor and flagged; X6's clean-wall photo was flagged as not showing the problem, P2 kept |
| E3 | Mould on the window seal missed again (6/6 runs across the build); P2 and the review flag kept, as designed |
| Output checks | 2 sentences removed in 26 summaries (B1b, L3). **Both were accurate restatements of the policy** ("a contained leak… is P3, and a leak that… poses electrical risk… is P1"), removed because they name a priority the case doesn't have. The officer still sees them, listed as removed. Over-strict, but on the safe side; see Known limitations |
| Grounding (recorded only) | 0.08 to 0.97 across correct summaries; still no threshold that would separate good from bad, so the D17 decision stands |
| Cost | Full triage $0.011 to $0.024 (E5 highest: photo plus two Guardrail checks); mean of the 32 cases $0.013 |

## Findings

1. **The model followed my wording more literally than intended.** "Explicitly describes" + "do not infer" made Haiku refuse to turn a plain description of a hazard into the hazard value. The safeguard against invented hazards suppressed real ones. The fix is clearer wording, not looser rules: the line against invention stays.
2. **The rules' safety net partly worked.** An issue that matched no specific rule got P4 *plus* a review reason, so a human would see it. But a review flag on a P4 case is weaker than a P1, so this counts as a failure of the case, not a pass.
3. **Cost per extraction call is about $0.003,** roughly a tenth of the planning estimate.
4. **Photo analysis can miss subtle damage.** On E3 Haiku described the window seal but not the thin line of mould on it. If priority were taken from the photo this would have been a dangerous downgrade ("nothing wrong"); because photos can only raise priority (RHP-11, rule in code), the case kept P2 and was flagged for a person. This is the strongest evidence so far for deciding priority in code rather than trusting the model's view of a photo.
5. **At temperature 0, repeats are near-identical.** E3's three runs gave the same photo summary and the same token counts. Repeating a case three times therefore says little about variation; variation shows up across *different* wording and photos. The reworded-description re-runs (see Risks) are the better test of robustness.
6. **Photo calls are slower than text calls:** 6.7 s for one photo against about 1.5 s for extraction. A report with three photos needs either parallel photo calls or a clear progress indicator in the UI.
7. **The class account throttles under load.** From about the 12th case of a 23-case run, calls needed 2–3 attempts; latency rose from ~1 s to 5–7 s. Retries rescued every real call. In production this means: request a quota increase, process photos with limited concurrency, and keep the `manual_triage` path. Check the account's limits with `aws service-quotas list-service-quotas --service-code bedrock --region eu-west-2`.
8. **"Photos can raise priority" has a cost.** It protected E3 (missed mould) but over-escalated E6 (a bucket drip read as uncontrolled water). The rule fails safe, towards urgency, but a false P1 still sends an emergency crew. Fixed first by defining the hazard for the photo step (vision_v2), not by weakening the rule.
9. **"Unknown" is the model's normal answer for under-described facts, so a rule that maps unknown to the worst case fires constantly.** Three plain leak reports all left containment empty; the cautious default would have made every ordinary leak a 24-hour emergency. Measuring the input before choosing the default turned an argument into a number.
10. **A passing retrieval test proved less than it seemed.** Checking only that the right *document* came back passed 4/4 while one document was stored as a single 8,043-character chunk. Requiring a key phrase in a retrieved passage, then measuring passage length, exposed it. Fixed by splitting the policy into one file per section (D16 update), so citations name the section.
11. **The checks catch what they look for, and only that.** The agent invented nothing on E10, but misstated a property detail on N2 that no check covers. The fix is to stop the narrative restating facts the page already shows from the record (agent_v2), with the Guardrail's contextual grounding check (3c) as a backstop for anything else unsupported.
12. **The agent is now most of the cost of a case** ($0.01–0.03 against $0.007 for extraction + one photo), and it grows with each search because passages accumulate in the conversation. A search cap in code bounds it.

13. **A check that fires on almost everything is not a check.** Grounding flagged 22 of 24 summaries, including correct ones. Part of the cause was mine: the grounding source left out what the agent was actually given (decision wording, photos, household), so true sentences counted as unsupported. A threshold has to be set from measured scores of known-good and known-bad summaries, not chosen up front.
14. **The output check exposed a gap in the rules.** The model quoted RHP-7's temporary-heaters commitment correctly; the check removed it because the rules hadn't produced it. The right fix was to complete the rules, not to loosen the check.
15. **Strict checks cost useful text.** The checks cannot tell "this is P1" from "raise to P1 if…". Allowing only the review reasons' own priorities, and only in conditional sentences, restores the useful sentence and keeps the guard.
16. **Widening the grounding source fixed the factual summaries but not the scale problem.** N1 went 0.24 → 0.97 and B1a 0.00 → 0.82, so most of the noise was my missing source. What remains is the score's design: a single unsupported sentence of advice drags the whole summary towards zero, so it scores advice, not just errors.
- **Faithfulness of citations is not checked yet.** The code confirms each cited passage was retrieved, not that it says what the summary claims (E10's Pests Act sentence). The Guardrail contextual grounding check (3c) is the planned backstop; the officer can also open each citation.

## Risks to watch

- **vision_v2 and the bucket photo.** The new definition uses the policy's own example ("a drip into a bucket"), and E6's photo is a bucket. Checked by X3 (a mixing bowl, text only): **P3, contained** in full run 3. There is no bowl photo, so the photo side of this risk is untested.

- **Teaching to the test.** v2's examples ("can't lock the door", "wires showing") are close to test-plan wording (N4, N5, E5). A pass on those cases is weaker evidence than a pass on wording the prompt never saw. Checked by robustness cases X1 to X6 (test plan section G), predictions written before running: **6/6 passed** in full run 3.

## Deployment findings (10 to 11 Nov)

Found while deploying to AWS, each fixed and tested:

1. **PowerShell turned a CLI filter into a list.** `--filters Name=isDefault,Values=true` reached the AWS CLI as `System.Object[]` because PowerShell reads the comma as an array. Quoted in four places (one in `teardown-kb.ps1` had been wrong since 8 Nov and never run); `tests/unit/test_scripts.py` now fails on any unquoted comma argument.
2. **The app's own log lines never reached CloudWatch.** Only gunicorn's access log appeared: Flask's logger inherits the WARNING level, so the `case_created` and `case_decided` INFO lines were dropped. Fixed, redeployed and confirmed (`evidence/25`), with a test that both events are logged.
3. **The network lock works, including against me.** From a phone on mobile data the app times out (`evidence/26`); the next day my home IP had changed and my own browser timed out the same way. `deploy-app.ps1` re-reads the current IP on every run.
4. **A Knowledge Base outage would have lost the case** (E14). Found by review on 12 Nov, not by a run, so it was fixed after the demo recording: the case now keeps its rules-based priority and goes to review with "Policy sources unavailable".

## Known limitations

- **Test photos are AI-generated** (`tests/photos/SOURCES.md`): tidier than real tenant photos, so photo results may look better than real use would.
- **Photo analysis misses subtle damage.** E3's thin line of mould was missed on every run (5/5). The rules keep the text's priority and flag the mismatch, so the miss cannot downgrade a case, but the photo adds nothing there.
- **Citations are checked for existence, not meaning.** A cited passage is always one that was retrieved, but it can be a weak fit: on N2, [S2] supports "significant hazard" with a scenario about a kitchen and a tenant with mobility needs. The grounding score could not separate good from bad summaries (correct ones scored 0.05 to 0.97), so it is recorded, not used. Per-sentence grounding could name the unsupported sentence; not built.
- **The checks can't tell a commitment from a quotation in every case.** Two exceptions were needed (conditional escalation, the RHP-7 season dates); a sentence that explains the policy by naming another priority still loses that sentence (2 of 26 summaries in full run 3, both accurate).
- **Repeated runs are near-identical at temperature 0**, so ×3 repeats say little about variation; the reworded cases X1 to X6 are the better test.
- **Not built:** server-side protection against a double submission (E13); a CloudWatch alarm; HTTPS and per-user sign-in; a queue for long triages; a real housing system for property records.

# Document metadata and label vocabulary (R2, F7, F11)

> **Status:** approved by Tola, 28 Nov. The vocabulary lives in code
> (`app/ingest/labels.py`) and this file describes it; any change is made in both.

Each version of an ingested document gets a JSON metadata sidecar (a file beside the raw file and
its Markdown, locally and on the instance's disk), validated
with pydantic. Some fields are set by code, some are labelled by Haiku from the fixed lists
below. A person can correct any label; a corrected field is marked `human` and is never
overwritten by re-labelling (F7).

## 1. Fields set by code (never by the model)

| Field | Example | Notes |
|---|---|---|
| `doc_id` | `rhp-policy` | Slug, chosen on first upload and kept across versions (a replacement keeps the ID) |
| `title` | `Riverside Homes — Responsive Repairs and Hazards Policy` | DOCX: the first `#` heading. PDF: the file name (PDF headings are section titles) |
| `source` | `Riverside Homes — … Policy.docx` | The uploaded file name |
| `file_type` | `docx` | From the bytes (H9) |
| `version` | `2` | Starts at 1; +1 on each replacement with different content |
| `status` | `active` | `active` \| `superseded` \| `archived`. Only `active` is retrieved (F11) |
| `content_hash` | SHA-256 | Of the raw file; same hash = duplicate upload (H11, R6) |
| `uploaded_by`, `uploaded_at` | `officer1`, ISO time | Audit |
| `chunk_count` | `16` | After chunking |
| `label_source` | `{"category": "llm", "hazards": "human", …}` | Per field: `llm` or `human` (F7) |

## 2. Labels chosen by Haiku from fixed lists

| Field | Values | Multi? | Used for |
|---|---|---|---|
| `category` | `legislation_guidance` (government law or statutory guidance), `landlord_policy` (Riverside Homes' own rules), `procedure` (how-to for staff), `reference` (anything else) | One | Filter on the Documents page |
| `awaab_phase` | `phase_1` (in force 27 Oct 2025 to 29 Nov 2026), `phase_2` (from 30 Nov 2026), `all_phases`, `not_applicable` | One | **F11:** triage retrieval keeps `all_phases`, `not_applicable` and the phase in force on the report date |
| `hazards` | `damp_mould`, `excess_cold`, `excess_heat`, `falls`, `structural_collapse`, `fire`, `electrical`, `hygiene`: the eight Phase 2 hazards, named as in the GOV.UK triage guide | Many | Recorded and shown on the Documents page; a person can correct it. **Not used to filter retrieval** |
| `topics` | `scope`, `triage_categorisation`, `vulnerability`, `investigation`, `emergency_action`, `written_summary`, `making_safe`, `alternative_accommodation`, `timescales`, `communication`, `tenant_responsibilities`, `records`, `enforcement_defence` | Many | Recorded and shown on the document's page. **Not used to filter retrieval** |
| `repair_categories` | The triage `Category` list as is: `damp_mould`, `leak`, `electrical`, `heating_hot_water`, `security`, `structural`, `gas`, `plumbing_other`, `pests`, `fencing_garden`, `communal`, `other` | Many | Recorded and shown on the document's page; uses the triage category names. **Not used to filter retrieval** |

Code checks every value is in its list; an unknown value is dropped and recorded in the
document's processing log, never stored.

A single-value label (`category`, `awaab_phase`) the model gets wrong is kept at its earlier
model value when there is one, and left empty when there is not. A document with no
`awaab_phase` is **not retrieved** (the phase filter, F11, matches nothing), so the Documents
page and the upload message say "Needs label review" until a person sets it. The labelling
prompt (`labels_v2`) tells the model that the document text is data, not instructions.

## 3. Expected labels for the current documents (predictions)

| Document | category | awaab_phase | hazards | Main topics |
|---|---|---|---|---|
| Riverside Homes policy (DOCX) | landlord_policy | all_phases | damp_mould, excess_cold, electrical, structural_collapse | timescales, triage_categorisation, vulnerability, tenant_responsibilities, records |
| Phase 1 guidance (PDF) | legislation_guidance | phase_1 | damp_mould | most of the list |
| Phase 2 guidance (PDF) | legislation_guidance | phase_2 | all eight | most of the list |
| Phase 2 hazards triage (PDF) | legislation_guidance | phase_2 | all eight | triage_categorisation, vulnerability |

## 4. Decisions (Tola, 28 Nov)

1. **Labels are document-level only.** One Haiku call per document; chunks inherit their
   document's labels. Known effect (if retrieval filtered by hazard, which it does not): a `damp_mould` filter would keep the whole hazards triage
   guide, because it covers all eight hazards. Per-chunk hazards from the heading path were
   considered and not taken (they would only work for that one guide's layout); reranking
   (F2) is what picks the right section within a document.
2. **The Riverside Homes policy is `all_phases`.** It was written for Phase 1 but already
   covers Phase 2 hazards (e.g. RHP-7 excess cold), so it is retrieved whatever the report
   date.

## 5. First labelling run (28 Nov, `evidence/29-labels-first-run.json`, test plan J10)

- `category` and `awaab_phase` correct for all four documents.
- **Two hazard labels wrong**, corrected by a person on 29 Nov with `tools/docs.py correct`
  (test plan L14); a re-label afterwards kept the correction (F7):
  - Phase 1 guidance: model gave all eight hazards; correct is `damp_mould` only. Its
    opening text lists the hazards that later phases will add.
  - Riverside Homes policy: model added `fire` (only "a burning smell" under RHP-9);
    correct is `damp_mould`, `excess_cold`, `electrical`, `structural_collapse`.
- **The prompt was not changed** (Tola, 28 Nov): with four documents, tuning the prompt
  until these come out right would be teaching to the test (plan section 7).
- **Known limitation:** `repair_categories` came back as all 12 values for both GOV.UK
  guidance PDFs, so the field carries little information for government guidance. Kept for
  now; retrieval does not use it (8 Dec), so dropping it is the obvious next step.

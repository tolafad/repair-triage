# Knowledge base sources

These documents are uploaded to S3 and ingested into the Bedrock Knowledge Base. The triage app retrieves from them and cites them. Nothing in AWS is the only copy; this folder is the source of truth.

| File | What it is | Source / licence |
|---|---|---|
| `riverside-homes-repairs-policy.md` | The landlord's repair and hazard policy. **Fictional organisation**, written for this project | Own work |
| `govuk/awaabs-law-phase-1-guidance.pdf` | *Awaab's Law Phase 1: Guidance for social landlords* (timeframes for repairs). In force until 29 Nov 2026 | GOV.UK, MHCLG. Open Government Licence v3.0 |
| `govuk/awaabs-law-phase-2-guidance.pdf` | *Awaab's Law Phase 2: Guidance for social landlords*. Applies from 30 Nov 2026 | GOV.UK, MHCLG. Open Government Licence v3.0 |
| `govuk/awaabs-law-phase-2-hazards-triage.pdf` | *Awaab's Law Phase 2: Guidance to support triaging of hazards* | GOV.UK, MHCLG. Open Government Licence v3.0 |

## Downloading the GOV.UK documents (Tola)

The workspace can't download from gov.uk, so save these yourself. In each case open the page in a browser → **Print → Save as PDF**, with **More settings → Headers and footers unticked** → save into `kb\govuk\` with the filename above.

1. Phase 1: https://www.gov.uk/government/publications/awaabs-law-guidance-for-social-landlords/awaabs-law-guidance-for-social-landlords-timeframes-for-repairs-in-the-social-rented-sector
2. Phase 2: https://www.gov.uk/government/publications/awaabs-law-phase-2-guidance-for-social-housing-landlords/awaabs-law-phase-2-guidance-for-social-landlords
3. Hazards triage: https://www.gov.uk/government/publications/awaabs-law-phase-2-hazards-guidance-for-social-landlords/awaabs-law-phase-2-guidance-to-support-triaging-of-hazards

Downloaded 7 Nov 2026 with the browser's "Save as PDF" (Chrome/Edge); **re-saved 10 Nov with "Headers and footers" unticked**, because the browser's print header (date, page title, URL, page number) was being indexed into every passage (seen on the case page for N2). Project 2's text check (`tools/check_kb_docs.py`, not part of this repository) confirmed text: Phase 1 52 pages / 17,164 words (was 18,308 with headers); Phase 2 66 / 20,831 (was 21,821); hazards triage 48 / 13,023 (was 13,839). A first attempt with "Microsoft Print to PDF" produced image-only pages with 0 extractable words; it was caught by the check and re-saved.

## Facts the code relies on (verified against GOV.UK, 7 Nov 2026)

| Rule | Value | Where |
|---|---|---|
| Phase 1 in force | from 27 Oct 2025: all emergency hazards + significant damp and mould | Phase 1 guidance §1 |
| Phase 2 in force | from 30 Nov 2026: adds excess cold, excess heat, falls, structural collapse, fire and explosions, electrical, domestic hygiene | Phase 2 guidance §1 |
| Emergency hazard | investigate and make safe within 24 hours of becoming aware | Phase 1 §1.4, §5 |
| Significant hazard: investigate | within 10 working days of becoming aware | Phase 1 §1.4, §4.1.1 |
| Written summary | within 3 working days of the investigation concluding | Phase 1 §1.4, §6 |
| Safety work (significant) | within 5 working days of the investigation concluding | Phase 1 §1.4, §7 |
| Supplementary preventative work | start within 5 working days; otherwise as soon as reasonably practicable and within 12 weeks | Phase 1 §1.4, §7.2 |
| Clock start | day of awareness = day zero; day one = next working day | Phase 1 §3 |
| Can't make safe in time | suitable alternative accommodation at landlord's expense | Phase 1 §1.4, §8 |
| Vulnerability | accept reported vulnerability at face value; no medical evidence required | Phase 2 hazards triage guidance |

The guidance is non-statutory; the Regulations are the law. The app presents deadlines as a triage aid for a human officer, not as legal advice.

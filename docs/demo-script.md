# Demo script (about 7 minutes 40 seconds; the limit is 8)

The brief asks for a 5 to 8 minute demo of the deployed application showing a successful flow and a failure or review case. This one also shows each of the six final-project requirements (R1 to R6).

Record screen and voice (OBS, or Win+Alt+R). Pausing the recording while a page is working is fine.

## Before recording

1. Deploy (the app was torn down, so this is a first deploy): `.\infra\deploy-app.ps1 -AwsProfile personal -SeedDocuments`, then add the users `tola` (editor) and `officer1` (officer), as in the README. Docker Desktop must be running.
2. On the Documents page, check there are 4 documents, all `ready`, with 146, 180, 115 and 16 chunks.
3. Open in tabs: the app signed in as `tola`; a private window signed in as `officer1`; `docs\architecture.png` (zoomed so the text is readable); the LangSmith EU project; `evidence\42-q12-poor-result-trace.txt`; `docs\evaluation.md`; the AWS console (EC2 security group, CloudWatch log group, DynamoDB table).
4. Have ready in File Explorer: `tests\photos\`, `tests\docs\policy-rhp8-v2.docx` and `kb\Riverside Homes — Responsive Repairs and Hazards Policy.docx`.
5. Close unrelated tabs and hide the bookmarks bar (Ctrl+Shift+B). Keep account numbers and IP addresses off screen where you can.

The triage cases below were tested with report dates in November (Phase 1). Recorded in December, Phase 2 is in force: the priorities should be the same, but deadlines and wording can differ. Do one practice run of the three reports and read what is on the screen before you describe it.

## 1. Introduction (0:00 to 1:15)

**On the sign-in page (0:00 to 0:25):**
> I'm Tola Fadahunsi, and this is my final project for the GDE AI Engineering course, a continuation of Project 2: the **Repair Triage Assistant**. It's a staff tool for a social landlord's repairs officers. A tenant reports a problem; the app works out how urgent it is and the legal deadline, with sources, and a person decides. The landlord, Riverside Homes, is fictional; the law, Awaab's Law, is real.

**On the architecture diagram (0:25 to 1:15):**
> - One **EC2** instance runs a Flask app in Docker. The security group only lets in my IP address, and each user signs in with their own account.
> - A report goes through a **LangGraph** workflow. **The model reads and explains; code decides** the priority and deadlines.
> - Documents go through **my own ingestion pipeline** into **S3 Vectors**. A search is filtered by the Awaab's Law phase in force, then **reranked** by Claude Haiku.
> - Claude Haiku 4.5 runs on Bedrock through the **EU profile**; traces go to **LangSmith's EU region** with identifiers masked.
> - Cases are in DynamoDB, photos in S3, keys in SSM. It is all CloudFormation with deploy and teardown scripts.

## 2. Triage: success and review (1:15 to 3:00)

| Time | Do | Say |
|---|---|---|
| 1:15 to 2:15 | **Success.** RH-20117, "Light switch in the hallway is hanging off the wall and I can see the wires.", `wiring-exposed.png`. Expect P1 | P1 and the make-safe deadline come from the rules, not the model. The photo finding. Open one source to show the passage. "How this was produced": model calls and cost, about 3 US cents |
| 2:15 to 2:45 | **Review case.** RH-10482, "Black mould spreading across my son's bedroom wall, it came back after you treated it in the summer.", `cat.png`. Expect P2, needs review | The photo doesn't show the problem, so a person is asked to look. A photo can raise a priority, never lower it |
| 2:45 to 3:00 | Review queue. Approve the first case | A person makes the decision; name and time are recorded |

## 3. Assistant and a document update, R2, R3 and R6 (3:00 to 5:15)

| Time | Do | Say |
|---|---|---|
| 3:00 to 3:35 | Assistant, new question: "What priority is a contained leak under a sink?" Then: "What if the water is dripping near a plug socket?" Open Sources | The follow-up is rewritten into a standalone question ("Searched as"). P3 becomes P1, with the sections cited |
| 3:35 to 3:55 | **New thread:** "What priority is a contained leak dripping into a bucket, and how quickly must it be fixed?" | Expect P3, **5 working days** |
| 3:55 to 4:35 | Documents, the repairs policy. Show labels and history. **Replace** with `policy-rhp8-v2.docx` and wait for `ready` | Text is extracted from PDF or Word, labelled from fixed lists, chunked and embedded; my label corrections are kept. Only changed chunks are embedded: in the evaluation, 3 the first time and none after that, from the cache |
| 4:35 to 4:55 | Back to the **same thread**, ask the same question again | Now **3 working days**. The current document beats what was said earlier in the conversation |
| 4:55 to 5:15 | Copy the thread's address into the `officer1` window. Then show Preferences | Another user gets "not found". Preferences are per user, and memory can be cleared |

**Restore the policy now (pause the recording):** on the same document page, Replace with the original policy file from `kb\`, wait for `ready`, and ask the question in a new thread: it must say **5 working days** again. The deployed app and your local runs share one vector index, so leaving the test version in would change later results.

## 4. Observability, R4 and R1 (5:15 to 6:25)

| Time | Show | Say |
|---|---|---|
| 5:15 to 5:55 | LangSmith: the trace of the first triage. The steps, a search with its rerank scores, `tool:get_property_history`, the metadata with prompt versions, tokens and cost | Every step, model call and tool call is traced. Identifiers such as the property reference are masked; the report text itself is sent. The reranker keeps the best 4 of 20 passages, and falls back to search order if it fails |
| 5:55 to 6:25 | `evidence\42-q12-poor-result-trace.txt` | One poor result, explained from its trace: an example letter was 6th by vector search, and the reranker lifted it to 2nd because it repeats the question's wording |

## 5. Evaluation and operations (6:25 to 7:40)

| Time | Show | Say |
|---|---|---|
| 6:25 to 7:10 | `docs\evaluation.md`, the results table | 31 cases, predictions written first. On the same 23 turns: baseline 17, improved 22. With only rerank switched off, 21: rerank gains one answer and costs about 3.5 times as much per answer. The triage cases pass 34 out of 34 |
| 7:10 to 7:25 | The same file, known limitations | One honest limit: priorities and deadlines come from code, but a summary can still misstate which rule applies, so a person reviews it |
| 7:25 to 7:40 | CloudWatch `case_created` lines, the DynamoDB item, the security group | Deployed by script with a least-privilege role, and removed by the teardown script |

If you run long, drop Preferences, then the approval, then the AWS console (say the line over the architecture diagram instead).

## After recording

1. Check the policy was restored (4 documents, policy answer 5 working days).
2. Save a screenshot of the LangSmith trace showing `tool:get_property_history` and the prompt versions as `evidence\60-trace-prompt-versions.png`.
3. Tear down: `.\infra\teardown-app.ps1 -AwsProfile personal`, and save the output under the next free number in `evidence\`.
4. Watch the video once for anything private on screen.

**Cost of one recording:** about 2 reports and 4 or 5 assistant answers, plus relabelling the replaced policy: well under $0.50 in model calls. Hosting is about $0.72 a day while deployed.

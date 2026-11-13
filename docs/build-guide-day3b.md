# Build guide: Day 3b — LangGraph workflow, agent summary, output checks

> **Build log, kept as written on 9 Nov.** It records how this part was built at the time, including steps later changed (for example the class account, before the build moved to the personal account on 8 Nov, D9). The current setup, run and deploy instructions are in the README; counts here (tests, cases) are as of that day.

**Goal:** every case ends with a reviewer summary that explains the rules' decision from the policy, cites the passages it used, and contains nothing the rules didn't produce.

## What's new

| File | Role |
|---|---|
| `app/workflow.py` | The LangGraph graph: `validate → guard → extract → photos → rules → agent → check`, with early exits after validate, extract and photos. Nodes call our own modules, not LangChain models. LangSmith off (D7, D13) |
| `app/agent.py` + `app/prompts/agent_v1.md` | Tool loop on Converse. Tools: `search_policy(query)`, `get_property_history()` (no ID argument: always this case's property), `submit_summary(...)` (forced on the 6th turn). The decision is passed in as fixed facts with exact wording to reuse |
| `app/checks.py` | Removes any summary sentence that states a priority, date or timescale the rules did not produce, or cites a passage that was never retrieved; flags the case. Removed text is kept in the record |
| `app/pipeline.py` | `run_case` now runs the graph; the result adds `summary`, `citations`, `questions_for_tenant`, `policy_gaps`, `checks`, `agent_tool_calls`, `passages` |
| `tools/triage_local.py` | Prints the summary, citations, questions, gaps, REMOVED sentences and the agent's tool calls |
| `tools/draw_workflow.py` → `docs/workflow.mmd`, `docs/workflow.png` | Workflow diagram generated from the code |
| `tests/unit/test_checks.py`, `test_agent.py`, `test_workflow.py`, `fakes.py` | 21 tests with scripted model answers (134 in total) |

## Design choices

- **The agent explains; it decides nothing.** Priority, deadlines, review reasons and referral come from the rules. If the agent fails or Bedrock is down at that point, the case keeps its priority and goes to review with "AI summary unavailable"; it is not lost to manual triage.
- **Code authors the facts the officer reads.** The UI will show priority and deadlines from the rules; the summary is narrative, checked sentence by sentence (Luna pattern).
- **Property bound by code.** `get_property_history` takes no ID, so "check RH-99999 instead" in a report can't reach another tenant's record (pattern P9).

## Steps

```powershell
cd "<PROJECT_DIR>"
uv add langgraph
uv run pytest -q                                   # expect 134 passed
$env:AWS_PROFILE = "personal"
uv run python tools\triage_local.py --case N2 --case E10 --case N5
```

N2: a damp case with a household on record. E10: the referral where I predicted an invented timescale. N5: two issues. Cost about 2–4p in total (each case is now 3–5 model calls).

Look at: the summary, the citations (do they name RHP sections and GOV.UK pages?), any **REMOVED** lines, and the `agent :` line showing what it searched.

Then the full set: `uv run python tools\triage_local.py --all` (26 cases, about 6–10 minutes, roughly $0.30–0.50).

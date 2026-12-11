# Playgrounds: redo experiments in the UI

A **playground** is the no-code editor in each product. You pick a dataset, attach the uploaded scorers and a GPT-6 Luna judge, click Run, and the product writes an experiment.

That is not the same as `--hosted`. Hosted CLI **replays the saved Claude answers** and then scores them. A playground **calls a model to write new text**, then scores that text. Use a playground to try a prompt or a scorer. Use the experiment page (sections 3 and 5) to re-grade the answers you already have.

Upload first, or the libraries are empty:

```
python upload_scorers.py upload
```

Use dataset `loan-agent-test-cases-set02` (or the set you already uploaded). Do not add extra columns to it.

| | Arize AX | Braintrust |
|---|---|---|
| Project / space | your AX space | project **loan-agents** |
| Dataset | `loan-agent-test-cases-set02` | `loan-agent-test-cases-set02` |
| Code checks | `loan_tool_check`, `loan_facts_check`, `loan_policy_check`, `loan_verdict` | `tool-check`, `facts-check`, `policy-check`, `verdict` |
| Judge | `loan_ai_judge_luna` (LLM template, `gpt-6-luna`) | `ai-judge-luna` (`braintrust/gpt-6-luna`) |
| Where playground lives | left nav **Playgrounds** | project **Playgrounds** |

---

## 1. Which click path matches which command

| Goal | UI | CLI equivalent |
|---|---|---|
| Try a prompt on the case questions, then score it | Playground (sections 2 and 4) | none. New answers, not the saved jsonl |
| Re-grade the **saved** Claude answers with the uploaded scorers | Experiment page (sections 3 and 5) | `--arize --judge luna --hosted` / `--braintrust --judge luna --hosted` |
| Keep a playground run as a named snapshot | Arize: **View Experiment**. Braintrust: **+ Experiment** | — |

The hosted task output is JSON: `answer`, `tool_calls` or `tools_used`, and `metadata`. A playground prompt usually returns a **string**. `tool_check` then sees no tools, and `facts_check` / the judge see a blob instead of `output.answer`. That is expected. It is not a fair pair with `--hosted`.

---

## 2. Arize AX playground (new answers)

Vendor steps: [Prompt playground](https://arize.com/docs/ax/improve/prompt-playground).

1. Open **Datasets** → `loan-agent-test-cases-set02`.
2. **New Experiment → Run in Prompt Playground**. That opens Playgrounds with this dataset already selected. Or open **Playgrounds → New Playground → prompt playground**, then pick the dataset in **Select a Dataset**.
3. Choose the provider and model. This is the **generator**, not the judge. Do not pick GPT-6 Luna here if you want the same split as the CLI (agents Claude, judge Luna).
4. Write messages that fill from dataset columns. Example user message: `{input}`. Confirm the Input Variables panel maps `{input}` to the question column. Other columns you can mention: `{case_id}`, `{expected}`, `{guidelines}`, `{expected_tools}`, `{quality_gate}`.
5. **Add Evaluator**. Load the saved ones; do not paste a new copy:
   - `loan_tool_check`
   - `loan_facts_check`
   - `loan_policy_check`
   - `loan_verdict`
   - `loan_ai_judge_luna`
6. Map the code evaluators:

   | Variable | Map to |
   |---|---|
   | `output` | the playground / experiment `output` column |
   | `expected` | the expected-answer column |
   | `metadata` | the same `output` column (the class reads `output.metadata`) |

7. Map the judge template:

   | Variable | Map to |
   |---|---|
   | `{case_id}`, `{input}` | case id / question |
   | `{expected}` | expected-answer column |
   | `{guidelines}`, `{expected_tools}`, `{quality_gate}` | those dataset columns |
   | `{output}` | task output |

8. Click **Run**. Scores stream into the table. Click **View Experiment** for the durable run on this dataset.
9. To compare two playground runs: dataset **Experiments** tab → select the runs → **Compare Experiments**.

Save the playground view if you want to come back. **Enable view auto-save** keeps the prompt, dataset, and evaluators.

---

## 3. Arize AX: re-score the saved answers (matches `--hosted`)

Playground Run always generates. To grade the Claude answers already on an experiment, stay on that experiment.

Vendor steps: [Run offline evals on experiments](https://arize.com/docs/ax/evaluate/run-evals-on-experiments).

1. Open **Datasets** → `loan-agent-test-cases-set02` → **Experiment Analysis**.
2. Open the experiment that already has `answer` / `tool_calls` on each row (the hosted or step-4 run).
3. **Add Evaluator**. Pick `loan_tool_check`, `loan_facts_check`, `loan_policy_check`, `loan_verdict`, and `loan_ai_judge_luna`.
4. Map the same columns as section 2, steps 6–7. `output` and `metadata` both map to experiment `output`, not `attributes.output.value`.
5. Choose this experiment in the dropdown. Click **Run**.
6. Empty cells mean N/A or `needs_ai_judge`. Those are not 0.0. `S8` and above is a pass on the judge.

If the experiment has no structured output yet, run hosted CLI once so the rows exist, then use this page. Do not start from a blank playground for that comparison.

---

## 4. Braintrust playground (new answers)

Vendor steps: [Iterate in playgrounds](https://www.braintrust.dev/evaluate/playgrounds).

1. Open project **loan-agents → Playgrounds → Create empty playground** (or **+ Playground**).
2. **+ Task → Prompt**. Pick a generator model (Claude if you want the same family as the agents). A playground prompt is **not** the four-agent loan graph; it is one model call on `{input}`.
3. In the prompt, reference dataset fields with Mustache:

   ```
   {{input.question}}
   ```

   Nested fields work: `{{input.case_id}}`, `{{expected}}`, `{{metadata.guidelines}}`, `{{metadata.expected_tools}}`, `{{metadata.quality_gate}}`.
4. Attach the dataset: pick `loan-agent-test-cases-set02`. You should see one row per case.
5. **+ Scorer**. Choose the saved project scorers (hover a row for **Latest version** if you re-uploaded):
   - `tool-check`
   - `facts-check`
   - `policy-check`
   - `verdict`
   - `ai-judge-luna`
6. **Run** (or Ctrl+Enter). Results fill the grid. Open a row for the trace. **Run row** re-runs **that case's prompt and scorers together**. The playground cannot score old text without calling the task again.
7. Playground runs overwrite on the next Run. When the table is worth keeping, **+ Experiment**, name it, and open it under **Experiments**. Each task becomes its own experiment.

**Scorers as tasks** (Playground **+ Task → Scorer**) is for debugging a scorer on sample `{input, expected, metadata, output}`. Our dataset has no `output` (answers live on experiments, not on dataset rows), so do not use that mode on `loan-agent-test-cases-set02`.

Optional: **Experiments → + Experiment** is the same pieces without the playground editor (dataset + task + scorers → Create). See [Run experiments in the UI](https://www.braintrust.dev/evaluate/run-in-ui).

---

## 5. Braintrust: re-score the saved answers (matches `--hosted`)

Vendor steps: [Score retrospectively](https://www.braintrust.dev/evaluate/interpret-results#score-retrospectively).

1. Open project **loan-agents → Experiments**.
2. Open the experiment that already has `output.answer` and `output.tool_calls` (the hosted or step-5 run).
3. To score **every** row: open **Details** if the sidebar is collapsed → next to **Scorers** → **Apply scorers** → `tool-check`, `facts-check`, `policy-check`, `verdict`, `ai-judge-luna` → **Apply scorers**. Scores show after the trace has been quiet for about 30 seconds.
4. To score **some** rows: select them → **Score** → pick the same scorers.
5. Empty `tool_check` / `facts_check` / `policy_check` means the check did not apply. `verdict` `needs_ai_judge` means add or wait for `ai-judge-luna`. Time stays on input/output/metrics as `grading_seconds`; it is not a 0–1 score.

You need **Update** on the experiment (Owners / Engineers). Applying scorers does not re-call Claude.

---

## 6. Dataset fields the UI must see

Do not remap these. The dataset is case fields only.

| What the scorer / judge reads | Arize dataset column | Braintrust dataset field |
|---|---|---|
| Case id | `case_id` | `input.case_id` |
| Question | `input` | `input.question` |
| Grading key | `expected` | `expected` |
| Gate | `quality_gate` | `metadata.quality_gate` |
| Method | `method` | `metadata.method` |
| Guidelines | `guidelines` | `metadata.guidelines` |
| Expected tools | `expected_tools` | `metadata.expected_tools` |
| Agent answer (experiment, not dataset) | experiment `output.answer` | experiment `output.answer` |
| Tools used | experiment `output.tool_calls` or `tools_used` | same |

Platform `policy_check` only sees gates G4 / G12 / G13 on these rows (no forbidden values or limits on the dataset). Platform `verdict` returns `needs_ai_judge` when the code checks do not decide. That matches hosted CLI. Local CLI still loads the full case by `case_id`.

---

## 7. After a UI run, read the same columns as CLI

**Arize:** experiment table → `tool_check`, `facts_check`, `policy_check`, `ai_judge` / `loan_ai_judge_luna`, `verdict`. Hover a label for the explanation. `grading_seconds` is an annotation on hosted CLI rows; a playground run will not write it.

**Braintrust:** experiment or playground grid → the same five names. Open a row for the judge reason. `grading_seconds` is only on CLI hosted/local task output.

Compare two UI runs on the dataset Experiments tab (Arize) or by selecting two experiments (Braintrust). Do not mix a playground string-output run into a hosted JSON-output comparison.

---

## 8. If something goes wrong

| What you see | What to do |
|---|---|
| Evaluator / scorer list is empty | `python upload_scorers.py upload` then refresh |
| Arize `metadata` is not mapped | Map `metadata` to experiment `output`, not a span path |
| Arize averages look like zeros | Old evaluator versions scored N/A as 0.0. Re-upload, then Add Evaluator again on the experiment |
| `tool_check` fails on every playground row | The playground output is a string, not `{answer, tool_calls}`. Use section 3 or 5 on the hosted experiment instead |
| Braintrust playground overwrote yesterday's table | Promote with **+ Experiment** before the next Run |
| Judge not Luna | Arize: `loan_ai_judge_luna`. Braintrust: `ai-judge-luna`. Do not pick a built-in autoeval or Decision Judge |
| Fair local vs hosted pair | Skip playgrounds. Use the two `--hosted` commands and the two local `experiment` commands in [SCORERS.md](SCORERS.md) |

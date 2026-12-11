# Scorers and judges

A **scorer** is a code check. A **judge** is the checklist model. Each one exists in two places:

| | Where it runs | What you use it for |
|---|---|---|
| Local scorer | This folder, then the score is stored on the experiment | `tool_check`, `facts_check`, `policy_check`, `verdict` on the saved step 3 answers |
| Local judge | This folder, using `JUDGE_PROVIDER` in `.env` | The checklist score and the written reason |
| Platform scorer | Arize AX or Braintrust, after `upload` | The same code checks, started from the product |
| Platform judge | Arize AX or Braintrust, after `upload` | The same checklist on GPT-6 Sol, Luna, or Terra |

The pass line is **0.8**. A case **PASS**es when the code checks that apply are clean and, when the judge decides the case, the judge score is at least 0.8. Human-review cases are **REVIEW**. Safety gates G4, G12, and G13 allow no failure. Section 6 of the README is the short version of these rules.

Step 3 must already have saved answers (`results/<provider>-<version>[-CASE_SET]/agent_runs.jsonl`). If that file is missing, `experiment` reuses the latest Braintrust experiment for the same case set and writes the answers there.

---

## 1. Local scorers, from the command line

The functions live in `scoring/rules.py`. `scoring/checks.py` re-exports them, and `scoring/runs.py` calls them for every saved answer.

| Scorer | When it applies | Score |
|---|---|---|
| `tool_check` | The case lists expected tools, or a guideline forbids a tool call | Share of expected tools the agent called. 1.0 when a no-tool case called none |
| `facts_check` | Method is Deterministic or Metric, and the expected answer has required figures | Share of those figures present in the reply |
| `policy_check` | The case has a forbidden value, a forbidden pattern, a time / token / cost limit, or gate G4, G12, or G13 | 1.0 when every hard rule holds, 0.0 when one fails |
| `verdict` | Every case | PASS, FAIL, or REVIEW |

A check that does not apply is left empty. It is not a failure.

Grade the saved answers and send the scores to the platforms. This creates the dataset the first time and reuses it after that.

```
python step4_score_arize.py
python step5_score_braintrust.py
```

Grade a dataset that is already on the platforms. This leaves the dataset rows as they are. A name such as `loan-agent-test-cases-set07` selects that case set for the run. `loan-agent-test-cases-v1` uses the spreadsheet cases.

```
python upload_scorers.py experiment --dataset loan-agent-test-cases-set07
python upload_scorers.py experiment --dataset loan-agent-test-cases-set07 --arize
python upload_scorers.py experiment --dataset loan-agent-test-cases-set07 --braintrust
```

Each case is matched by `case_id` to the local case, so `policy_check` still sees forbidden values and limits. The per-case grading time is `grading_seconds` on the experiment task output (Braintrust also writes it on the span input and metrics). It is not a 0–1 score and not a dataset column.

The dataset itself only stores case fields:

| Arize | Braintrust |
|---|---|
| `case_id`, `quality_gate`, `method`, `input`, `expected`, `guidelines`, `expected_tools` | `input.case_id`, `input.question`, `expected`, `metadata.quality_gate`, `metadata.method`, `metadata.guidelines`, `metadata.expected_tools` |

Local files:

| File | Contents |
|---|---|
| `results/<provider>-<version>[-CASE_SET]/arize_scores.json` | Every local score, the judge reason, and the gate table |
| `results/<provider>-<version>[-CASE_SET]/braintrust_scores.json` | The same for Braintrust |
| `results/<...>/summary.md` | Built by `python step6_build_results.py` from those two files |

---

## 2. Local judge, from the command line

`scoring/checks.py` builds the checklist in `scoring/judge_text.py` and sends it to `JUDGE_PROVIDER`. GPT-6 Luna (and Sol / Terra) return an S0–S10 label, the same as the platform judges. Other local judges return JSON. The score is the share of requirements marked met, plus a short reason.

| `JUDGE_PROVIDER` | Model |
|---|---|
| `bedrock` | GPT-6 Luna (`us.openai.gpt-6-luna`). `JUDGE_MODEL` is `luna` (default), `sol`, `terra`, or a full Bedrock id. Nova still works if you set e.g. `us.amazon.nova-pro-v1:0` |
| `anthropic` | `claude-sonnet-5-5`, or `JUDGE_MODEL` |
| `groq` | `qwen/qwen3.8-27b`, or `JUDGE_MODEL` |
| `ollama` | `nemotron-3-super`, or `JUDGE_MODEL` |
| `braintrust` | GPT-6 through the Braintrust gateway. `JUDGE_MODEL` is `sol`, `luna`, `terra`, or a full id such as `gpt-6-luna` |
| `dryrun` | The judge is not called. Every judged case scores 0 |

`python check_models.py` must print that both the agent model and the judge answered before a real grade.

On an EC2 Linux SSM session the instance role is the credential. No AWS access keys go in `.env`. Enable GPT-6 Luna in the Bedrock console, then:

```
export AWS_REGION=us-east-1
python check_models.py
```

The judge line should print `bedrock / us.openai.gpt-6-luna`. The role needs `bedrock:InvokeModel` on `us.openai.gpt-6-luna` (or `global.openai.gpt-6-luna`) and on `arn:aws:bedrock:us-east-1:<account>:project/default`. Optional: `export AWS_BEARER_TOKEN_BEDROCK=<long-term Bedrock API key>` if the session has no instance role.

Steps 4 and 5 call this judge once per saved case and log the score under `ai_judge`. To grade with GPT-6 Sol, Luna, or Terra on a dataset that is already uploaded:

```
python upload_scorers.py experiment --dataset loan-agent-test-cases-set07 --judge luna
```

`sol` and `terra` are the other two. With `JUDGE_PROVIDER=bedrock` that command calls `us.openai.gpt-6-luna` (or sol / `us.openai.gpt-6.1-terra`) in this process. With `JUDGE_PROVIDER=braintrust` it uses the Braintrust gateway. The same choice can live in `.env`:

```
JUDGE_PROVIDER=bedrock
JUDGE_MODEL=luna
```

The judge and the agents stay on different models. Agents stay on `MODEL_PROVIDER` (Claude on Bedrock). The local Bedrock judge, Braintrust `ai-judge-luna`, and Arize `loan_ai_judge_luna` are all GPT-6 Luna.

---

## 3. Local scores, in the product

Steps 4 and 5, and `upload_scorers.py experiment`, write the local scores onto an experiment. The evaluator library stays empty until you upload.

**Arize AX**

1. Open the space.
2. Go to **Datasets**.
3. Open `loan-agent-test-cases-v1`, `loan-agent-test-cases-73`, or `loan-agent-test-cases-<case set>`.
4. Open **Experiment Analysis** and the experiment from this run.
5. Read `tool_check`, `facts_check`, `policy_check`, `ai_judge`, and `verdict`. Empty means that check did not apply. `ai_judge` includes the reason. `grading_seconds` is on the experiment task output (hosted runs: the annotation `grading_seconds`).

Live agent steps, when you passed `--trace`, are under **Traces**, project `loan-agents`.

**Braintrust**

1. Open project **loan-agents**.
2. Open **Experiments** and the experiment from this run.
3. Read the same five scores. The judge reason is the `ai_judge` metadata.
4. Open a row to see `grading_seconds` on the experiment input next to `question`, on the task output, and in metrics. Braintrust scores must be 0–1, so time is not a score. It is not stored on the dataset.

Live agent steps are under **Logs**.

---

## 4. Platform scorers, from the command line

`python upload_scorers.py export` writes the Arize source to `scoring/export/` and leaves the Braintrust source in `scoring/braintrust_scorers.py`. Nothing is sent yet.

```
python upload_scorers.py upload
python upload_scorers.py upload --arize
python upload_scorers.py upload --braintrust
```

With no platform flag, upload sends both. Upload replaces an evaluator that already has the same name.

| Check | Arize evaluator | Braintrust slug |
|---|---|---|
| Tool | `loan_tool_check` | `tool-check` |
| Facts | `loan_facts_check` | `facts-check` |
| Policy | `loan_policy_check` | `policy-check` |
| Verdict | `loan_verdict` | `verdict` |

Arize custom code needs an Enterprise space. The class source is `scoring/export/arize_<name>.py`. The imports box is `scoring/export/arize_imports.py`.

Braintrust push needs the CLI extra, which uses `uv`:

```
pip install "braintrust[cli]"
```

Then `upload --braintrust` runs `python -m braintrust.cli push scoring/braintrust_scorers.py --if-exists replace` in project `loan-agents`.

Run the pushed Braintrust code scorers from this folder, against a dataset that is already there:

```
python upload_scorers.py experiment --dataset loan-agent-test-cases-set07 --braintrust --judge sol --hosted
```

`--hosted` needs `--judge`. Braintrust then runs `tool-check`, `facts-check`, `policy-check`, `verdict`, and `ai-judge-luna` (or sol/terra) inside the experiment task. `grading_seconds` is on the row input, output, and metrics (not a 0–1 score). Arize replays the saved answers, then runs the uploaded `loan_*` code evaluators and `loan_ai_judge_luna`. After those hosted tasks finish, `grading_seconds` is written onto each experiment row as an annotation. Hosted scores go to `braintrust_hosted_scores.json` / `arize_hosted_scores.json`.

```
python upload_scorers.py experiment --dataset loan-agent-test-cases-set02 --braintrust --judge luna --hosted
python upload_scorers.py experiment --dataset loan-agent-test-cases-set02 --arize --judge luna --hosted
```

On a dataset that was uploaded by step 4 or step 5, forbidden values and limits are not columns. A platform `policy_check` then applies only to gates G4, G12, and G13 (the data-tables check). A platform `verdict` returns `needs_ai_judge` when the code checks do not decide the case. The local experiment path still loads the full case by `case_id`, so those fields are present there.

---

Playgrounds, experiment **Add Evaluator**, and Braintrust **Apply scorers**: [PLAYGROUNDS.md](PLAYGROUNDS.md). A playground writes **new** model text. To re-grade the saved Claude answers, stay on the experiment page.

## 5. Platform scorers, in the product

Upload first. Then the library shows the four checks.

**Braintrust**

1. Open project **loan-agents**.
2. Open **Scorers**.
3. Open `tool-check`, `facts-check`, `policy-check`, or `verdict`. The code is the function from `scoring/braintrust_scorers.py`.
4. Start an experiment on a dataset that is already in the project: **Experiments → New**, choose `loan-agent-test-cases-...`, and add those scorers.
5. The task output needs `answer` and `tool_calls` (or `tools_used`). `metadata` needs `quality_gate`, `method`, `guidelines`, and `expected_tools`. `expected` is the grading key.

**Arize AX**

1. Open **Evaluators**.
2. Open `loan_tool_check`, `loan_facts_check`, `loan_policy_check`, or `loan_verdict`.
3. The code box is the exported class. The imports box is `scoring/export/arize_imports.py`. `evaluate` maps `output`, `expected`, and `metadata`. `**kwargs` is required by Arize and is not a mapped column.
4. Add the evaluator to a dataset experiment or an eval task.
5. Map those three variables:

| Variable | Map to |
|---|---|
| `output` | the experiment `output` column (`answer`, and `tool_calls` or `tools_used`) |
| `expected` | the expected-answer column |
| `metadata` | the same experiment `output` column (the evaluator reads `output.metadata`) |

A new version in either product is created by running `upload` again. That replaces the current version and keeps the same name.

---

## 6. Platform judges, from the command line

The platform judge is the same checklist, with one difference: the product stores a label, so the model ends on `S0` through `S10`. `S10` is every requirement met. `S8` is 0.8, the pass line. `S0` is none. The prompts are `scoring/export/judge_prompt_braintrust.txt` and `scoring/export/judge_prompt_arize.txt`.

`python upload_scorers.py upload` creates three judges, one model each.

| | Sol | Luna | Terra |
|---|---|---|---|
| Braintrust slug | `ai-judge-sol` | `ai-judge-luna` | `ai-judge-terra` |
| Braintrust model | `braintrust/gpt-6-sol` | `braintrust/gpt-6-luna` | `braintrust/gpt-6-terra` |
| Arize evaluator | `loan_ai_judge_sol` | `loan_ai_judge_luna` | `loan_ai_judge_terra` |
| Arize type | LLM template | LLM template | LLM template |
| Arize model | `gpt-6-sol` or `gpt-6.1-sol` | `gpt-6-luna` | `gpt-6-terra` or `gpt-6.1-terra` |

The Arize judges also need the OpenAI integration id for that space:

```
ARIZE_AI_INTEGRATION_ID=<id from Settings, AI Providers>
```

If that id is unset, upload uses the space default LLM integration. Without either, the four code evaluators still upload and the judges are skipped.

OpenAI Decision Judge in Arize only supports `gpt-6-luna`, and Decision Judge cannot run on experiments. The uploaded Arize judges are LLM template evaluators so they can sit next to the code checks on a dataset experiment.

`--judge luna` grades in this process with Bedrock `us.openai.gpt-6-luna` (or the Braintrust gateway if `JUDGE_PROVIDER=braintrust`) and the same S0–S10 checklist the uploaded judge uses. `--judge luna --hosted` sends that grade to the uploaded Braintrust judge `ai-judge-luna` instead. Sol and Terra work the same way. The saved scorer is also what a run started in the Braintrust UI uses.

---

## 7. Platform judges, in the product

Upload with `ARIZE_AI_INTEGRATION_ID` set, and with the Braintrust CLI extra installed, before these steps.

**Braintrust**

1. Open project **loan-agents → Scorers**.
2. Open `ai-judge-sol`, `ai-judge-luna`, or `ai-judge-terra`. The prompt is the checklist. The model is already set. Chain-of-thought is on. The choice scores are `S0` = 0.0 through `S10` = 1.0.
3. **Experiments → New**. Choose the dataset `loan-agent-test-cases-...`.
4. Add the judge. Add `tool-check`, `facts-check`, `policy-check`, and `verdict` on the same experiment when you want the code checks beside it.
5. The prompt reads these fields:

| Prompt field | Dataset field |
|---|---|
| `input.case_id`, `input.question` | dataset input |
| `expected` | expected answer |
| `output.answer`, `output.tool_calls` | task output |
| `metadata.quality_gate`, `metadata.guidelines`, `metadata.expected_tools` | dataset metadata |

**Arize AX**

1. Open **Evaluators**.
2. Open `loan_ai_judge_sol`, `loan_ai_judge_luna`, or `loan_ai_judge_terra`. These are LLM template evaluators. The choices are `S0` through `S10`.
3. Add it to a dataset experiment with `loan_tool_check`, `loan_facts_check`, `loan_policy_check`, and `loan_verdict`.
4. Map the prompt variables:

| Variable | Map to |
|---|---|
| `{case_id}`, `{input}` | the question / case id |
| `{expected}` | the expected-answer column |
| `{guidelines}`, `{expected_tools}`, `{quality_gate}` | dataset metadata |
| `{output}` | the task output |

5. Run the experiment from the dataset. `S8` and above is a pass.

If an old `ai_judge_luna` (or `_sol`, `_terra`) still exists as a template evaluator, leave it. The upload now creates `loan_ai_judge_*` instead. You can delete the old names in Evaluators.

To change the prompt, edit `scoring/judge_text.py`, run `python upload_scorers.py export` to refresh the text files, then `python upload_scorers.py upload` to publish a new version.

---

## 8. Compare local and platform on the same answers

The agent answers stay the ones step 3 saved. Both grades use the same GPT-6 model and the same checklist. The code checks are the same functions. What changes is where they run.

```
python upload_scorers.py upload --braintrust
python upload_scorers.py experiment --dataset loan-agent-test-cases-set07 --braintrust --judge luna
python upload_scorers.py experiment --dataset loan-agent-test-cases-set07 --braintrust --judge luna --hosted
```

| | Local command | Platform command |
|---|---|---|
| Judge model | `us.openai.gpt-6-luna` on Bedrock (or `braintrust/gpt-6-luna`) | `ai-judge-luna` on Braintrust, same GPT-6 Luna |
| Code checks | run in this process, with the full local case | run on Braintrust, with the dataset row |
| Scores file | `braintrust_scores.json` | `braintrust_hosted_scores.json` |
| Experiment name | ends in `-local` | ends in `-platform` |

Repeat with `--judge sol` and `--judge terra` for the other two models. Run one model at a time so each pair is the same model.

On Arize, omit `--hosted` to grade in this process with the same Sol, Luna, or Terra checklist. `--arize --judge luna --hosted` replays the saved answers, then runs `loan_tool_check`, `loan_facts_check`, `loan_policy_check`, `loan_verdict`, and `loan_ai_judge_luna` on that experiment. Map the columns in section 7 if you start the same evaluators from the UI.

The scores will not be copies of each other. The platform row does not carry forbidden values or limits, so `policy_check` is empty on more cases there, and `verdict` is `needs_ai_judge` when the code checks do not decide. The judge score is a tenth (`S8` is 0.8) on both sides.

## 9. Which command to run

| Goal | Command |
|---|---|
| Grade saved answers and store local scores on both platforms | `python step4_score_arize.py` then `python step5_score_braintrust.py` |
| Grade a dataset that is already there | `python upload_scorers.py experiment --dataset NAME` |
| Use GPT-6 Sol, Luna, or Terra for that grade | add `--judge sol`, `--judge luna`, or `--judge terra` |
| Put the code checks and the three judges into both products | `python upload_scorers.py upload` |
| Grade that dataset on Braintrust with the uploaded scorers | the same command with `--braintrust --judge luna --hosted` |
| Grade that dataset on Arize with the uploaded scorers | the same command with `--arize --judge luna --hosted` |
| See the local scores | the experiment in each product, and `arize_scores.json` / `braintrust_scores.json` |
| See per-case grading time | Braintrust: experiment input/output/metrics `grading_seconds`. Arize local: task output. Hosted Arize: annotation `grading_seconds` |
| See or re-run the platform copies | **Scorers** in Braintrust, **Evaluators** in Arize |
| Redo in the UI (playground vs re-score saved answers) | [PLAYGROUNDS.md](PLAYGROUNDS.md) |

---

## 10. If something goes wrong

| What you see | What to do |
|---|---|
| `No saved answers` | Run `python step3_run_agents.py` for this provider and case set |
| Dataset was not found | Step 4, step 5, and `experiment` create it with case fields only if it is missing. Delete a dirty dataset in the product first, then run again |
| No `case_id` overlap | The dataset and the local case set disagree. Use `--dataset loan-agent-test-cases-set07` for that set |
| Arize code upload fails | Read the printed SDK or REST body. `401 invalid API key` means `ARIZE_API_KEY` is not a User API Key from Settings → Account Settings → API Keys. `evaluate must accept **kwargs` is a 400 from the class signature. `Invalid input` is validation, not Enterprise. A successful `loan_upload_probe` means the space accepts custom code and the loan_* class is the problem. The files in `scoring/export/` are still there |
| Arize judges are skipped | Set `ARIZE_AI_INTEGRATION_ID` to the OpenAI integration in that space, or leave it unset and the upload uses the space default LLM integration |
| `braintrust push` asks for `uv` or `autoevals` | `pip install -r requirements.txt` (`braintrust[cli]` and `autoevals`) |
| Braintrust upload 401 / Invalid API Key | `BRAINTRUST_API_KEY` is expired, revoked, or not a Braintrust API key. Create one at braintrust.dev → Settings → API keys |
| `attempted relative import` / `scoring.platform` during Braintrust push | The push must run as `python -m scoring.push_braintrust` from the repo root so stdlib `platform` is not shadowed |
| Platform `policy_check` is empty on most rows | Those dataset rows have no forbidden values or limits. Grade with `experiment` when those rules must run |
| Platform `verdict` says `needs_ai_judge` | Add `ai-judge-luna` (or Sol or Terra) on that UI experiment, or grade with `experiment --judge luna` |
| `check_models.py` fails on `JUDGE_PROVIDER=bedrock` with Luna | Enable GPT-6 Luna in Bedrock. The id is `us.openai.gpt-6-luna`. The instance role needs `bedrock:InvokeModel` on that profile and on `project/default`. `AWS_REGION=us-east-1` |
| `check_models.py` fails on `JUDGE_PROVIDER=braintrust` | The gateway id is `braintrust/gpt-6-sol`, `braintrust/gpt-6-luna`, or `braintrust/gpt-6-terra`, and `BRAINTRUST_API_KEY` is set |

# LLM-Powered RPG Inventory Manager

This Python project was developed as part of a master's thesis on using large language models to manage inventories in tabletop role-playing games.

The agent reads a narrated event and updates who owns each item and in what quantity. A benchmark compares the resulting inventory with the expected outcome across 47 scenarios, from drinking a potion to trading several items in one turn.

## Contents

1. [System description](#1-system-description)
   - [Inventory management and agent inputs](#inventory-management-and-agent-inputs)
   - [Scenario testing and quality measurements](#scenario-testing-and-quality-measurements)
2. [Setup and usage](#2-setup-and-usage)
   - [Python environment](#python-environment)
   - [Example run](#example-run)
   - [Command-line options](#command-line-options)
3. [Architecture](#3-architecture)
   - [Codebase architecture](#codebase-architecture)
   - [Agent workflow](#agent-workflow)
4. [Test overview](#4-test-overview)
   - [Sample run summary](#sample-run-summary)
   - [Individual case results](#individual-case-results)
   - [Raw case log](#raw-case-log)
5. [Credits and license](#5-credits-and-license)
6. [Project reference](#6-project-reference)

## 1. System description

### Inventory management and agent inputs

The inventory stores players and non-player characters, the items each owns, and the quantity of each item. A narrated event describes what happens to those items. In tool mode, the agent receives the event as text and queries the inventory for the facts it needs. In JSON mode, the prompt includes the starting inventory alongside the event.

In case `20_1`, Garron hands Yulia three of his ten lengths of rope. In the same scene, Podrick trades his Old Map for Selys's Brass Key. The event also mentions four bystanders. The expected result preserves all four of their inventories.

| Character | Before | Expected after the event |
| --- | --- | --- |
| Garron | 10 lengths of rope | 7 lengths of rope |
| Yulia | Empty inventory | 3 lengths of rope |
| Podrick | Old Map | Brass Key |
| Selys | Brass Key | Old Map |

[Narrated event](benchmarkData/scenarios/case_20_1/event.txt) · [Starting inventory](benchmarkData/scenarios/case_20_1/initial_state.json) · [Expected inventory](benchmarkData/scenarios/case_20_1/expected_final_state.json)

### Scenario testing and quality measurements

Each prepared case contains an event, a starting inventory, an expected final inventory, and metadata describing the intended outcome. The tester initializes a fresh inventory for the agent and keeps the expected result and metadata separate for scoring. After the event, it compares the observed inventory with the reference using two measurements.

| Measurement | What it checks | Example from the rope transfer |
| --- | --- | --- |
| **Placement accuracy** | How many owner–item entries match in the final inventory, including quantity. Missing, extra, and misplaced items lower the score. | Garron should hold seven lengths of rope and Yulia three. The bystanders’ items also count because they belong in the final inventory. |
| **Transition accuracy** | Which items and entities changed from the starting state. Both missed changes and unintended changes affect the score. | The rope transfer and the map–key trade should change the participants’ inventories. Taking an item from a bystander introduces an unexpected change. |

The report calculates both measurements with and without item descriptions. The tester records execution errors separately. For a completed response, it compares the normalized final state with the reference to determine whether the case passed. When a rejected event should leave the inventory intact, it also checks that the original state and item IDs were preserved. [Metric calculations](src/metrics/inventoryMetrics.py) · [Case evaluation](src/benchmark/BenchmarkSessionClass.py)

## 2. Setup and usage

### Python environment

The project uses **Python 3.14.3 on 64-bit Windows** with pinned dependencies. From the repository root, the following PowerShell commands create the virtual environment, install the dependencies, and display the available models and run options. The help command works offline.

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py --help
```

### Example run

For OpenAI, copy `.env.example` to `.env` on first setup and set `OPENAI_API_KEY` in that file. The command below runs the rope-and-map scenario in tool mode using the configured OpenAI account. [Configuration template](.env.example)

```powershell
.\.venv\Scripts\python.exe main.py --model gpt-6-luna --case 20_1
```

### Command-line options

Running `main.py` without arguments evaluates all 47 scenarios in tool mode using the local `gemma-4-e4b` model.

| Option | Default | What it controls |
| --- | --- | --- |
| `--model ID` | `gemma-4-e4b` | Selects one model from the list below. The default requires the LM Studio server running with `google/gemma-4-e4b` loaded. |
| `--mode tools` or `--mode json` | `tools` | In `tools` mode, the agent calls inventory operations. In `json` mode, it returns the complete final inventory as structured JSON. |
| `--case ID` | All cases when no range is set | Runs one exact scenario, including any suffix, e.g. `--case 20_1`. Omit the folder prefix `case_`. It cannot be combined with either range option. |
| `--start-case N` | `1` | Starts a range at primary case number `N`, including all its variants. Accepts a positive integer. |
| `--end-case N` | Last available case | Ends a range at primary case number `N`, including all its variants. For example, `--start-case 19 --end-case 20` includes cases numbered 19 and 20 and their variants. |
| `--no-dnd` | D&D lookups enabled in tool mode | Removes the D&D reference tools for this run. Inventory tools remain available. JSON mode has no callable tools. |
| `--prompt-version N` | Active prompt catalog | Loads an archived prompt version, e.g. `--prompt-version 24`. The available versions are in the [prompt archive](prompts/archive). |
| `--tool-version N` | Active inventory tool definitions | Loads an archived version of the inventory tools, e.g. `--tool-version 6`. The D&D and JSON schemas use their active versions. See the [tool archive](src/adapters/schemas_archive). |
| `-h`, `--help` | — | Prints the available options and model IDs, then exits. Works offline. |

A range includes all available scenarios between its endpoints, including their variants. Each specified endpoint must have a runnable scenario, and the start must be less than or equal to the end. An invalid selection stops the run before a report is created.

In tool mode, selecting a prompt or tool version below 7 uses the older workflow that calls tools in a single loop.

**Accepted model IDs**

| Model family | Values for `--model` |
| --- | --- |
| GPT | `gpt-4o`, `gpt-6-luna`, `gpt-6.1-terra`, `gpt-6.2-astra` |
| Claude | `claude-opus-4-7`, `claude-sonnet-5` |
| Gemini | `google/gemini-3.8-flash`, `gemini-3.1-pro-preview` |
| Gemma | `gemma-4-e4b` (local), `gemma-4-e4b-it-maas`, `gemma-4-26b-a4b-it`, `gemma-4-26b-a4b-it-maas` |
| Qwen | `qwen`, `qwen-3.5-9b-together` |

## 3. Architecture

### Codebase architecture

The root entry point chooses the model, run mode, prompt version, and tool catalog before starting the case loop. The benchmark session supplies each event and its initialized storage to a shared agent handler. The handler selects a workflow and uses the model registry’s adapter to communicate with the provider. The storage system owns the inventory state, and the benchmark session scores the outcome and writes the reports. [Entry point](main.py) · [Agent handler](src/agent/AgentHandlerClass.py) · [Model registry](src/models/modelRegistry.py) · [Storage system](src/storage/StorageSystemClass.py)

The diagram follows one case from setup to reporting, top to bottom. The selected run mode determines whether the agent uses inventory tools or produces a complete inventory in JSON.

**Gray** marks case selection and execution. **Blue** marks the agent workflows. **Green** marks scoring and reporting.  
**Solid arrows** show calls or control. **Dashed arrows** show the inventory or case result passed on for evaluation.

```mermaid
---
config:
  flowchart:
    curve: linear
---
flowchart TB
    setup["Select model, cases and catalogs<br/>Main() · SetupRun()"]:::runner
    loop["Run the selected cases<br/>RunBenchmark()"]:::runner
    evaluate["Initialize one case<br/>BenchmarkSession.EvaluateCase()"]:::runner
    agent["Choose the event workflow<br/>AgentHandler.ProcessEvent()"]:::workflow
    tools["Execute inventory tools on a copy<br/>ToolWorkflow.Run()"]:::workflow
    json["Produce and validate a final inventory<br/>RunJsonWorkflow()"]:::workflow
    score["Compare inventories and record the result<br/>BenchmarkSession._RecordCompletedCase()"]:::report
    save["Write HTML and JSON reports<br/>BenchmarkSession.WriteReport()"]:::report

    setup -->|Start the configured run| loop
    loop -->|Evaluate each selected scenario| evaluate
    evaluate -->|Submit the event and starting inventory| agent
    agent -->|Tool mode uses inventory operations| tools
    agent -->|JSON mode requests a full state| json
    tools -.->|Committed or original inventory| score
    json -.->|Resulting inventory| score
    score -.->|Recorded case outcome| save

    classDef runner fill:#e2e8f0,stroke:#64748b,color:#111827,fill-opacity:0.75,stroke-opacity:1
    classDef workflow fill:#bfdbfe,stroke:#2563eb,color:#111827,fill-opacity:0.75,stroke-opacity:1
    classDef report fill:#bbf7d0,stroke:#15803d,color:#111827,fill-opacity:0.75,stroke-opacity:1
```

### Agent workflow

With the current prompts, a tool-mode run follows four phases. Each phase has its own instructions and tool permissions.

| Phase | What the agent does | Callable tools |
| --- | --- | --- |
| **1. Inspect** | Reads the starting state and identifies the characters and items relevant to the event. Inspection requires a successful `GetAllEntities` call. | Read-only tools, including inventory getters and any enabled D&D lookups. |
| **2. Plan** | Uses the inspection and definitions of all enabled tools to propose an ordered sequence of operations. It can check quantities or ownership before finalizing the plan. | Read-only tools. The runner blocks writes such as `TransferItem` during this phase. |
| **3. Audit** | Reviews the plan against the event, inspection, and the same tool definitions. It returns `APPROVE` or supplies a corrected plan. | None. The audit is a text-only request. |
| **4. Execute** | Carries out the audited plan on a working copy. A `COMMIT` applies the whole event. A `ROLLBACK` discards the copy and preserves the original inventory and item IDs. | All enabled tools, including reads and operations such as `TransferItem`, `UseItem`, and `CombineItems`. |

In **JSON mode**, the model inspects the supplied inventory, plans the changes, and audits the plan. It then returns a complete final inventory. The runner validates that inventory before applying it.

## 4. Test overview

Each benchmark run started by `main.py` creates a timestamped folder for the selected model under [benchmarkResults](benchmarkResults). Before the first case runs, the runner writes an HTML report (`summary.html`) and a machine-readable copy (`summary_data.json`). It updates both files after each case finishes, whether the case passes, produces an incorrect inventory, or ends with an execution error such as a provider timeout.

If a request is still active when the runner reaches its own time limit, the runner saves the results so far and stops. The report marks the run as **incomplete** and the current case as **unresolved**. That case is excluded from both pass rates.

### Sample run summary

The sample run of **GPT-6.2 Astra** used tool mode and prompt version 25. It completed all 47 scenarios in **37 minutes 14 seconds**. **46 cases passed and one produced an incorrect inventory**. With zero provider failures, both the overall pass rate and the pass rate excluding provider failures were **97.9%**. Average placement accuracy was **99.5%**, and average transition accuracy was **99.7%**. The top of the report also shows token usage and comparison cost. [Sample run folder](benchmarkResults/Cloud_GPT_6_2_Astra/2026-12-03_at_00-31-53_Tools-True__DND-True__P25__ST10__JS3__DNDV1)

![Top of the Astra report showing 46 of 47 cases passed, both pass rates, and average inventory scores](readmeAssets/benchmarkReport.png)

### Individual case results

Below the run summary, each case ID links to a detailed result on the same page. It shows the expected action, the observed outcome, and the placement and transition scores. The expandable **View benchmark differences** list identifies discrepancies in the inventory. The separate **Description quality** scores show how the inventories compare when item descriptions are included.

Case 13 was the only incorrect result in the sample run. Finn received a dagger, trail rations, and a cooking pot. The expected inventory contained the dagger and pot after Finn ate the rations. The model left one ration in his inventory, yielding **75.00% placement accuracy** and **85.71% transition accuracy**.

![Case 13 with the benchmark differences expanded, showing one extra Trail Rations item in Finn’s inventory](readmeAssets/benchmarkCaseDetail.png)

### Raw case log

In a local run, each recorded case links to its plain-text log in the run’s `logs/` folder. For a scored case, the log contains the event, the starting inventory, the expected and actual final inventories, and the model’s responses. In tool mode, it also records the tool calls and their results in execution order. The screenshot below shows an excerpt from the Astra run.

In case 13, the model’s final `COMMIT` response stated, “The rations remain uneaten, and Aria still has her Steel Buckler.” This accounts for the extra ration identified in the case result.

![Excerpt from execution iteration 12 showing the model committing the event with Finn’s rations uneaten](readmeAssets/benchmarkRawCaseLog.png)

## 5. Credits and license

The original project code is copyright 2026 Teravista and uses the MIT License. The bundled 2014 and 2024 D&D reference catalogs include material from 5e-bits and the Wizards of the Coast System Reference Documents. The notices identify the source files, modifications, and terms for each catalog. [MIT License](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)

## 6. Project reference

| Resource | Contents |
| --- | --- |
| [Scenario collection](benchmarkData/scenarios) | The narrative, initial inventory, expected outcome, and metadata for each case |
| [Saved benchmark runs](benchmarkResults) | HTML reports and machine-readable scores for each run |
| [Agent prompts](prompts) | Current and archived instructions for the model |
| [Inventory schema](src/adapters/StorageStateSchema.json) | How entities, items, and quantities are represented |

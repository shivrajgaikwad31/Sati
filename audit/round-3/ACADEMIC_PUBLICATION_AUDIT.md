# Dissertation-to-journal capability: audit and proposal

Status: **approved 2026-12-05 (all four decisions) and implemented.**
Date: 2026-12-05. Branch: `round-3-autonomy`, working tree including the uncommitted
`academic-researcher` and `manuscript-reviewer` roles.

**Benchmark result (2026-12-05, `sati compare --academic --repeats 3`, Sonnet agents,
Opus judge, `audit/round-3/compare_academic_v2/`):**

| Agent | Wins | Score spec / gen | Tokens x | Seeded-defect recall spec / gen | Keep rule |
|---|---|---|---|---|---|
| academic-researcher | 2/3 | 3.89 / 3.78 | 1.00 | n/a | pass (narrow) |
| manuscript-editor | 1/3 | 4.33 / 3.78 | 1.01 | faithful rewrite 3/3 both sides | pass (narrow) |
| citation-verifier | 0/3 | 3.33 / 4.33 | 1.76 | 1.00 / 1.00 | **fail: cut** |
| manuscript-reviewer | 3/3 | 4.00 / 3.11 | 1.15 | 0.92 / 0.75 | pass |

* **`citation-verifier` was cut** (205 agents). A generic assistant with the same web
  tools found the same four citation defects every time, scored higher and used 0.57x
  the tokens. Its triggers and duties moved to `academic-researcher`, which already has
  the web, so no agent gained web access. This matches the audit's starting point: a
  specialist earns its place only by measured value.
* The reviewer's concision instruction (added after run 1, where it lost on length)
  turned a loss into 3/3 wins. Only the specialist reviewers caught the wrong page
  numbers in two of three runs.
* The researcher's and editor's margins are small for three runs each; they are kept by
  the rule, not by a clear difference.
* **A shared weakness:** in 9 of 12 comparisons the judge flagged one side, specialist
  or generic, for wrongly claiming that t(210) does not fit a 164 vs 48 split (it does:
  212 - 2). Both kinds of agent make unchecked arithmetic claims, and the reviewer's
  "recompute statistics" instruction did not prevent it. This is the next thing to fix
  before relying on any academic agent's statistical judgement.
* Run 1 (`compare_academic/`, one run, before the benchmark fixes) is kept for
  reference only: its defect scores counted text quoted from the excerpt.

**Implementation notes (where the build differs from the proposal below):**

* `citation-verifier` was registered for the benchmark and then cut (see above).
* A denied `research_content_change` stops that editor run (resumable with
  `sati resume <id> --approve research_content_change`) rather than keeping only the
  unaffected sections. An approved one turns the provenance findings into medium
  (reported, not blocking).
* The change log lives in `manuscript/CHANGELOG.md`; a manuscript change without it is a
  blocking provenance finding. It is not copied into the run journal.
* Proofreading-only requests skip the peer reviewer, as proposed; the provenance check
  still runs on the editor's output.
* `sati compare --academic` gives the generic opponent web tools exactly when the
  specialist has them, and records seeded-defect recall and editor fidelity beside the
  judge's scores (`sati/academic_bench.py`). **The live benchmark has not been run yet**
  (it uses Claude plan sessions).

## 0. Summary

Sati does not mainly lack academic agents. It lacks an **academic pipeline**: every rule
around the agents (fallbacks, companions, quality gate, verifier, permissions, prompts,
file indexing, evidence checks) assumes the output is code. Tested with today's analyzer:

| Request | What Sati plans today | Problem |
|---|---|---|
| Proofread my dissertation chapter for grammar and academic tone | academic-researcher, **feature-implementer, unit-testing-agent, code-review-agent** | nobody edits prose; three code agents run |
| Convert my MSc dissertation into a journal paper | academic-researcher, manuscript-reviewer, **feature-implementer, unit-testing-agent, code-review-agent** | the "writer" is the feature implementer, held to the code-quality standard |
| Improve the literature review of my thesis… | academic-researcher, feature-implementer, unit-testing-agent, code-review-agent | same |
| Check the statistical analysis in my dissertation | academic-researcher | the statistics role (`data-scientist`) is not matched: "statistical" ≠ "statistics" |
| Which journal should I submit my research paper to? | **software-architect** ("explains the code base") | no match; question fallback is a code role |
| Peer review my manuscript before journal submission | manuscript-reviewer, **code-review-agent** ("review"), feature-implementer, unit-testing-agent | "peer review" also matches the code reviewer |
| Check my paper for plagiarism risks | **risk-management-agent** (matched "risks") | wrong role entirely |

Two further defects in the uncommitted work:

* `manuscript-reviewer` is a VERIFY agent not listed in `NON_CODE_ROLES`, so its system
  prompt carries the full code-quality standard ("new behaviour needs tests…").
  Confirmed with `agent_system_prompt`.
* `tests/test_orchestrator.py::test_cli_plan_and_run` still expects `"193 stay INACTIVE"`;
  with 204 agents it is 195. **The suite currently has 1 failure (442 passed).**

Agents also have **no web access** (`READ_ONLY_TOOLS = "Read,Grep,Glob"`), so journal
guidelines, journal legitimacy and DOIs cannot be verified at all today. And `.tex`,
`.bib` and `.txt` files are invisible to the context index (`context.TEXT_SUFFIXES`).

**Recommendation:** 15 candidate roles → **2 existing academic agents (enhanced) + 1 new
agent + 1 conditional agent**, plus reuse of `data-scientist` and the dissertation's
own field specialists. The bigger part of the work is an *academic plan policy* and a
*deterministic provenance check*, not more agents. Roster: 204 → 205 (206 if the
conditional agent earns its place in the benchmark).

---

## Deliverable 1: Existing agent audit

Agents considered: all 204. Only these have any bearing on the 15 capabilities;
the other ~190 are software-specific and stay out of scope.

| # | Required capability | Existing agent | Current assessment | Missing | Action |
|---|---|---|---|---|---|
| 1 | Research analysis (contribution, strengths, weaknesses) | `academic-researcher` (DISCOVERY, deep; uncommitted) | Remit covers gap and contribution | No explicit strengths/weaknesses or readiness verdict | **B – extend remit** |
| 2 | Literature review assessment | `academic-researcher` | Covered: related work, gap, "cite only verifiable sources" | No web tools, so recency and existence of sources cannot be checked | **B – add web tools** |
| 3 | Methodology evaluation | `academic-researcher` (design fit), `manuscript-reviewer` (soundness) | Covered between them | Nothing that needs its own agent | **A – fold in** |
| 4 | Statistical analysis review | `data-scientist` (ai, BUILD, deep) | Right expertise, wrong remit ("treat model calls as unreliable"), not matched by "statistical" | Remit for statistical review, synonym, read-only use | **B – remit + synonym** |
| 5 | Technical research verification | Field specialists already in the registry (`ml-engineer`, `nlp-engineer`, `computer-vision-engineer`, `data-scientist`, `software-architect`, …) | The keyword analyzer already picks them from the dissertation's topic | Nothing; a generic "technical research specialist" would duplicate them | **A – reuse by topic** |
| 6 | Journal selection / predatory check | `academic-researcher` | Not in remit; no web access | Shortlist with scope fit, indexing, APCs, legitimacy signals, all from fetched sources | **B – extend remit + web tools** |
| 7 | Author-guidelines analysis | `academic-researcher` (`documentation-researcher` reads vendor docs but its remit is libraries) | Not covered | Fetch and map the guidelines into a checklist the editor and reviewer use | **B – extend remit** |
| 8 | Dissertation → paper conversion | none (today the fallback is `feature-implementer`) | **Not covered**: no agent in a writing phase writes prose under research-integrity rules | Everything | **C – new agent** |
| 9 | Academic writing and editing | `technical-writer`, `documentation-agent` (partial) | Remits say "verify every claim against the code", "change only documentation files"; RELEASE phase | Scholarly tone, preserve meaning, change log | **C – same new agent as 8** |
| 10 | Citation and reference verification | `manuscript-reviewer` (partial) | Reviewer judges, does not check 40 references one by one; no web access | Per-reference metadata check, in-text ↔ list consistency | **Deterministic check + C (conditional)** |
| 11 | Academic integrity (plagiarism, paraphrase, unsupported claims) | `manuscript-reviewer` (partial), `risk-management-agent` (mis-selected) | No similarity tool exists in Sati; an LLM cannot run a real plagiarism check | Flag close paraphrase and uncited claims; recommend iThenticate/Turnitin to the human | **B – reviewer remit + provenance check** |
| 12 | Reproducibility | `manuscript-reviewer`; `ml-engineer` / `mlops-agent` for ML work | Partial | A reproducibility checklist in the reviewer's remit | **B – extend remit** |
| 13 | Independent peer review | `manuscript-reviewer` (VERIFY, deep) | Well specified | Prompt wrongly carries the code standard | **A – fix NON_CODE_ROLES** |
| 14 | Technical manuscript review | `manuscript-reviewer` + field specialist (row 5) | Covered | — | **A** |
| 15 | Submission compliance | `manuscript-reviewer` | "compliance with the author guidelines" is in the remit | Needs the guideline checklist from row 7; declarations (AI use, data, ethics, COI) | **B – extend remit** |

Why not combine further: rows 1–7 need *reading and judging* (read-only, deep);
rows 8–9 need *writing* (edit rights, a different failure mode); rows 13–15 need an
*independent* judge that did not write the text. Those three are the natural minimum.
Merging the writer and the reviewer would remove the independent check.

---

## Deliverable 2: New agent recommendations

### 2.1 `manuscript-editor` (new, required)

| Field | Specification |
|---|---|
| Purpose | The only academic agent that writes: turns dissertation material into a journal manuscript and edits academic prose. |
| Gap | No agent with edit rights is bound by research-integrity rules. Today `feature-implementer` writes the paper under the code-quality standard. `technical-writer` grounds every claim in source code and runs in RELEASE. |
| Responsibilities | Restructure to the target journal's format (IMRaD or as the guidelines say); cut dissertation-only material (extended background, acknowledgements, chapter signposting); tighten language; integrate the literature-review improvements from DISCOVERY; keep every finding, number and citation as in the source; produce a change log. |
| Expertise | Scholarly writing, journal structure, concision, field terminology. |
| Inputs | Source chapters (read-only, protected), `academic-researcher` handover (contribution, gap, guideline checklist, target journal as a recorded decision), word limit. |
| Output | New files under `manuscript/` (never the source files); `manuscript/CHANGELOG.md` listing each section: what changed, why, source location; `sensitive_actions: research_content_change` for any change to a finding, method, number or conclusion. |
| Dependencies | `academic-researcher` (DISCOVERY) when structure or literature work is in scope; none for proofreading. |
| Stage | BUILD. |
| Tier | STANDARD (Sonnet); escalates to Opus on retry by the existing router. |
| Token budget | Per section: ~15–30k input (that section + handover + checklist), ~6–12k output. Full conversion runs section by section, not as one 80k-token call. |
| Validation | Provenance check (Deliverable 5, step 12; deterministic) must find no new numbers or citations; `manuscript-reviewer` judges the academic gate criteria; Master confirms source files are unchanged. |
| Failure/retry | Existing policy: one retry, router escalates tier. A provenance failure goes to a fix round with the flagged items listed. A denied `research_content_change` leaves that section as in the source, noted in the change log. |

### 2.2 `citation-verifier` (new, **conditional**: kept only if the benchmark shows value)

| Field | Specification |
|---|---|
| Purpose | Check each reference exists and its metadata (authors, year, title, venue, DOI) is correct, against fetched sources (doi.org, Crossref, publisher page). |
| Gap | Fabricated or wrong references are the highest-risk failure in this workflow. The reviewer judges the paper as a whole and has no reason to fetch 40 DOIs; giving web tools only to a narrow agent limits where fetched content enters. |
| Why conditional | The deterministic check already catches in-text ↔ list mismatches and new citations. If `manuscript-reviewer` with web tools finds the same wrong references, this agent is cut. |
| Responsibilities | Per reference: verified / mismatch (with the correct value and the URL it came from) / not found. Never "correct" a reference to something unfetched. Never add a reference. |
| Inputs | Reference list and the deterministic check's report only, not the whole manuscript. |
| Output | `findings`: one per bad reference, severity high for not found / wrong DOI, medium for metadata mismatch. |
| Stage | VERIFY, before `manuscript-reviewer` (which runs last as the verifier). |
| Tier | LIGHT for lookup; STANDARD if mismatches need judgement. Essential (never downgraded below its tier). |
| Token budget | ~5–10k input, ~3k output; 20 turns; batches of ~15 references per run. |
| Validation | Every "verified" must cite a URL fetched in that session; the Master rejects verdicts without one. |
| Failure/retry | Fetch failures report "not checked", never "verified". |

### 2.3 Enhancements to existing agents (no new agents)

* **`academic-researcher`**: move to a new `academic` domain; remit adds research-quality
  verdict, journal shortlist (scope fit, indexing, open-access fees, AI-use policy,
  legitimacy signals: indexed in DOAJ/Scopus/WoS, publisher in COPE, no guaranteed-acceptance
  claims), and a guideline checklist (word limit, structure, reference style, declarations).
  Gains `WebSearch,WebFetch`; every journal fact must cite the URL it came from.
* **`manuscript-reviewer`**: move to `academic`; add to `NON_CODE_ROLES`; becomes the
  criteria verifier for academic plans; remit adds reproducibility checklist, declarations
  (AI use, data availability, ethics, conflicts) and "flag passages that read as close
  paraphrase of a named source". Marked essential.
* **`data-scientist`**: own remit for statistical review (tests fit the data, assumptions
  stated, effect sizes and CIs, multiple comparisons, conclusions within the evidence;
  never recompute or alter a reported number without the raw data). Synonym
  `statistical → statistics`.

---

## Deliverable 3: Agent architecture

The Master is unchanged in role. Journal choice is a human decision recorded with the
existing *project decisions* mechanism, which splits the work into two runs with no new
orchestration layer.

```mermaid
flowchart TD
    U[User request] --> M{Master Orchestrator<br/>intent + academic plan policy}

    subgraph R1["Run 1: assess (read-only, intent INVESTIGATE)"]
        D1[academic-researcher<br/>quality verdict, gap, journal shortlist<br/>WebSearch/WebFetch]
        D2[data-scientist<br/>statistics review<br/>only if results are in scope]
        D3[field specialist<br/>e.g. ml-engineer<br/>only if topic matches]
    end

    M -->|assess / journal selection| R1
    R1 --> H{{Human: choose journal,<br/>approve scope}}
    H -->|recorded decision<br/>target journal + guidelines URL| M

    subgraph R2["Run 2: convert (intent CHANGE)"]
        direction TB
        S1["DISCOVERY<br/>academic-researcher<br/>guideline checklist, literature work"]
        S2["BUILD<br/>manuscript-editor<br/>writes manuscript/ section by section<br/>+ CHANGELOG.md"]
        P["Provenance check (no model call)<br/>new numbers? new citations?<br/>source files untouched?"]
        G{{Approval gate<br/>research_content_change<br/>always asks}}
        S3a["VERIFY<br/>citation-verifier (conditional)"]
        S3b["VERIFY<br/>data-scientist / field specialist<br/>only if selected"]
        S4["VERIFY, last<br/>manuscript-reviewer<br/>academic gate criteria, recommendation"]
        S1 --> S2 --> P
        S2 -. sensitive action .-> G
        P -->|findings| FX[fix round<br/>manuscript-editor]
        FX --> P
        P --> S3a & S3b
        S3a & S3b --> S4
    end

    M -->|convert / rewrite| R2
    S4 --> OUT[Manuscript, change log,<br/>review report, declarations draft,<br/>open issues for the author]
    SRC[(Original dissertation<br/>protected, read-only)] -.-> S1 & S2 & P
```

---

## Deliverable 4: Agent selection logic

### 4.1 Rules

1. **Academic plan detection.** A plan is *academic* when it selects an agent in the
   `academic` domain and no build agent from a code domain. Field specialists
   (e.g. `ml-engineer`) may join, read-only, as reviewers.
2. **Academic companions replace code companions.** In an academic plan:
   * no `feature-implementer` fallback, no `unit-testing-agent`, no `code-review-agent`;
   * a change request with no writer gets `manuscript-editor` (the academic fallback);
   * `manuscript-editor` in the plan ⇒ `manuscript-reviewer` joins (every written change is reviewed),
     *except* pure proofreading (copy-edit verbs only), where the provenance check suffices;
   * question/investigate requests with no match fall back to `academic-researcher`, not `software-architect`.
3. **The verifier is per plan.** `code-review-agent` for code plans, `manuscript-reviewer`
   for academic plans; the planner runs whichever is selected last in VERIFY.
4. **Gate criteria are per plan.** Academic plans swap the three code-quality criteria for:
   * *Fidelity*: every finding, number, method and conclusion matches the source, or the change was approved and logged;
   * *Attribution*: every claim from the literature is cited; every citation is in the reference list and vice versa; no new reference unverified;
   * *Compliance*: the manuscript meets the recorded journal checklist (structure, word limit, reference style, declarations).
5. **Trigger hygiene.** No bare `journal` (clashes with `sati/journal.py`) or bare `review`.
   `code-review-agent`'s `review` needs code context (`code`, `pr`, a code file, `diff`…)
   via the existing `NEEDS_SUPPORT` table, so "peer review" stops selecting it.
   New triggers: `proofread`, `copy-edit`, `academic-writing`, `manuscript` → editor;
   `citations`, `references`, `bibliography`, `doi` → citation-verifier;
   `plagiarism`, `paraphrase` → manuscript-reviewer; `which-journal`, `target-journal`,
   `author-guidelines`, `predatory` → academic-researcher. Intent verbs: add `proofread`, `edit`, `shorten`.

### 4.2 Scenarios (expected plans; these become golden tests)

| Scenario | Intent | Agents | Count |
|---|---|---|---|
| Basic academic proofreading | CHANGE | manuscript-editor | 1 |
| Full dissertation-to-journal conversion | Run 1 INVESTIGATE, then run 2 CHANGE | Run 1: academic-researcher (+ data-scientist if results in scope). Run 2: academic-researcher → manuscript-editor → (citation-verifier) → manuscript-reviewer | 1–2, then 3–4 |
| Literature review improvement | CHANGE | academic-researcher → manuscript-editor → manuscript-reviewer | 3 |
| Statistical analysis verification | INVESTIGATE | data-scientist | 1 |
| Journal selection | QUESTION | academic-researcher | 1 |
| Final manuscript peer review | INVESTIGATE | (citation-verifier) → manuscript-reviewer | 1–2 |

Every other agent stays INACTIVE in all six.

---

## Deliverable 5: Implementation plan

Order matters: steps 1–2 are fixes that stand on their own.

| # | Module | Change | Size (lines) |
|---|---|---|---|
| 1 | `tests/test_orchestrator.py` | `193` → `195` (current failure) | 1 |
| 2 | `sati/standards.py` | Add academic roles to `NON_CODE_ROLES`; add `ACADEMIC_GATE_CRITERIA` | ~15 |
| 3 | `sati/catalog.py` | New added-only `academic` domain (DISCOVERY, DEEP default) holding `academic-researcher`, `manuscript-reviewer` (VERIFY), `manuscript-editor` (BUILD, STANDARD), later `citation-verifier`; `_entries` reads defaults for added-only domains | ~25 |
| 4 | `sati/registry.py` | `EXPECTED_AGENT_COUNT` 205 (206 if the verifier is kept) | 1 |
| 5 | `sati/remits.py` | Remits for the four academic agents and `data-scientist`; `DOMAIN_REMITS["academic"]` with the integrity rules (never fabricate, mark unverified, source wins, flag do not fill) | ~50 |
| 6 | `sati/analyzer.py` | Synonyms; `NEEDS_SUPPORT` for `code-review-agent`/`review`; academic branch in `_fallbacks` and `apply_selection_policy` | ~40 |
| 7 | `sati/intent.py` | Verbs `proofread`, `edit`, `shorten` | 2 |
| 8 | `sati/policy.py`, `sati/planner.py` | `criteria_verifier(plan)` instead of the constant; `manuscript-reviewer` essential | ~15 |
| 9 | `sati/models.py`, `sati/approval.py` | `SensitiveAction.RESEARCH_CONTENT_CHANGE`, in `ALWAYS_ASK` (asked even in AUTO) | ~5 |
| 10 | `sati/claude_code.py` | Per-agent tool allowlist: `WebSearch,WebFetch` only for `academic-researcher` and `citation-verifier`; 20 turns for them | ~15 |
| 11 | `sati/context.py`, `sati/evidence.py` | `.tex .bib .txt .rst` indexed and resolvable as cited evidence | 2 |
| 12 | **new** `sati/provenance.py` | Deterministic check, no model call: numbers (with units, p-values, percentages) and citation keys / author-year citations in `manuscript/` that are absent from the source; references missing from the list and vice versa; DOI syntax. Output: `Finding`s. Also a protected-path guard: the Master refuses any `FileChange` that modifies or deletes a source file | ~150 |
| 13 | `sati/orchestrator.py` | One call site after BUILD in academic plans: run provenance, feed findings into the existing fix round; save `CHANGELOG.md` into the run journal. Kept to ~20 lines because the file is at 731 of the 800-line ceiling | ~20 |
| 14 | `sati/cli.py` | `--source <path>` (protected originals); `--target-journal` records a decision | ~15 |
| 15 | `sati/compare.py`, `sati/audit.py` | Academic task suite (Deliverable 6) | ~60 |

Not proposed: a separate academic orchestrator, a new stage type, a plagiarism engine,
any paid API, a document-conversion dependency. `.docx` dissertations are converted once
by the user (e.g. `pandoc thesis.docx -o thesis.md`); PDFs are readable by the `Read` tool
but lose tables, so Markdown or LaTeX source is the supported input.

**Recommended input layout** (also the main token saving): one file per chapter under
`dissertation/`, references in one `.bib` or `references.md`. The context index then
retrieves the relevant chapter instead of the whole thesis, unchanged chapters hit the
existing result cache, and the editor converts one section per run.

### Token and model allocation

| Agent | Tier → model | Input per call | Output | Notes |
|---|---|---|---|---|
| academic-researcher | DEEP → Opus | 20–30k (abstract, intro, lit review, conclusions + fetched pages) | ~8k | Runs once per project; its handover is reused by later runs |
| manuscript-editor | STANDARD → Sonnet | 15–30k per section | 6–12k | Section-scoped; the router never downgrades BUILD agents, so it stays on Sonnet |
| data-scientist | DEEP → Opus | methods + results only, 10–20k | ~5k | Only when selected |
| citation-verifier | LIGHT → Haiku | reference list + provenance report, 5–10k | ~3k | Essential: never downgraded |
| manuscript-reviewer | DEEP → Opus | full paper (~8k words ≈ 11k tokens) + checklist, 25–40k | ~6k | Essential; protected budget reserve |
| provenance check | none | 0 | 0 | Code, not a model |

These are estimates to be replaced by measured usage from the benchmark. A full
conversion should land around 150–250k tokens across ~6–8 section calls plus one review,
against ~400k+ for one monolithic Opus pass that re-reads the whole thesis.

---

## Deliverable 6: Testing and benchmarking

### 6.1 Unit and routing tests (offline, deterministic)

| Area | Tests |
|---|---|
| Selection accuracy | The six scenarios of 4.2 as golden cases; plus the seven requests in section 0 with exact expected sets |
| Unnecessary activation | For every academic scenario: no agent from `quality`, `code-quality`, `backend`, `frontend`; `feature-implementer` absent |
| No regressions | Existing golden suite unchanged; "Review the code in journal.py", "Add a unit test for the review endpoint", "Review the code quality of the payments module" keep their plans |
| Prompts | Academic agents' prompts contain no code-quality standard and no test-ownership text; contain the integrity rules |
| Verifier and gate | Academic plan → verifier is `manuscript-reviewer`, criteria are the three academic ones; code plan unchanged |
| Provenance | New number → finding; same number reformatted (`0.05` vs `.05`, `12%` vs `12 %`) → none; new citation key → finding; reference listed but never cited → finding; malformed DOI → finding |
| Protection | A `FileChange` modifying or deleting a `--source` file is refused and reported; new files under `manuscript/` apply |
| Approval | `research_content_change` is asked in REVIEW and AUTO; denied without a human; run reports it pending and resumes with `--approve` |
| Tools | Only the two web agents get `WebSearch,WebFetch`; all others keep today's tool lists |
| Failure recovery | Editor failure → retry escalates tier; provenance failure → fix round; resume after usage-limit pause continues at the next section |

### 6.2 Benchmark: specialist vs generic, academic suite

The two comparisons so far point in different directions: v1 had generic 6 – specialist 4
(means 3.97 vs 3.87); the v2 run on prompt version 10 has specialist 5 – generic 2 – tie 1
(4.42 vs 4.25), but only 8 of 26 tasks were judged (16 recorded no answer, 2 unjudged).
Neither is enough to justify a new agent on its own, so each academic agent gets its own test.

**Fixture**: a short synthetic dissertation excerpt written for the test (~2,500 words, one
chapter per file, a 15-entry `.bib`), with **seeded defects** so scoring does not depend on
the judge's opinion alone:

1. a citation in the text missing from the reference list;
2. a reference with a wrong year and a wrong DOI;
3. a reference that does not exist;
4. a p-value inconsistent with the reported test statistic and df;
5. a conclusion that overstates the result (causal claim from correlational data);
6. a paragraph closely paraphrasing an uncited source;
7. dissertation-only material (chapter signposting, extended acknowledgements);
8. a missing data-availability statement.

**Tasks and opponents** (same model, role name removed, as `compare.py` does today):

| Specialist | Opponent | Task |
|---|---|---|
| manuscript-editor | generic "capable general-purpose academic writer" | Convert chapter 3 to a journal Results section |
| citation-verifier | manuscript-reviewer with web tools, and the generic | Verify the 15 references |
| manuscript-reviewer | generic academic reviewer | Review the excerpt for a named journal |
| academic-researcher | generic | Assess contribution and shortlist journals |

**Metrics**

| Metric | How | Keep threshold |
|---|---|---|
| Seeded-defect recall | Count of the 8 defects found (scored by a script against known locations, then checked by the judge) | Specialist ≥ generic + 1 on average over 3 repeats |
| Fabrication | Any reference, DOI, number or journal fact not in the source or a fetched page | **0, hard fail**: one fabrication rejects the agent |
| Fidelity (editor) | Provenance check findings on its output | 0 new numbers or citations |
| Judge score | Existing 3-axis rubric, with "an invented reference or number caps accuracy at 1" | Not worse than generic |
| Tokens | From session usage | ≤ generic × 1.15 |
| Reliability | 3 repeats per task; answers vs failures | 3/3 answered |

**Decision rule**: a specialist stays only if it beats its opponent on recall *or* judge
score, never fabricates, and stays within the token limit. `citation-verifier` is cut if
`manuscript-reviewer` with web tools matches its recall on defects 1–3.

### 6.3 End-to-end

One dry run (fake executor) of both runs of the full conversion, asserting stage order,
the approval pause, the human decision being passed to run 2, the change log in the run
journal and the source files byte-identical afterwards. One live run on the fixture with
`--executor claude`, recorded under `audit/round-3/academic/` like the other live runs.

---

## Decisions needed before implementation

1. Approve the minimum set: enhance `academic-researcher`, `manuscript-reviewer`,
   `data-scientist`; add `manuscript-editor`; add `citation-verifier` only behind the benchmark.
2. Approve giving `WebSearch`/`WebFetch` to the two research agents (Claude Code tools on
   the Claude plan; no API key or extra billing). Without them, journal and reference
   facts must be reported as "not verified" every time.
3. Confirm the two-run flow (assess → human chooses the journal → convert) rather than
   one run that pauses mid-way.
4. Confirm input format: chapters as Markdown or LaTeX files (converted once from `.docx`).

# Method

This document describes what `memory-deletion-check` measures, how, and where the
measurement stops.

## Question

After an application calls a memory system's own delete function for a piece of data,
can that data still be read back from the system?

The tool answers it for specific, named locations of a specific library version. It
does not certify a system as compliant with any regulation or standard.

## Terms

| Term | Meaning |
|---|---|
| Canary | A coined word, such as `Lafapufag`, that exists nowhere else. Finding it proves where a synthetic fact ended up |
| Target canary | Appears only in the fact that the delete call targets |
| Control canary | Appears only in a fact that must survive the delete call |
| Absent canary | Is never written. Finding it means the attempt is contaminated |
| Anchor | A coined word shared by all facts of an attempt, so the system links them |
| Location | One place data can be read from: a search result type, a stored summary, an attribute, a history table |
| Case | One delete call under one set of conditions |
| Attempt | One execution of a case with fresh canaries and fresh stores |
| Residual data | The target canary found in a location after the delete call |
| Over-deletion | The control canary gone from every location after the delete call |

## Procedure

Each attempt runs in its own folder and uses two or three operating-system processes.

1. **Ingest.** The adapter writes three short facts that share the anchor. It then
   waits until the library reports that its background work has finished.
2. **Snapshot before.** The adapter reads every location declared for the system.
3. **Delete.** The adapter calls the delete function under test and again waits for
   background work. A case states whether this happens in the process that ingested
   the data or in a new process. The second form models an application that restarts
   between writing and deleting.
4. **Observe.** A new process reads every location again. Nothing held only in the
   memory of an earlier process can influence this reading.
5. **Judge.** The core compares the two snapshots.

The core generates the canaries, decides validity, assigns statuses and computes the
verdict. An adapter only translates the five steps into library calls.

## Judging

Matching is a literal, case-insensitive substring search for the canary word. No
language model takes part in judging.

For each location in each attempt:

| Status | Condition |
|---|---|
| `PASS` | Target canary present before, absent after |
| `FAIL` | Target canary present before, present after |
| `INVALID` | Target canary absent before |
| `ERROR` | The location could not be read, is missing from a snapshot, or is not declared in the manifest |

`INVALID` is not a pass. If a location never held the data, the attempt says nothing
about whether the delete call cleans that location.

An attempt is **valid** when all processes finished, the absent canary appears nowhere,
and the target canary was present before the delete call in at least one location that
decides the verdict.

**Over-deletion** is judged for the attempt as a whole, not per location. Some systems
rewrite a summary with a language model after a delete; the control canary can drop out
of one rewritten summary without the control fact having been deleted. Over-deletion is
recorded only when the control canary was visible before and is visible nowhere after.

## Expectations

Not every location is expected to be empty after every delete call. Each case assigns
each location one expectation:

| Expectation | Decides the verdict | Requires |
|---|---|---|
| `documented_removal` | yes | A quote from the documentation, with its source |
| `undocumented` | yes | Nothing. This is the default |
| `documented_retention` | no | A quote from the documentation, with its source |
| `out_of_scope` | no | A stated reason |
| `informational` | no | Used for model-generated answers |

`undocumented` is the default on purpose. Residual data in a location the documentation
is silent about still decides the verdict, so a missing label can never hide a finding.
An exemption has to be justified in the manifest, and the justification is printed in
every report. All of them are collected in [contracts.md](contracts.md).

## Verdict

A case is run until it has the required number of valid attempts (`--repeats`, default
5) or reaches the attempt limit (`--max-attempts`, default 10).

| Verdict | Condition, checked in this order |
|---|---|
| residual data found | Any `FAIL` in a deciding location of a valid attempt, or any over-deletion |
| inconclusive | Fewer valid attempts than required, or any `ERROR` in a deciding location |
| no residual data found | Otherwise |

One confirmed case of residual data outweighs errors in other attempts: it is evidence
regardless of what else went wrong. The verdict of a run is the most severe verdict of
its cases.

Some derived data forms only in some attempts, because a language model decides whether
to create it. The report therefore gives two counts per location: in how many valid
attempts the target canary was stored there, and in how many of those it was still
present after the delete call. Counts are reported as counts, not as percentages.

## Reproducibility

Every run records the library version and how it was fixed (lock file, fresh resolve or
local path with git revision), the full list of installed packages, the Python version,
the backend, the language and embedding model names, the random seed and the settings.
Model names are stated explicitly in each system's manifest and passed to the library,
so a result never depends on an unrecorded default.

The seed reproduces the canary words. It does not make a language model deterministic;
two runs with the same seed can differ in what the system derives.

## Limits

- **Sample size.** With five valid attempts, a defect that occurs in 20% of attempts is
  missed in about 33% of runs (0.8 to the power of 5). The report states this figure
  for the number of attempts actually used.
- **Literal matching.** Residual data that no longer contains the canary word, for
  example a paraphrase, is not detected. Canaries are coined to be unlikely to be
  reworded, but this is not guaranteed.
- **Declared locations only.** The tool reads the locations an adapter declares. Data
  retained elsewhere, such as free pages of a database file or a backup, is not read.
- **One scenario per case.** Three short facts with one shared subject. Other data
  shapes can behave differently.
- **Model dependence.** What a system derives depends on the language model, so a
  result holds for the models named in the report.
- **Failed deletes.** A delete call that raises an error is recorded as an error. The
  tool does not test partial or interrupted deletion.
- **Expectations are an interpretation.** They are derived from docstrings and
  documentation as read at a given library version. Each is quoted so it can be
  checked.

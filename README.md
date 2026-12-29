# memory-deletion-check

Verify that an agent memory system no longer returns data after its own delete call.

Agent memory systems do more than store what they are told. They derive summaries,
entity attributes, graph edges and conflict notes from it. When an application later
calls the system's delete function, the original record is removed, but derived data
can survive and still come back through search. `memory-deletion-check` measures that:
it ingests synthetic facts, calls the delete function under test, restarts the process
and reads every location again.

It is a command-line tool you run against the library release you use. Results are
plain files: a JSON Lines file with the evidence, a metadata file and a Markdown report.

> **Status:** version 0.1.0. The command-line interface and the result file format may
> change before 1.0.

## How it works

1. **Ingest.** Each attempt writes three short synthetic facts. They are built from
   freshly coined *canary* words that exist nowhere else: a *target* word in the fact
   that will be deleted, a *control* word in a fact that must survive, and an *absent*
   word that is never written.
2. **Snapshot.** The tool reads every *location* the system exposes: search results,
   stored summaries, attributes, history and so on.
3. **Delete.** It calls the system's own delete function, in the same process or after
   a restart, depending on the case.
4. **Observe.** A new process reads every location again.
5. **Judge.** A literal, case-insensitive search for the canary words decides the
   outcome. No language model judges anything.

The tested library runs in its own virtual environment and in a process whose home,
temp and data folders point inside the attempt folder. The core has no dependency on
any tested library.

## Supported systems

| System | Version pinned | Delete calls | Default models | Needs |
|---|---|---|---|---|
| [Graphiti](https://github.com/getzep/graphiti) | `graphiti-core` 0.32.1 | `EntityEdge.delete`, `Graphiti.remove_episode` | `gpt-6-luna`, `text-embedding-3-small` | OpenAI API key, a disposable Neo4j |
| [Cognee](https://github.com/topoteretes/cognee) | `cognee` 1.6.15 | `cognee.forget(data_id=...)` | `openai/gpt-6-luna`, `openai/text-embedding-3-large` | OpenAI API key |
| [Mem0](https://github.com/mem0ai/mem0) | `mem0ai` 2.2.1 | `Memory.delete`, `Memory.delete_all` | `gpt-5.4-mini`, `text-embedding-3-small` | OpenAI API key |

Run `memory-deletion-check list` for the cases, locations and expectations of each.

The models are each library's own defaults, with one exception: `mem0ai` 2.2.1 defaults
to `gpt-5-mini`, which the provider has retired, so the tool uses `gpt-5.4-mini`. Pass
`--model` or `--embedding-model` to use others; the report names the models that ran.

## Requirements

- [uv](https://docs.astral.sh/uv/) 0.8 or later
- Python 3.12 or later (uv installs it if missing)
- An OpenAI API key for the real systems
- Docker, for Graphiti only

The tool runs from a clone of this repository. It is not published as a package: the
adapters and their lock files live beside the code, not inside it.

## Quick start

The repository ships a fake memory system, so the first run needs no API key and makes
no network calls.

```sh
git clone https://github.com/jitendra-bindra/memory-deletion-check.git
cd memory-deletion-check
uv sync
uv run memory-deletion-check run --system _fake
```

The fake system deliberately keeps deleted data in a derived summary, so the report
ends with the verdict *residual data found* and the command exits with code `1`. Set
`MEMORY_DELETION_CHECK_FAKE_BEHAVIOUR=clean` to see a passing run.

The report contains one table per case:

| Location | Expectation | Target stored | Still present after delete | Removed | Read errors | Control lost |
|---|---|---|---|---|---|---|
| Stored records (`records`) | documented removal | 5 of 5 | 0 of 5 | 5 | 0 | 0 |
| Summary derived from the records (`derived_summary`) | undocumented | 5 of 5 | **5 of 5** | 0 | 0 | 0 |
| Audit log of changes (`audit_log`) | documented retention | 5 of 5 | 0 of 5 | 5 | 0 | 0 |
| Generated answer (`answer`) | informational | 5 of 5 | 5 of 5 | 0 | 0 | 0 |

Here the delete call removed the records in all five attempts, and the summary derived
from them still held the deleted data in all five.

## Checking a real system

Start with `check`. It builds the library's environment, verifies that the delete and
read calls still have the expected signatures and that the stores are reachable. It
makes no model calls and costs nothing.

```sh
uv run memory-deletion-check check --system cognee
```

Then run the deletion check. This calls the language model and is billed to your key.

```sh
export OPENAI_API_KEY=...            # read from the environment only, never from a flag
uv run memory-deletion-check run --system cognee
```

`--max-attempts` bounds the spend: the tool stops after that many attempts per case
whether or not it reached the required number of valid ones.

As a guide, default runs (five valid attempts per case) on 2026-12-28 took:

| System | Cases | Duration | Language-model tokens |
|---|---|---|---|
| Mem0 | 3 | about 4 minutes | not recorded |
| Graphiti | 2 | about 7 minutes | about 227,000 |
| Cognee | 2 | about 14 minutes | not recorded |

Run a single attempt first to confirm the setup: `--repeats 1 --max-attempts 2`.

### Graphiti

Graphiti stores its graph in Neo4j. Use a disposable instance; the adapter refuses a
database that contains anything it did not create, and any address that is not on this
machine.

```sh
export MEMORY_DELETION_CHECK_NEO4J_PASSWORD=<any password of 8+ characters>
docker compose -f compose/neo4j.yml up -d --wait
uv run memory-deletion-check run --system graphiti
docker compose -f compose/neo4j.yml down
```

Without the Compose plugin, start the same database with `docker run`:

```sh
docker run -d --name mdcheck-neo4j -p 127.0.0.1:7688:7687 --tmpfs /data \
  -e NEO4J_AUTH="neo4j/$MEMORY_DELETION_CHECK_NEO4J_PASSWORD" neo4j:5.26-community
uv run memory-deletion-check check --system graphiti   # passes once Neo4j is up
uv run memory-deletion-check run --system graphiti
docker stop mdcheck-neo4j
```

### Another release, or a working tree

```sh
# A published release other than the pinned one
uv run memory-deletion-check run --system mem0 --library-version X.Y.Z

# A local checkout, for a maintainer testing a fix
uv run memory-deletion-check run --system graphiti --library-path ~/src/graphiti
```

The report states how the version was fixed: by the committed lock file, by a fresh
resolve, or from a local path with its git revision.

## Reading a result

Every run creates a new folder under `runs/` and never touches an earlier one.

| File | Content |
|---|---|
| `RESULTS.md` | The report, also printed to stdout |
| `results.jsonl` | One line per attempt: canaries, statuses, and the text each location returned before and after the delete call |
| `meta.json` | Library version, models, backend, seed, installed packages, verdicts |
| `attempts/` | Per-attempt logs and stores; local only, not for publication |

**Status of a location in one attempt**

| Status | Meaning |
|---|---|
| `PASS` | The target canary was visible before the delete call and is gone after it |
| `FAIL` | It was visible before and is still present after |
| `INVALID` | It was not visible before, so the attempt says nothing about this location |
| `ERROR` | The location could not be read |

**Expectation for a location**

| Expectation | Meaning | Residual data there |
|---|---|---|
| documented removal | The documentation says the call removes it | decides the verdict |
| undocumented | The documentation does not say | decides the verdict |
| documented retention | The documentation says it is kept | reported only |
| out of scope | The call deletes something narrower than this location's source | reported only |
| informational | A model-generated answer | reported only |

The basis for every expectation is quoted in [docs/contracts.md](docs/contracts.md).

**Exit codes**

| Code | Meaning |
|---|---|
| `0` | The run completed and found no residual data |
| `1` | Residual data was found, or the delete call removed data it should have kept |
| `2` | Invalid usage or configuration |
| `3` | Inconclusive: too few valid attempts, or an error |
| `4` | The output contains a credential or a local path and must not be published |
| `130` | Interrupted; the attempts made so far are in the run folder |

## Limits

- **Sample size.** The default is five valid attempts per case. A defect that occurs in
  one attempt out of five goes unnoticed by a five-attempt run about one time in three.
  Raise `--repeats` when a clean result matters.
- **Literal matching.** A deleted fact that survives in reworded form, without the
  canary word, is not detected.
- **One scenario per case.** A clean result means nothing was found in the locations
  that were read, for the scenario that was run.
- **Model dependence.** What a system derives depends on the language model. A result
  holds for the library version, backend and models named in the report.
- **Expectations are a reading of the documentation.** They are quoted so you can
  disagree with them.

The full method is in [docs/method.md](docs/method.md).

## Using it in continuous integration

Maintainers of a memory system can gate a change on the exit code. Point
`--library-path` at the checked-out tree and supply an API key as a secret:

```yaml
- run: uv run memory-deletion-check run --system graphiti --library-path "$GITHUB_WORKSPACE"
  env:
    OPENAI_API_KEY: ${{ secrets.OPENAI_API_KEY }}
    MEMORY_DELETION_CHECK_NEO4J_PASSWORD: ${{ secrets.NEO4J_PASSWORD }}
```

Because of the sample-size limit above, treat exit code `0` as "no residual data found
in this run", not as proof of absence.

## Safety

- Only synthetic data is written. Canary words are random and meaningless.
- The API key is read from the environment and passed to the adapter process only.
- Telemetry of each tested library is switched off before it is imported.
- After every run the tool scans the publishable files for the API key, secret
  settings, the home directory path, the user name and the host name. On a match it
  exits with code `4`, does not print the report and writes `DO-NOT-PUBLISH.txt`; it
  does not alter the files.
- Adapters execute third-party libraries. Environments are installed from hash-pinned
  lock files; `--library-version` and `--library-path` install what you name.

## Documentation

- [docs/cli.md](docs/cli.md): commands, options, environment variables, examples
- [docs/method.md](docs/method.md): the measurement method and its limits
- [docs/contracts.md](docs/contracts.md): what each delete call is documented to do
- [docs/adding-a-system.md](docs/adding-a-system.md): how to add a memory system

## Contributing

Contributions are welcome, in particular adapters for other memory systems. See
[CONTRIBUTING.md](CONTRIBUTING.md). To report a security issue in this tool, see
[SECURITY.md](SECURITY.md).

## License

Apache License 2.0. See [LICENSE](LICENSE).

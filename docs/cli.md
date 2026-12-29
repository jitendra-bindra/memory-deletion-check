# Command-line reference

`memory-deletion-check` verifies that an agent memory system no longer returns data
after its own delete call.

```
memory-deletion-check [-h] [--version] [-v | -q] <command> [options]
```

| Command | Purpose | Calls a model | Writes |
|---|---|---|---|
| `list` | List systems, cases, locations and expectations | no | nothing |
| `check` | Build the environment and verify the adapter | no | a new folder under `--out` |
| `run` | Run the deletion check | yes | a new folder under `--out` |
| `report` | Print the report of an existing run | no | nothing |

Run the tool from a clone of the repository with `uv run memory-deletion-check ...`.
Adapters are loaded from the clone's `adapters/` folder.

## Global options

| Option | Meaning |
|---|---|
| `-h`, `--help` | Show help and exit |
| `--version` | Print the version and exit |
| `-v`, `--verbose` | Also print debug messages |
| `-q`, `--quiet` | Print warnings and errors only |

Global options go before the command: `memory-deletion-check -q run --system cognee`.

## `list`

```
memory-deletion-check list [--json]
```

Prints every system with its pinned library version, backend, models, cases and the
expectation for each location. `--json` prints the same as a JSON array, including the
documentation quote behind each expectation.

## `check`

```
memory-deletion-check check --system NAME
                            [--library-version X | --library-path DIR] [--out DIR]
```

Builds the library's environment if needed, then runs the adapter's check
step: it imports the library, compares the signatures of the calls the adapter uses and
opens an empty store. For Graphiti it also verifies that the Neo4j database is
reachable and contains nothing the tool did not create. No model is called and no API
key is required.

Exit code `0` when the check passes, `3` when it fails.

Environments live in `.envs/` and are reused while what they were built from is
unchanged:

- The pinned version is rebuilt from empty when its lock file changes.
- A `--library-version` release is resolved once per version; its dependencies are
  whatever was newest at that moment, and `meta.json` lists them. Delete its folder in
  `.envs/` to resolve again.
- A `--library-path` working tree keeps one environment per path and is reinstalled on
  every run.

## `run`

```
memory-deletion-check run --system NAME [--case NAME]...
                          [--repeats N] [--max-attempts N]
                          [--library-version X | --library-path DIR]
                          [--model NAME] [--embedding-model NAME]
                          [--seed N] [--out DIR]
```

| Option | Default | Meaning |
|---|---|---|
| `--system NAME` | required | System to test |
| `--case NAME` | all cases | Case to run; repeat the option for several |
| `--repeats N` | `5` | Valid attempts required per case |
| `--max-attempts N` | `10` | Attempts allowed per case; bounds the spend |
| `--library-version X` | pinned version | Test this published release; resolved fresh, without the lock file |
| `--library-path DIR` | none | Test a local working tree, installed in editable mode |
| `--model NAME` | from the manifest | Language model passed to the library |
| `--embedding-model NAME` | from the manifest | Embedding model passed to the library |
| `--seed N` | random | Seed for the canary words; recorded in `meta.json` |
| `--out DIR` | `runs/` | Parent folder; each run creates a new folder inside it |

`run` first performs the same verification as `check`. If that fails, no attempt is
made and nothing is spent.

A run that is interrupted, by Ctrl-C or by an internal error, still writes `meta.json`
and `RESULTS.md` for the attempts it completed. The report says that the run stopped
early, and its verdict is inconclusive unless residual data was already found.

A run folder contains:

| Path | Content |
|---|---|
| `RESULTS.md` | The report |
| `results.jsonl` | One JSON object per attempt |
| `meta.json` | Description of the run |
| `preflight/` | The verification step |
| `attempts/<case>-<nn>/` | Context, snapshots, logs and stores of one attempt |
| `DO-NOT-PUBLISH.txt` | Present only when the output scan found a sensitive value |

## `report`

```
memory-deletion-check report RUN_FOLDER
```

Renders the report again from `meta.json` and `results.jsonl` and prints it. It writes
nothing. For a run folder that holds `DO-NOT-PUBLISH.txt` it prints nothing and exits
with code `4`.

## Output

- **stdout** carries the result: the report, the listing or the check summary.
- **stderr** carries progress messages and errors.
- The machine-readable result of a run is `results.jsonl` and `meta.json`.

## Exit codes

| Code | Meaning |
|---|---|
| `0` | The command succeeded; for `run`, no residual data was found |
| `1` | `run` found residual data, or the delete call removed data it should have kept |
| `2` | Invalid usage or configuration: unknown system or case, missing API key or setting, a database address that is not on this machine, a run folder that cannot be read |
| `3` | Inconclusive: too few valid attempts, a failed check, an environment that could not be built, or an internal error of this tool |
| `4` | The output of `run` contains a credential or a local path and must not be published. The report is not printed |
| `130` | Interrupted with Ctrl-C |

When several apply to a run, `4` takes precedence, then `1`, then `3`.

## Environment variables

Configuration comes from options first, then from the environment. Credentials are
accepted from the environment only.

| Variable | Used by | Meaning |
|---|---|---|
| `OPENAI_API_KEY` | `run` for Graphiti, Cognee, Mem0 | API key passed to the adapter process |
| `MEMORY_DELETION_CHECK_NEO4J_URI` | Graphiti | Bolt address; must be on this machine. Default `bolt://127.0.0.1:7688` |
| `MEMORY_DELETION_CHECK_NEO4J_USER` | Graphiti | Default `neo4j` |
| `MEMORY_DELETION_CHECK_NEO4J_PASSWORD` | Graphiti | Required. Also read by `compose/neo4j.yml` |
| `MEMORY_DELETION_CHECK_MEM0_INFER` | Mem0 | `true` (default): facts are extracted by the model. `false`: messages are stored verbatim. Any other value is refused |
| `MEMORY_DELETION_CHECK_OPENAI_BASE_URL` | Mem0 | OpenAI-compatible endpoint to use instead of `api.openai.com` |
| `MEMORY_DELETION_CHECK_FAKE_BEHAVIOUR` | `_fake` | Behaviour to simulate; see `adapters/_fake.toml` |
| `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`, `NO_PROXY` | all | Passed to the adapter process, in upper or lower case. A password in a proxy address is one of the values the output scan looks for |
| `SSL_CERT_FILE`, `SSL_CERT_DIR`, `REQUESTS_CA_BUNDLE`, `CURL_CA_BUNDLE` | all | Passed to the adapter process |
| `MEMORY_DELETION_CHECK_ADAPTERS_DIR` | all | Folder to load adapters from instead of the clone's `adapters/` |
| `MEMORY_DELETION_CHECK_ENVS_DIR` | all | Folder for library environments instead of the clone's `.envs/` |

## Examples

```sh
# 1. See what can be tested
memory-deletion-check list

# 2. The same as JSON, for a script
memory-deletion-check list --json

# 3. Try the pipeline without an API key
memory-deletion-check run --system _fake

# 4. Verify a system before spending anything
memory-deletion-check check --system cognee

# 5. Run every case of a system
memory-deletion-check run --system cognee

# 6. Run one case with more attempts
memory-deletion-check run --system graphiti --case remove_episode --repeats 10 --max-attempts 15

# 7. Test another published release
memory-deletion-check run --system mem0 --library-version X.Y.Z

# 8. Test a local working tree
memory-deletion-check run --system graphiti --library-path ~/src/graphiti

# 9. Reproduce the canary words of an earlier run
memory-deletion-check run --system cognee --seed 42

# 10. Print the report of an earlier run, and gate a script on a new one
memory-deletion-check report runs/cognee-20261228T101500Z-3fa9c1
memory-deletion-check -q run --system cognee > report.md || echo "exit code $?"
```

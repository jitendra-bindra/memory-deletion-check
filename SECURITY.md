# Security policy

## Reporting a vulnerability in this tool

Please report it privately through GitHub: open the repository's **Security** tab and
choose **Report a vulnerability**. Do not open a public issue.

Include the version (`memory-deletion-check --version`), what you observed and the
steps to reproduce it. You can expect an acknowledgement within seven days.

Issues of particular interest:

- a credential or local path reaching `results.jsonl`, `meta.json` or `RESULTS.md`
  without the output scan stopping the run;
- an adapter process writing outside its attempt folder;
- a way to make the tool connect to a database that is not on the local machine, or to
  one that holds data it did not create.

## Reporting residual data in a memory system

A finding about Graphiti, Cognee, Mem0 or another tested system is not a vulnerability
in this tool. Report it to that project, following its security policy.

## What the tool executes

`memory-deletion-check` installs and runs third-party libraries. With the default
settings they are installed from hash-pinned lock files in this repository. The options
`--library-version` and `--library-path` install what you name, without the lock file;
use them only with sources you trust.

The API key you provide is passed to the adapter process and from there to the tested
library, which sends it to the model provider. The tool disables each library's
telemetry before importing it.

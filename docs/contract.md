# The `--json` contract

For programs that drive `gh dataverse-pr`: CI jobs, QA tools, dashboards. People don't need any of this.

What this page promises holds for every release with the same contract number. Anything it doesn't
mention (the human messages, the files under `~/.local/state/gh-dataverse-pr`, the Python modules)
can change in any release. Parse the JSON, never the messages.

```
gh dataverse-pr contract
{"contract": 3, "version": "<release>", "reasons": [...]}
```

Check `contract` before anything else and refuse a number you don't know. `version` is the release
(Semantic Versioning, see the [changelog](../CHANGELOG.md)): use it to require a release with a fix
or a field you need. `--json` arrived in 0.2.0. Within a number, fields
may be **added**, so ignore the ones you don't know. Removing or renaming a field, a reason or an
exit code, or changing what one means, takes a new number. [Changes](#changes) lists them.

## Rules for every `--json` command

- **stdout carries exactly one JSON object**, printed when the command ends. Every human message,
  and the output of the programs it starts (Docker Compose, Maven, `gh`), goes to stderr. Show
  stderr to people or log it; don't parse it.
- **It never asks a question.** Where `up` would ask (building locally, Windows' warning), the answer
  is no, unless `--auto-approve` is given. Where `delete` would ask, the answer is no unless `--yes` is given.
- Every object has `"contract": 3` and `"ok": true|false`.
- **Exit codes:** `0` ok, `1` failed (the JSON says why), `2` bad arguments (no JSON; argparse's
  usage message is on stderr), `130` interrupted.

## `up <target> --json`

`target` is a PR number, `#12345`, a PR URL, or a branch name such as `develop`.

Returns once Dataverse answers `/api/info/version`, has been bootstrapped and has CI's settings
applied, or once starting it has failed. If the target is already up and healthy, it returns at
once with `"already_up": true`. A stack stopped by `down` is started again as it was: same data,
images and `url`, no download or build.

| Option | |
| --- | --- |
| `--auto-approve` | Build locally if CI has no images (30 to 45 minutes). Without it, `up` fails instead. |
| `--replace` | Remove a stack this target left behind by a run that didn't finish, then start. A healthy stack is reused; a stopped one is started again. |
| `--build-locally` | Build the images on this machine from today's commit, even when CI has images. Without it, when CI's images predate today's merge commit, `up --json` uses CI's and reports `images.newer_commit`. |
| `--beside` | For emergencies: start even though another stack is running, with every port 10000 higher. Sign-on, S3 and the test suites then reach the other stack. Without it, `up` fails with `other_stack_up`. |
| `--base-settings` | If the commit is older than CI's stack setup (it has no `start-dataverse-stack` action), start it with the base branch's CI settings anyway. Without it, `up` fails with `no_ci_settings` before downloading or building. `--auto-approve` doesn't cover this. |

### Success

```json
{
  "contract": 3,
  "ok": true,
  "already_up": false,
  "target": 13017,
  "kind": "pr",
  "repo": "IQSS/dataverse",
  "title": "Send Feedback API updates",
  "health": "up",
  "url": "http://localhost:8080",
  "version": "6.13",
  "commit": "840ce51bd3f78b063119bd5fe42a52bfc674f23e",
  "images": {"source": "ci", "run_url": "https://github.com/IQSS/dataverse/actions/runs/49897486819", "build": null},
  "admin": {"user": "dataverseAdmin", "password": "admin1"},
  "app_service": "dev_dataverse",
  "containers": {"dev_dataverse": "dvpr-13017-dev_dataverse-1", "dev_postgres": "dvpr-13017-dev_postgres-1"},
  "project": "dvpr-13017",
  "isolation": {"port_offset": 0, "shared": [], "stray_urls": []}
}
```

| Field | |
| --- | --- |
| `target` | A number for a PR, a string for a branch. |
| `kind` | `pr` or `branch`. |
| `health` | `up`, `stopped` (by `down`: `up` starts it again), `not_answering` (was up, isn't now) or `not_finished` (never finished starting). After a successful `up`, always `up`. |
| `url` | Where Dataverse answers, from the host: port 8080 unless the stack was started with `--beside`. Read it rather than assume. |
| `version` | What `/api/info/version` says, or `null` if it isn't answering. |
| `commit` | The commit the images were built from: for a PR, usually CI's merge commit, not the PR's head. |
| `images.source` | `ci` (the PR's CI artifact) or `local` (built on this machine). |
| `images.run_url` | The CI run the images came from, for `ci`. |
| `images.build` | What a local build built (such as `refs/pull/123/merge`), for `local`. |
| `images.newer_commit` | Today's merge commit, when CI built its images before the base branch moved, so they test the PR against an older base branch. `null` otherwise. |
| `images.reused` | What a local build reused instead of building: CI's compiled classes (with the run's URL), another stack's base image. Empty for `ci`. |
| `admin` | The superuser the bootstrap creates. |
| `app_service` | The Compose service that runs Dataverse. |
| `containers` | Compose service name to container name, for `docker logs` and `docker exec`. |
| `project` | The Compose project name; every container, volume and network carries its label. |
| `isolation.port_offset` | How far this stack's ports are from the compose file's: 0, or 10000 and up for a stack started with `--beside`. |
| `isolation.shared` | What the compose file shares with any other stack (an external network or volume, the host's network, a writable mount from the machine, the Docker socket). Not empty: the stack runs alone. |
| `isolation.stray_urls` | On a moved stack, `localhost` URLs still at the usual ports, which lead a browser to another stack: where, and the URL. |
| `ci_settings_from` | `null` when CI's settings came from the built commit itself. A branch name (the base branch) when the commit had none and `--base-settings` was agreed: results on this stack may differ from CI's. |

### Failure

```json
{
  "contract": 3,
  "ok": false,
  "target": 12639,
  "reason": "images_expired",
  "message": "Nothing was started.",
  "hint": "No CI-built images: they expired on 2026-09-09. Pass --auto-approve to build locally."
}
```

`message` and `hint` (which may be missing) are for people. `reason` is for programs, and is always one of:

| `reason` | What happened | What a program can do |
| --- | --- | --- |
| `images_expired` | CI built images for this commit, but they've expired (CI keeps them 7 days). | Retry with `--auto-approve`, or ask for CI to be re-run. |
| `no_artifact` | CI ran but didn't save images (it failed, or skipped the step). | Retry with `--auto-approve`. |
| `ci_not_run` | CI hasn't run on this commit. | Wait, or `--auto-approve`. |
| `ci_building` | CI is still building this commit. | Wait and retry. |
| `ci_needs_approval` | CI is waiting for a maintainer to approve it. | A maintainer approves; `--auto-approve` builds the unreviewed code here. |
| `artifact_forbidden` | GitHub refused to download CI's artifact with this token. | Use a token with Actions read access (see the hint). |
| `not_found` | No such PR or branch. | Fix the target. |
| `no_stack` | `down` was given a target with no stack on this machine. | Nothing to stop. |
| `not_finished` | `down` was given a stack that never finished starting. | Ask a person whether to `delete` it. |
| `needs_confirmation` | `delete` wasn't confirmed (`--json` without `--yes`). Nothing was removed. | Ask a person; `down` stops a stack and keeps it. |
| `leftover_stack` | This target has a stack left from a run that didn't finish. | `--replace`, or ask a person to `delete` it. |
| `stack_exists` | `up --build-locally` was given a target that already has a stack. Nothing changed. | Ask a person whether to `delete` it first. |
| `no_ci_settings` | The commit is older than CI's stack setup (no `start-dataverse-stack` action), and using the base branch's settings wasn't agreed. Nothing was started. | Ask a person; `--base-settings` uses the base branch's, with results that may differ from CI's. |
| `not_isolated` | A compose file shares part of the machine with other stacks (`message` says what), so its stack runs alone. | `down` the other stacks, or wait. |
| `other_build_running` | Another target is building its images locally; one build runs at a time. | Wait for it, then retry. |
| `other_stack_up` | Another stack is running, and one runs at a time. Nothing was downloaded or started. | `down` the stack the hint names, then retry. `--beside` only in an emergency. |
| `ports_busy` | A standard port is held by another program (with `--beside`: no free set of ports). | Free the port (`message` says which and by what). |
| `docker_unavailable` | Docker or Docker Compose can't be used. | Fix the machine. |
| `machine_not_ready` | The machine's checks failed. | See stderr, or run `doctor`. |
| `cannot_build` | No CI images, and this machine can't build locally. | See stderr; `hint` says why there were no images. |
| `build_failed` | The local build failed. | See `hint` for the log. |
| `timeout` | Dataverse didn't answer in 15 minutes. | The stack is left for inspection; a person decides whether to `delete` it. |
| `bootstrap_failed` | Dataverse started, but bootstrapping it failed twice. | See `hint`; a person decides whether to `delete` it. |
| `interrupted` | Stopped by a signal or Ctrl-C. | What was started is left; a person decides whether to `delete` it. |
| `error` | Anything else. | Show `message` and `hint` to a person. |

## `down <target> --json`

Stops the target's containers and keeps their data, images and files. Its ports are released, so
another target's `up` gets the usual ones; `up` starts it again at the same `url` once those ports are
free, or fails with `ports_busy`. Returns the stack as `up`'s success does, with `"health": "stopped"`.

## `delete <target> --json --yes`

Removes the target's stack and everything it left behind, images included. Succeeds when there's
nothing to remove. Without `--yes` it removes nothing and fails with `needs_confirmation`. A person
without `--json` is shown what goes and asked.

```json
{"contract": 3, "ok": true, "target": 13017}
```

On failure: the same failure object as `up`.

## `cache --json`

```json
{"contract": 3, "ok": true, "path": "/home/me/.cache/gh-dataverse-pr/m2", "bytes": 1234567890}
```

The Maven downloads local builds keep. With `--clear --yes` it removes them and returns `"bytes": 0`;
without `--yes` it fails with `needs_confirmation`, and with `other_build_running` while a build uses it.

## `status --json`

```json
{"contract": 3, "ok": true, "stacks": [ { ...a stack, as in up's success... } ]}
```

Each stack has the same fields as `up`'s success, without `ok` and `already_up`.

## Changes

- **3**: one stack at a time. `up` fails with `other_stack_up` while another stack runs (it came
  back), unless `--beside`; it never moves ports otherwise, and fails with `ports_busy` if another
  program holds one. `down` frees the stack's ports, and `up` of a stopped stack takes the standard
  ports again, so its `url` can change from a moved one back to port 8080.
- **2**: `down` stops a stack and keeps it; `delete` removes it, as `down` did in 1, and needs
  `--yes` with `--json`. Several stacks run at once, so `url` may not be port 8080, and
  `other_stack_up` is gone. New: `health` `stopped`; reasons `no_stack`, `not_finished`,
  `needs_confirmation`, `not_isolated`, `other_build_running`, `no_ci_settings`; fields `isolation`,
  `ci_settings_from`, `images.reused`, `images.newer_commit`; `up --base-settings`, `up --build-locally`;
  the `cache` command.
- **1** (0.2.0): the first contract, with `--json`.

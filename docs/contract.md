# The `--json` contract

For programs that drive `gh dataverse-pr`: CI jobs, QA tools, dashboards. People don't need any of this.

What this page promises holds for every release with the same contract number. Anything it doesn't
mention (the human messages, the files under `~/.local/state/gh-dataverse-pr`, the Python modules)
can change in any release. Parse the JSON, never the messages.

```
gh dataverse-pr contract
{"contract": 1, "version": "0.2.0", "reasons": [...]}
```

Check `contract` before anything else and refuse a number you don't know. `version` is the release
(Semantic Versioning, see the [changelog](../CHANGELOG.md)): use it to require a release with a fix
or a field you need. `--json` arrived in 0.2.0. Within a number, fields
may be **added**, so ignore the ones you don't know. Removing or renaming a field, a reason or an
exit code, or changing what one means, takes a new number.

## Rules for every `--json` command

- **stdout carries exactly one JSON object**, printed when the command ends. Every human message,
  and the output of the programs it starts (Docker Compose, Maven, `gh`), goes to stderr. Show
  stderr to people or log it; don't parse it.
- **It never asks a question.** Where `up` would ask (building locally, Windows' warning), the answer
  is no, unless `--auto-approve` is given.
- Every object has `"contract": 1` and `"ok": true|false`.
- **Exit codes:** `0` ok, `1` failed (the JSON says why), `2` bad arguments (no JSON; argparse's
  usage message is on stderr), `130` interrupted.

## `up <target> --json`

`target` is a PR number, `#12345`, a PR URL, or a branch name such as `develop`.

Returns once Dataverse answers `/api/info/version`, has been bootstrapped and has CI's settings
applied, or once starting it has failed. If the target is already up and healthy, it returns at
once with `"already_up": true`.

| Option | |
| --- | --- |
| `--auto-approve` | Build locally if CI has no images (30 to 45 minutes). Without it, `up` fails instead. |
| `--replace` | Remove a stack this target left behind by a run that didn't finish, then start. A healthy stack is reused. |

### Success

```json
{
  "contract": 1,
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
| `health` | `up`, `not_answering` (was up, isn't now) or `not_finished` (never finished starting). After a successful `up`, always `up`. |
| `url` | Where Dataverse answers, from the host. |
| `version` | What `/api/info/version` says, or `null` if it isn't answering. |
| `commit` | The commit the images were built from: for a PR, usually CI's merge commit, not the PR's head. |
| `images.source` | `ci` (the PR's CI artifact) or `local` (built on this machine). |
| `images.run_url` | The CI run the images came from, for `ci`. |
| `images.build` | What a local build built (such as `refs/pull/123/merge`), for `local`. |
| `admin` | The superuser the bootstrap creates. |
| `app_service` | The Compose service that runs Dataverse. |
| `containers` | Compose service name to container name, for `docker logs` and `docker exec`. |
| `project` | The Compose project name; every container, volume and network carries its label. |
| `isolation.port_offset` | How far this stack's ports are from the compose file's: 0 for the first stack, 10000 for the next... |
| `isolation.shared` | What the compose file shares with any other stack (an external network or volume, the host's network, a writable mount from the machine, the Docker socket). Not empty: the stack runs alone. |
| `isolation.stray_urls` | On a moved stack, `localhost` URLs still at the usual ports, which lead a browser to another stack: where, and the URL. |

### Failure

```json
{
  "contract": 1,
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
| `leftover_stack` | This target has a stack left from a run that didn't finish. | `--replace`, or `down` then `up`. |
| `other_stack_up` | No longer returned: several stacks run side by side. | - |
| `not_isolated` | A compose file shares part of the machine with other stacks (`message` says what), so its stack runs alone. | `down` the other stacks, or wait. |
| `other_build_running` | Another target is building its images locally; one build runs at a time. | Wait for it, then retry. |
| `ports_busy` | No free set of ports: every step up (8080, 18080, ...) is taken. | `down` another stack, or free a port (`message` says which and by what). |
| `docker_unavailable` | Docker or Docker Compose can't be used. | Fix the machine. |
| `machine_not_ready` | The machine's checks failed. | See stderr, or run `doctor`. |
| `cannot_build` | No CI images, and this machine can't build locally. | See stderr; `hint` says why there were no images. |
| `build_failed` | The local build failed. | See `hint` for the log. |
| `timeout` | Dataverse didn't answer in 15 minutes. | The stack is left for inspection; `down` it. |
| `bootstrap_failed` | Dataverse started, but bootstrapping it failed twice. | See `hint`; `down` it. |
| `interrupted` | Stopped by a signal or Ctrl-C. | `down` what was started. |
| `error` | Anything else. | Show `message` and `hint` to a person. |

## `down <target> --json`

Removes the target's stack and everything it left behind. Succeeds when there's nothing to remove.

```json
{"contract": 1, "ok": true, "target": 13017}
```

On failure: the same failure object as `up`.

## `status --json`

```json
{"contract": 1, "ok": true, "stacks": [ { ...a stack, as in up's success... } ]}
```

Each stack has the same fields as `up`'s success, without `ok` and `already_up`.

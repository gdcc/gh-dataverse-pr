# How it works

## Where the images come from

Every Dataverse PR that changes code runs the [Dataverse Tests](https://github.com/IQSS/dataverse/blob/develop/.github/workflows/dataverse_tests.yml) workflow. Its "Build Containers" job builds the images from the PR's merge commit and uploads them as the `dataverse-build` artifact:

- `images.tar.zst`: the Docker images
- `target-dataverse.tar.zst`: the exploded WAR
- `build-info.txt`: the merge commit CI built, and its run

The same workflow runs when a commit is pushed to a branch such as `develop`, and uploads the same artifact, built from that commit. `build-info.txt` then has no PR head commit.

`up` finds that artifact on the newest run for the PR's latest commit (its `pull_request` runs), or for a branch's latest commit (its `push` runs), and downloads it with `gh run download`. The artifact is uploaded before the run's tests finish, so `up` can use it while the run is still going. It reads `build-info.txt`, then fetches from that same commit only what the stack needs: `docker-compose-dev.yml`, `.env`, the `conf/` files the compose file mounts, and CI's stack action. There's no clone.

## Kept apart from your own setup

- Images are loaded under per-PR names (`dvpr-12345/gdcc/dataverse:unstable`). If `docker load` replaced your own `gdcc/*` images, they're put back.
- The stack runs as Compose project `dvpr-12345`. Container names are dropped, so they don't clash with your own `docker-compose-dev.yml` stack.
- Bind mounts become named volumes in that project.
- Everything else lives in `$XDG_STATE_HOME/gh-dataverse-pr/pr-12345` (`~/.local/state/...` by default), which `up` writes before it creates anything else. That's how `delete` knows what to remove, even after a failed `up`. `down` only stops the containers and keeps all of it, so `up` can start the stack again as it was.
- A branch's stack uses its name in place of the number, made safe for Docker: `dvpr-develop`, and `branch-develop` for its state. A branch such as `updates/dv4` becomes `dvpr-updates-dv4`.

## Settings: the same as CI, read from CI

The stack gets the settings CI's tests get. They're read at run time from the PR's own copy of [`.github/actions/start-dataverse-stack/action.yml`](https://github.com/IQSS/dataverse/blob/develop/.github/actions/start-dataverse-stack/action.yml), so a PR that changes them gets its own:

- the `-Ddataverse.*` Maven properties on `mvn -Pct docker:start`, substituted into the compose file as the docker-maven-plugin does
- the database settings CI PUTs to `/api/admin/settings` (`:BuiltinUsersKey`, `:AllowSignUp`, ...)

**Known technical debt.** Those values live in the Bash of two `run:` steps, not in YAML fields. So the tool parses the YAML, then picks the values out of the scripts with patterns (`dataverse_pr/ci_settings.py`). That keeps everything inside this tool. The cost is that it breaks if CI rewrites those steps.

It breaks loudly. If a step is missing or the patterns find nothing, `up` stops with an error instead of starting a stack with missing settings. The [CI Settings Drift Check](../.github/workflows/drift-check.yml) runs the parser against IQSS/dataverse develop every day, so a change shows up there first. One gap remains: a setting added in a different form in the same step is skipped without an error.

The way out, when it's needed, is a data file in IQSS/dataverse that both the action and this tool read.

## Ports

Checking that a port is free isn't enough when two `up`s run at once: both would see 8080 free, and the loser would only find out after a 1 GB download or a 45-minute build. So `up` claims its ports.

Under a short lock (`$XDG_STATE_HOME/gh-dataverse-pr/.lock`), it writes them into the PR's state file before it downloads or builds anything, and again just before starting the stack, in case the merge commit publishes different ones. Another `up` sees the claim even though nothing is listening yet. `delete` removes the state, which releases them; `down` releases them too. `up` of a stopped stack claims the standard ports again. If it had run with `--beside` on moved ports, the compose file as first rewritten (`compose.base.json`, at the standard ports) is used: its containers are recreated there with their volumes, and CI's settings, kept at the standard ports in the state, are applied again. Programs outside this tool are caught by checking the port is free at both points.

One stack runs at a time: under the lock, `up` refuses while another stack is running or starting (a stopped one claims no ports), and refuses a standard port held by another program rather than move. With `--beside`, a taken port doesn't stop `up`: if any of the compose file's ports is claimed by another stack or held by another program, every port moves up by the same step, 10000, then 20000, while they stay valid port numbers (`dataverse_pr/ports.py`). The state records the step, and the second claim keeps it, so a stack's URL doesn't change. The compose file is rewritten to publish the moved ports, and `http://localhost:<port>` URLs in services' environment and command move with them: those are addresses for the browser (Keycloak's hostname, the previewers). Other names, such as `s3.localhost:4566`, stay: containers use them too, at the container's own port.

## Keeping stacks apart

The compose file can change any day, so `up` checks every time it reads one (`dataverse_pr/isolation.py`). Compose scopes containers, networks and volumes to the project (dvpr-<N>); a network or volume given a `name:` of its own is renamed back into it. What can't be kept apart (an `external` network or volume, `network_mode: host` or `container:...`, a writable bind mount from outside the stack's directory, the Docker socket) is recorded in the state as `shared`, and such a stack only runs alone: `up` refuses, with `not_isolated`, to start it beside another or another beside it.

On a moved stack, `up` also looks for `localhost` URLs still at the usual ports, in the compose file, CI's settings and the files the stack mounts, and warns: a browser following one would end up on another stack. CI's settings get the same rewrite as the compose file first. `status --json` lists what it found under `isolation`.

The daily [drift check](../.github/workflows/drift-check.yml) runs `python3 -m dataverse_pr.isolation` on IQSS/dataverse develop's compose file, so a change that would break this shows up there first.

## Image names when stacks run together

`docker load` would put the artifact's images under their usual names, gdcc/dataverse:unstable and so on, and a local build of another PR produces images under the same names. So `up` renames the images inside the archive as it streams it to `docker load` (`manifest.json`, `repositories`, and the containerd name in `index.json`): they arrive as dvpr-<N>/gdcc/... and the gdcc/* names are never touched. A local build can't do that, as Maven names its images, so only one local build runs at a time. What a build leaves in Docker is found by comparing before and after; images another stack runs are left out of that, and a public image two stacks share is removed by the `delete` of the last one using it.

## Local builds

The build follows CI's Build Containers job: build the base image, then `mvn -Pct package`. Three things make it minutes rather than three quarters of an hour, none of which changes what's built:

- **CI's compiled classes.** CI's unit-test job runs on every PR, from forks too, and uploads `java-artifacts`: its compiled `target/` and the `io/gdcc` modules it installed, kept 3 days. CI's own image build reuses them (`use-maven-build`). So does `up`: it reads the commit that job checked out from its log, fetches exactly that commit, restores the classes and builds with `-Dmaven.main.skip=true`. The stack then runs the classes CI tested. Without `java-artifacts`, or if GitHub no longer serves that commit, it fetches `refs/pull/<N>/merge` (the PR's head if it has merge conflicts), or `refs/heads/<branch>`, and compiles everything.
- **The base image for this machine only.** `modules/container-base` builds `linux/amd64` and `linux/arm64`; the one that isn't this machine's runs under emulation, and the stack never uses it. `up` builds the native one.
- **A base image already here.** CI always builds the base image, as a PR may change it. `up` does too, unless another stack on this machine has a base image with the tag this commit's poms ask for (`mvn help:evaluate`), built from a commit with identical files in `modules/container-base`. Then it reuses that one.

`status --json` lists what a build reused under `images.reused`.

None of these may make a build older than building everything fresh would:

- CI's classes are used only if the commit CI compiled is the one a build would build today: a PR's current test merge commit on GitHub, or a branch's head. When the base branch has moved since CI ran, they're stale, and everything is compiled from today's merge commit.
- A base image is reused only if its bottom layers are the ones the registry serves today for the image its Dockerfile starts `FROM` (`eclipse-temurin`), on this platform. One built on an older upstream image is stale, and so is one whose freshness can't be checked: then it's built.
- Maven runs with `-U`, so the cache never hands it a SNAPSHOT older than the remote's.

To leave no trace:

- Maven's downloads are kept between builds in the tool's own cache, `~/.cache/gh-dataverse-pr/m2` (`$XDG_CACHE_HOME`), never `~/.m2`. `gh dataverse-pr cache` shows its size and `--clear` removes it. A PR's own modules (`io/gdcc/dataverse-*`, `edu/harvard/iq/dataverse*`) are removed from it before and after each build, so no build picks up another PR's. One build runs at a time, so two never share it.
- JGit's config goes to the tool's cache directory (`XDG_CONFIG_HOME`), not `~/.config`.
- buildx runs with its own `--config`, so `~/.docker` is untouched.
- The source is deleted once the images exist.
- The build cache records, buildx builders, volumes and helper images the build adds to Docker are recorded in the PR's state, and `delete` removes exactly those.

# gh-dataverse-pr

A [GitHub CLI](https://cli.github.com) extension that runs a [Dataverse](https://github.com/IQSS/dataverse) pull request on your machine, using the exact Docker images its CI built and tested. When you're done, it removes every trace of them.

```
gh dataverse-pr up 12345      # start PR #12345's stack, print its URL
gh dataverse-pr status        # what's running
gh dataverse-pr down 12345    # stop it and remove everything it left behind
gh dataverse-pr doctor        # check this machine has everything up needs
```

No clone of IQSS/dataverse needed, and nothing is built locally.

## Install

```
gh extension install gdcc/gh-dataverse-pr
```

Update with `gh extension upgrade dataverse-pr`.

You need Python 3.9 or newer, Docker with Compose, `zstd` and `tar`, and `gh` logged in (`gh auth status`): downloading Actions artifacts requires authentication. The images are about 1.1 GB to download and need roughly 4 GB of disk once loaded.

`gh dataverse-pr doctor` checks all of that, plus disk space, Docker's memory and architecture, and that every port the stack publishes is free, and tells you how to fix what's missing. `up` runs the same checks before it downloads anything, and stops if one fails. The requirements are the same for every PR, except the ports, which a PR can change in its compose file: `doctor` checks develop's, and `up` checks the PR's own.

If Python itself is missing or too old, the `gh-dataverse-pr` launcher, a small POSIX `sh` script, says so and how to install it.

**Windows isn't supported.** Dataverse's Docker setup constantly fails and misbehaves there. `up` shows a warning and asks before going on, and refuses when there's no terminal to ask on.

**In a VMware VM, use a bridged network adapter, not NAT,** if you'll build PRs locally. VMware's NAT doesn't answer DNS over UDP, so builds can't download anything. Running CI's images works either way. See [Container DNS](#container-dns).

## How `up` works

1. Runs the `doctor` checks.
1. Looks up the PR and its CI runs on its latest commit, and finds the `dataverse-build` artifact. That artifact is uploaded by the "Build Containers" job of the [Dataverse Tests](https://github.com/IQSS/dataverse/blob/develop/.github/workflows/dataverse_tests.yml) workflow and holds the images and exploded WAR built from the PR's merge commit. If there's none, it tells you why and stops:
   - the PR has no CI runs on that commit (Maven Tests only runs when code or tests change)
   - CI is still running
   - the runs are waiting for a maintainer to approve them (fork PRs)
   - the artifact expired (they're kept for 7 days); re-run the workflow
   - the build job failed
1. Downloads the artifact and reads `build-info.txt` for the merge commit CI built.
1. Fetches from that commit only what the stack needs: `docker-compose-dev.yml`, `.env`, the `conf/` files the compose file mounts, and the CI action that holds the test settings.
1. Loads the images under per-PR names (`dvpr-12345/gdcc/dataverse:unstable`) and puts back any `gdcc/*` images of yours that `docker load` would have replaced.
1. Starts the stack as Compose project `dvpr-12345`, waits until Dataverse answers, makes sure the bootstrap (root collection, admin user) ran, and applies CI's settings.

Then log in at <http://localhost:8080> as `dataverseAdmin` / `admin1`.

## When CI has no images: building locally

If there's no artifact to reuse, `up` says why, then offers to build the images on your machine:

```
I couldn't find CI-built images for PR #12345. Build them locally instead? That takes about 30 to 45 minutes. [y/N]
```

Only `y` or `yes` starts a build; anything else, or no terminal to answer on, starts nothing. When there is an artifact, `up` says where it found it and reuses it, without asking.

For scripts, `up --auto-approve` answers yes, like Terraform's flag of the same name. Warnings are still printed.

Building needs `git`, Maven, the JDK the PR's `modules/dataverse-parent/pom.xml` asks for (`target.java.version`, 21 today; a newer one gets a warning) and `docker buildx`. `up` checks them before it asks. It warns first when the PR's CI is waiting for a maintainer's approval: a build runs the PR's code on your machine.

The build follows CI's Build Containers job: it shallow-fetches `refs/pull/<N>/merge` (the PR's head if it has merge conflicts), builds the base image, then `mvn -Pct package`. The log is at `$XDG_STATE_HOME/gh-dataverse-pr/pr-<N>/build.log`. From there on it's the same as with CI's images, and `status` says which you're running.

A local build leaves no trace either. The source and Maven's repository (`-Dmaven.repo.local`, not `~/.m2`) stay in the working directory and are deleted once the images exist. The build cache records and any buildx builder it adds in Docker are noted in the PR's state, and `down` removes exactly those. Your own `gdcc/*` images are put back even if the build is interrupted.

### Container DNS

A local build needs containers on Docker's default network to resolve names: that's where it pulls base images and runs `apt-get`. Those containers ask your network's DNS server directly, over UDP. Some DNS servers only answer over TCP, VMware's NAT DNS proxy in particular. The host doesn't notice, because systemd-resolved falls back to TCP (`resolvectl show-server-state` shows "Verified feature level: TCP"), but even the host stalls whenever resolved retries UDP.

`up` checks this before it offers a build and stops if containers can't resolve names; `gh dataverse-pr doctor` shows it too. The fix is the network, not Docker:

- **VMware VM on NAT:** switch the VM's network adapter to bridged, so it uses your network's DNS directly. Restarting the VMware NAT service on the host can also bring UDP back.
- **Elsewhere:** check that `nslookup example.com <your DNS server>` answers from the host. If it only answers with `nslookup -vc` (TCP), the server or something between you and it drops DNS over UDP.

Running CI's images doesn't need this: Compose puts the stack on its own networks, whose built-in DNS resolves through the host.

## What `down` removes

Everything a PR's stack puts on your machine:

- the Compose project's containers, volumes and network
- the `dvpr-<N>/...` images
- public images `up` pulled (postgres, solr, ...) that you didn't have before, unless something else now uses them
- its working directory, `$XDG_STATE_HOME/gh-dataverse-pr/pr-<N>` (`~/.local/state/...` by default)
- after a local build: the build cache records and buildx builders it added

The working directory is written before anything else is created, so `down` also cleans up after a failed or interrupted `up`.

## Settings: same as CI, read from CI

The stack gets the settings CI's test stack gets, read at run time from the PR's own copy of [`.github/actions/start-dataverse-stack/action.yml`](https://github.com/IQSS/dataverse/blob/develop/.github/actions/start-dataverse-stack/action.yml), so a PR that changes them gets its own:

- the `-Ddataverse.*` Maven properties on `mvn -Pct docker:start`, substituted into the compose file as the docker-maven-plugin does
- the database settings that CI PUTs to `/api/admin/settings` (`:BuiltinUsersKey`, `:AllowSignUp`, ...)

**Known technical debt.** Those values live in the Bash of two `run:` steps, not in YAML fields, so the tool parses the YAML and then picks them out of the scripts with patterns (`dataverse_pr/ci_settings.py`). That is deliberate: it keeps everything inside this tool. The cost is that it breaks if CI rewrites those steps. It breaks loudly: if a step is missing or the patterns find nothing, `up` stops with an error instead of starting a stack with missing settings. The [CI Settings Drift Check](.github/workflows/drift-check.yml) runs the parser against IQSS/dataverse develop every day, so a change shows up there first. One gap remains: a setting added in a different form in the same step is skipped without an error.

The way out, when it's needed, is a data file in IQSS/dataverse that both the action and this tool read.

## Ports

Checking that a port is free isn't enough when two `up`s run at once: both would see 8080 free, and the loser would only find out after a 1 GB download or a 45-minute build. So `up` claims its ports. Under a short lock (`$XDG_STATE_HOME/gh-dataverse-pr/.lock`), it writes them into the PR's state file before it downloads or builds anything, and again just before starting the stack, in case the PR's merge commit publishes different ones. Another `up` sees the claim even though nothing is listening yet. `down` deletes the state, which releases them. Programs outside this tool, like your own `docker-compose-dev.yml` stack, are caught by checking the port is free at both points.

## Limits for now

- One PR at a time. The stack publishes fixed ports (8080, 5432, 8983, ...). Several PRs side by side is the next step: container names and images are already per PR, and ports are claimed (below).
- The images are built for `linux/amd64`. On Apple Silicon they run under emulation and start slowly.
- The LocalStack S3 stores need `127.0.0.1 localstack` in `/etc/hosts`, as in CI.

## Development

```
python3 -m unittest discover -s tests -t .
python3 -m dataverse_pr.ci_settings path/to/action.yml   # what the parser finds
```

The code is in `dataverse_pr/`, standard library only, plus PyYAML vendored in `dataverse_pr/_vendor/` (see its README). `gh` runs `gh-dataverse-pr` at the repo root, a POSIX `sh` launcher that finds Python 3.9+ and starts `dataverse_pr.cli`.

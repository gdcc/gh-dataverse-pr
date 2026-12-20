# Usage guide

## Before you start

| You need | Check with |
| --- | --- |
| [GitHub CLI](https://cli.github.com), logged in | `gh auth status` |
| Docker Engine (or Docker Desktop) with Compose v2 | `docker compose version` |
| Python 3.9 or newer | `python3 --version` |
| `zstd` and `tar` | `zstd --version` |
| About 6 GB free for Docker, 2 GB for the download | |
| 6 GB of memory for Docker | |

Install `zstd` with your package manager: `sudo dnf install zstd`, `sudo apt install zstd` or `brew install zstd`.

Then install the extension:

```
gh extension install gdcc/gh-dataverse-pr
gh dataverse-pr doctor
```

`doctor` lists anything missing and how to fix it.

## Start a PR: `up`

```
gh dataverse-pr up 12345
```

You can also pass `#12345` or `https://github.com/IQSS/dataverse/pull/12345`.

`up`:

1. Checks the machine (the same checks as `doctor`).
1. Finds the images CI built for the PR's latest commit.
1. Downloads them (about 1.1 GB) and starts the stack.
1. Waits for Dataverse, then applies the same settings CI's tests use.

The first start takes a few minutes. When it finishes:

| What | Where |
| --- | --- |
| Dataverse | <http://localhost:8080> |
| Log in | `dataverseAdmin` / `admin1` |

If the PR is already up, `up` just prints its URL.

### One at a time

One stack runs at a time, on the compose file's ports. `up` refuses while another is running (`other_stack_up`): Dataverse's test suites and its sign-on reach Keycloak at `localhost:8090` and LocalStack at `localhost:4566` whatever port Dataverse is on, so a second stack's logins, tokens and uploads would reach the first one's. To reproduce a bug on develop, then test the PR that fixes it:

```sh
gh dataverse-pr up develop       # reproduce the bug
gh dataverse-pr down develop     # stops it, keeps it, frees its ports
gh dataverse-pr up 12345         # the PR, on the standard ports
gh dataverse-pr down 12345       # and back: up develop starts it again in about a minute
```

In an emergency, `up --beside` starts a second stack anyway, with every port 10000 higher (<http://localhost:18080>, then 28080). Its UI and API work, but sign-on, the `s3` store's presigned URLs (`s3.localhost:4566`) and the test suites reach the other stack. Once stopped, it comes back on the standard ports: `up` recreates its containers there, keeping its data, and applies CI's settings again for those ports.

Two local builds don't run at once: the second `up` stops and says so. A CI download beside a build is fine.

If you interrupt `up` (Ctrl-C), run `delete` for the same PR to clean up what it started.

## Start a branch: `up develop`

```
gh dataverse-pr up develop
```

Works like a PR, for any branch: `up` uses the images CI built when the branch's latest commit was pushed. This is how to check what's been merged, all of it together, before a release. Stop it with `gh dataverse-pr down develop`, or remove it with `delete`.

A branch's stack is named after the branch (`dvpr-develop`, `~/.local/state/gh-dataverse-pr/branch-develop`), so it never collides with a PR's.

## See what's running: `status`

```
gh dataverse-pr status
```

Shows each PR's or branch's stack, whether it's healthy, and whether its images came from CI or a local build.

## Stop: `down`

```
gh dataverse-pr down 12345
```

Stops the containers and keeps everything else: the database, the Solr index, uploaded files, the images and the ports. `gh dataverse-pr up 12345` starts it again at the same URL in about a minute, with no download or build. A stopped stack still holds its disk space, but not its ports: the next `up` of another target gets the usual ones. Starting the stopped one again needs its ports free, so stop the other first.

## Remove: `delete`

```
gh dataverse-pr delete 12345
```

It lists what goes and asks first: images built locally take a new build (30 to 45 minutes) to get back, and CI's images can only be downloaded again for 7 days. `--yes` skips the question; with `--json` it's required.

`delete` removes:

- the PR's containers, volumes and network
- its images (`dvpr-12345/...`)
- public images `up` pulled (postgres, solr, ...) that you didn't have before, unless another stack or something else now uses them
- its working directory, `~/.local/state/gh-dataverse-pr/pr-12345`
- after a local build: the build cache and buildx builder it added

It doesn't touch anything that was there before. If you had your own `gdcc/dataverse` images, they're put back.

`delete` checks its work at the end and tells you if anything is left.

## Building locally

CI's images aren't always there. `up` tells you why:

| `up` says | What to do |
| --- | --- |
| CI hasn't run on this commit | Maven Tests only runs when code or tests change. Build locally. |
| CI is still building this commit | Wait for it, then run `up` again. |
| CI is waiting for a maintainer to approve it | Ask a maintainer to approve the runs (fork PRs). |
| they expired on ... | CI keeps them 7 days. Re-run the PR's workflow on GitHub. |
| CI failed on this commit | Fix the PR, or build locally to see why. |
| CI didn't save any for this commit | Merge develop into the PR to make CI build them, or build locally. |

Then it offers to build the images on your machine:

```
Build the images locally instead? It takes about 30 to 45 minutes the first time, a few minutes after that. [y/N]
```

The first build downloads Maven's dependencies into `~/.cache/gh-dataverse-pr`; later builds reuse them. When CI compiled the PR (it does for PRs from forks too), the build uses CI's classes instead of compiling, and when another stack here has a base image built from the same files, it reuses that.

Answer `y` to build. Anything else stops.

A local build also needs:

| You need | Check with |
| --- | --- |
| `git` | `git --version` |
| Maven | `mvn --version` |
| The JDK the PR uses (21 today) | `java -version` |
| `docker buildx` | `docker buildx version` |
| Containers that can resolve names | `gh dataverse-pr doctor` (see [Container DNS](troubleshooting.md#container-dns)) |

`up` checks these before it asks. It warns you if nobody has approved the PR's CI yet: a build runs the PR's code on your machine.

The build log is at `~/.local/state/gh-dataverse-pr/pr-12345/build.log`. Everything the build creates stays out of `~/.m2` and `~/.docker`. `delete` removes it all except the Maven cache, which `gh dataverse-pr cache` shows and `gh dataverse-pr cache --clear` removes.

### Without the prompt

For scripts, answer yes up front:

```
gh dataverse-pr up 12345 --auto-approve
```

Warnings are still printed.

## Other repositories

To run a PR from a fork of Dataverse that has the same CI:

```
gh dataverse-pr --repo you/dataverse up 42
```

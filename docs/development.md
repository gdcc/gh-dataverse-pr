# Development and releases

## Layout

| Path | What |
| --- | --- |
| `gh-dataverse-pr` | The entry point `gh` runs: a POSIX `sh` launcher that finds Python 3.9+ and starts `dataverse_pr.cli` |
| `dataverse_pr/` | The tool, standard library only |
| `dataverse_pr/_vendor/` | PyYAML, vendored (see its README) |
| `tests/` | Unit tests |

## Run from a checkout

```
git clone https://github.com/gdcc/gh-dataverse-pr
cd gh-dataverse-pr
gh extension install .
```

`gh` links to the checkout, so your changes take effect right away. Undo with `gh extension remove dataverse-pr`.

## Test

```
python3 -m unittest discover -s tests -t .
```

CI runs them on the oldest supported Python (3.9) and the newest.

To see what the CI settings parser finds in an `action.yml`:

```
python3 -m dataverse_pr.ci_settings path/to/action.yml
```

## Commits

[Conventional Commits](https://www.conventionalcommits.org), one change per commit, each passing the tests.

## Releasing

`gh` installs this extension by cloning the repository, so a release is a tag. Users on the default install follow `main`; `gh extension install gdcc/gh-dataverse-pr --pin v1.2.3` pins a release. Programs that drive the tool read the version from `gh dataverse-pr contract`.

Releases are made by [release-please](https://github.com/googleapis/release-please) (`.github/workflows/release-please.yml`), from the [Conventional Commits](#commits) on `main`:

1. Every merge to `main` opens or updates a pull request named `chore(main): release X.Y.Z`. It bumps `version.txt` and `.release-please-manifest.json` and adds the release's notes to `CHANGELOG.md`. Following [Semantic Versioning](https://semver.org): `fix` commits bump the patch, `feat` commits the minor, a breaking change (`feat!:` or a `BREAKING CHANGE:` footer) the major.
1. When you want to release, merge that PR. release-please tags `vX.Y.Z` and publishes the GitHub release with the notes.
1. Check it installs:

   ```
   gh extension remove dataverse-pr
   gh extension install gdcc/gh-dataverse-pr --pin vX.Y.Z
   gh dataverse-pr contract
   gh dataverse-pr doctor
   ```

To release a version other than the one it worked out, add a `Release-As: X.Y.Z` footer to a commit on `main`.

A change to the `--json` output that isn't only an addition is a breaking change for programs: bump `CONTRACT` in `dataverse_pr/contract.py`, update [docs/contract.md](contract.md), and mark the commit breaking.

**One-time setup:** release-please opens its PR with the workflow's `GITHUB_TOKEN`. That needs *Settings → Actions → General → Allow GitHub Actions to create and approve pull requests* on this repository (and on the gdcc organization, if it restricts that). PRs opened with `GITHUB_TOKEN` don't start other workflows, so the tests don't run on the release PR; it only changes the version and the changelog, and every commit in it was tested on `main`.

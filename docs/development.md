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

`gh` installs this extension by cloning the repository, so a release is a tag. Users on the default install follow `main`; `gh extension install gdcc/gh-dataverse-pr --pin v1.2.3` pins a release.

1. Check `main` is green: `gh run list --branch main --limit 3`.
1. Pick the version with [Semantic Versioning](https://semver.org): `fix` commits bump the patch, `feat` commits the minor, breaking changes the major.
1. Tag and push:

   ```
   git switch main && git pull
   git tag -a v1.2.3 -m v1.2.3
   git push origin v1.2.3
   ```

1. Publish the release with notes generated from the commits since the last tag:

   ```
   gh release create v1.2.3 --verify-tag --generate-notes
   ```

1. Check it installs:

   ```
   gh extension remove dataverse-pr
   gh extension install gdcc/gh-dataverse-pr --pin v1.2.3
   gh dataverse-pr doctor
   ```

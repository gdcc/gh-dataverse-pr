# gh-dataverse-pr

Run any [Dataverse](https://github.com/IQSS/dataverse) pull request on your machine, using the Docker images its CI already built and tested. When you're done, remove every trace of it.

No clone, no build, no setup.

## Install

You need [`gh`](https://cli.github.com) (logged in), Docker with Compose, Python 3.9+, and `zstd`.

```
gh extension install gdcc/gh-dataverse-pr
```

## Use

```
gh dataverse-pr up 12345
```

When it says Dataverse is up, open <http://localhost:8080> and log in as `dataverseAdmin` / `admin1`.

When you're done, stop it (`down`) or remove it (`delete`):

```
gh dataverse-pr down 12345
gh dataverse-pr delete 12345
```

`down` stops the containers and keeps the data and images, so `up` brings the stack back in a minute. `delete` removes the containers, volumes, images and files `up` created, and nothing else; it shows what goes and asks first.

## Commands

| Command | What it does |
| --- | --- |
| `gh dataverse-pr up <PR>` | Start a PR's stack, or start a stopped one again. Accepts `12345`, `#12345` or the PR's URL. |
| `gh dataverse-pr up develop` | Start a branch's stack, from the images CI built for its latest commit. |
| `gh dataverse-pr down <PR or branch>` | Stop it, keeping its data, images and URL. |
| `gh dataverse-pr delete <PR or branch>` | Remove it and everything it left behind. Asks first; `--yes` doesn't. |
| `gh dataverse-pr status` | Show what's there and whether it's up or stopped. |
| `gh dataverse-pr doctor` | Check this machine is ready. `up` runs it for you. |

Scripts and other tools: add `--json` to `up`, `down`, `delete` or `status` for one JSON object on stdout, with a reason code when something fails. See [the contract](docs/contract.md).

## Good to know

- **Several stacks at once.** The first stack gets the compose file's ports (8080, 5432, 8983, ...). Another, such as `develop` beside a PR, gets each port 10000 higher (18080...); `up` and `status` print its URL. Each one needs about 6 GB of memory, and only one local build runs at a time.
- **No CI images?** CI keeps them for 7 days, and skips some PRs. `up` tells you why, and offers to build the images locally instead (30 to 45 minutes, needs a JDK and Maven). See [Building locally](docs/usage.md#building-locally).
- **Windows isn't supported.** Dataverse's Docker setup misbehaves there; `up` warns and asks first.
- **Running in a VM?** Use a bridged network adapter if you'll build locally. See [Container DNS](docs/troubleshooting.md#container-dns).

## Update

```
gh extension upgrade dataverse-pr
```

## More

- [Usage guide](docs/usage.md): every command, local builds, what `delete` removes
- [Troubleshooting](docs/troubleshooting.md): failed checks, ports, DNS, Apple Silicon
- [How it works](docs/how-it-works.md): where the images come from, CI settings, port claims
- [The `--json` contract](docs/contract.md): driving gh dataverse-pr from programs
- [Development and releases](docs/development.md)

## License

[Apache 2.0](LICENSE), like Dataverse.

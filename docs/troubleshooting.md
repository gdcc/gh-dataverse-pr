# Troubleshooting

Start with:

```
gh dataverse-pr doctor
```

Each ✗ line says what's wrong and how to fix it. ! lines are warnings: `up` still runs.

## `gh dataverse-pr`: unknown command

The extension isn't installed. Run `gh extension install gdcc/gh-dataverse-pr`.

## Python missing or too old

The launcher needs Python 3.9 or newer as `python3` or `python`, and says how to install it if there isn't one.

## Not logged in to GitHub

Downloading CI's images needs a logged-in `gh`, even for public repositories:

```
gh auth login
```

## A port is in use

The stack uses fixed ports: 8080 (Dataverse), 5432 (PostgreSQL), 8983 (Solr) and a few more. `doctor` names the port and what's using it. Usually it's:

- another PR's stack: `gh dataverse-pr status`, then `down` it
- your own Dataverse dev stack: stop it with `docker compose down`

## Not enough memory or disk

Dataverse, Solr and PostgreSQL together need about 6 GB of memory. On Docker Desktop, raise it under Settings → Resources.

To free disk space for Docker, `docker system df` shows what's using it.

## Container DNS

Local builds need containers to resolve names, to pull base images and install packages. `doctor` checks this, and `up` stops before a build if it fails:

```
✗ Container DNS: containers on Docker's default network can't resolve names
```

Running CI's images doesn't need this. Only building does.

**Cause:** containers ask your network's DNS server directly, over UDP. Some DNS servers only answer over TCP. Your host still works, because it falls back to TCP, so it looks like only Docker is broken.

**VMware VM on NAT** (the most common case): VMware's NAT DNS proxy doesn't answer over UDP. Fix it either way:

- Switch the VM's network adapter to **bridged** (VM → Settings → Network Adapter), then restart the VM's networking.
- Or restart the VMware NAT service on the host.

**Elsewhere:** find your DNS server with `resolvectl status`, then try it over UDP and over TCP:

```
nslookup example.com <dns-server>       # UDP
nslookup -vc example.com <dns-server>   # TCP
```

If only the second answers, something between you and that server drops DNS over UDP. Use another DNS server or fix the network.

Run `gh dataverse-pr doctor` again to confirm.

## Windows

Not supported. Dataverse's Docker setup misbehaves on Windows. `up` warns and asks before it goes on. Use a Linux machine or VM instead.

## Apple Silicon

CI builds images for `linux/amd64`. They run under emulation, so the stack starts slowly. It still works.

## S3 storage (LocalStack)

The LocalStack S3 stores need this line in `/etc/hosts`, as in CI:

```
127.0.0.1 localstack
```

## `up` was interrupted

Run `down` for the same PR. It cleans up after a failed or interrupted `up` too.

## `down` says something is left

It names what it couldn't remove. That's usually something still using an image. Stop that, then run `down` again.

## Still stuck

[Open an issue](https://github.com/gdcc/gh-dataverse-pr/issues) with the output of `gh dataverse-pr doctor`.

"""gh dataverse-pr: run a Dataverse pull request's (or branch's) CI-built containers locally, and remove them after."""
from __future__ import annotations

import argparse
import json
import re
import signal
import sys

from . import __version__, build, contract, doctor, github, stack, util, windows
from .util import DvprError, Key, ask, detail, fail, ok, require_programs, say, step


def pr_number(text: str) -> int:
    """12345, #12345 or https://github.com/IQSS/dataverse/pull/12345"""
    m = re.fullmatch(r"#?(\d+)|https://github\.com/[^/]+/[^/]+/pull/(\d+)(?:[/?#].*)?", text.strip())
    if not m:
        raise argparse.ArgumentTypeError(f"not a pull request number or URL: {text}")
    return int(m.group(1) or m.group(2))


def target(text: str) -> Key:
    """A pull request (see pr_number), or a branch by its name, such as develop."""
    try:
        return pr_number(text)
    except argparse.ArgumentTypeError:
        pass
    name = text.strip()
    # Git's own rules are looser, but this keeps names safe in API paths and refs
    if re.fullmatch(r"[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*", name) and ".." not in name and not name.startswith("-"):
        return name
    raise argparse.ArgumentTypeError(f"not a pull request number, URL or branch name: {text}")


JSON_HELP = ("print one JSON object on stdout for programs (docs/contract.md); "
             "never asks questions; the usual messages go to stderr")


# What a person, or a program reading --help, needs to know before using the commands. Keep it true:
# tools that drive this one read it instead of keeping their own notes.
EPILOG = """\
how it behaves:
  one stack         runs at a time, on the compose file's ports (Dataverse on 8080). up refuses
                    while another runs: Dataverse's test suites and sign-on reach Keycloak on
                    8090 and LocalStack on 4566 whatever port Dataverse is on, so a second
                    stack's logins and uploads would reach the first. Switch with down, then up.
  --beside          for emergencies only: up starts a second stack anyway, every port 10000
                    higher (18080...). Sign-on, S3 and the test suites then reach the other one.
  down              stops a stack, keeps its data and images, and frees all its ports; up
                    starts it again in about a minute, without downloading or building, on the
                    standard ports (a stack that ran with --beside moves back to them).
  delete            removes the stack, its data and its images. Locally built images take
                    30 to 45 minutes to build again; CI's can be downloaded for 7 days. It lists
                    what goes and asks first; --yes doesn't ask (and --json needs it).
  no CI images      (PRs from forks, expired artifacts): up --auto-approve builds them locally
                    from GitHub's merge commit (the PR's head if it has conflicts). One local
                    build runs at a time; a CI download beside it is fine.
  fresh database    every stack starts empty, bootstrapped with CI's settings.
  CI's commit       CI's images are of the PR merged into its base branch as it was when CI ran.
                    If the base branch has moved since, up says so and offers to build today's
                    merge commit locally; --build-locally builds locally whatever CI has.
  old commits       a commit older than CI's stack setup (merged or stale PRs) has no CI
                    settings: up stops before downloading or building. --base-settings uses
                    the base branch's instead; results may then differ from CI's.
  maven cache       local builds keep Maven's downloads in ~/.cache/gh-dataverse-pr, never
                    ~/.m2; `gh dataverse-pr cache` shows its size, --clear removes it.
  faster builds     a local build reuses CI's compiled classes when CI has them (PRs from
                    forks included), and another stack's base image when built from the same
                    files. It builds the base image for this machine's platform only.
  --json            one JSON object on stdout, for programs. `gh dataverse-pr contract` prints
                    the contract number; docs/contract.md in this tool's repository is the spec.

each command's own options: gh dataverse-pr <command> --help
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gh dataverse-pr",
        description="Start a Dataverse pull request's Docker images, the ones its CI built and tested, "
                    "on this machine. Stop them with down; remove every trace of them with delete.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--repo", default=github.DEFAULT_REPO, help="repository (default: %(default)s)")
    sub = parser.add_subparsers(dest="command", metavar="command")
    sub.required = True

    p = sub.add_parser("up", help="start a PR's or branch's stack from its CI artifact, or a local build")
    p.add_argument("pr", type=target, metavar="target",
                   help="pull request number or URL, or a branch name such as develop")
    p.add_argument("--auto-approve", action="store_true",
                   help="answer yes to up's questions (building locally when CI has no images); "
                        "warnings are still shown")
    p.add_argument("--replace", action="store_true",
                   help="remove a stack this target left behind by a run that didn't finish, then start")
    p.add_argument("--build-locally", action="store_true",
                   help="build the images on this machine from today's commit, even when CI has images; "
                        "up also offers this when CI's are older than today's merge commit")
    p.add_argument("--base-settings", action="store_true",
                   help="if the commit is older than CI's stack setup (no start-dataverse-stack action), "
                        "start it with the base branch's CI settings anyway; results may differ from CI's. "
                        "--auto-approve doesn't cover this")
    p.add_argument("--beside", action="store_true",
                   help="for emergencies: start next to a running stack, on ports 10000 up. Sign-on, S3 "
                        "and the test suites then reach the other stack (Keycloak 8090, LocalStack 4566)")
    p.add_argument("--json", action="store_true", help=JSON_HELP)
    p = sub.add_parser("down", help="stop a PR's or branch's stack, keeping its data and images: up starts it again")
    p.add_argument("pr", type=target, metavar="target",
                   help="pull request number or URL, or a branch name such as develop")
    p.add_argument("--json", action="store_true", help=JSON_HELP)
    p = sub.add_parser("delete", help="remove a PR's or branch's stack and everything it left behind, "
                                      "images included; asks first")
    p.add_argument("pr", type=target, metavar="target",
                   help="pull request number or URL, or a branch name such as develop")
    p.add_argument("--yes", action="store_true", help="don't ask; needed with --json")
    p.add_argument("--json", action="store_true", help=JSON_HELP)
    p = sub.add_parser("status", help="list the stacks on this machine")
    p.add_argument("--json", action="store_true", help=JSON_HELP)
    p = sub.add_parser("cache", help="show the Maven downloads kept between local builds; --clear removes them")
    p.add_argument("--clear", action="store_true", help="remove the cache (asks first; the next build downloads again)")
    p.add_argument("--yes", action="store_true", help="don't ask; needed with --json")
    p.add_argument("--json", action="store_true", help=JSON_HELP)
    sub.add_parser("doctor", help="check this machine has everything up needs (up runs this itself)")
    sub.add_parser("contract", help="print the version of the --json contract (docs/contract.md)")
    return parser


def run_doctor(repo: str) -> bool:
    """The machine's requirements are the same for every PR. Only the ports come from the compose file,
    which a PR can change; `up` checks those against the PR's own compose file."""
    step("Checking this machine")
    checks = doctor.run_checks(repo, "develop", "develop", stack.state_root())
    # Only local builds need container DNS, so here it's a warning, not a failure
    dns = doctor.check_container_dns()
    if dns.result == doctor.FAIL:
        dns.result = doctor.WARN
    passed = doctor.report(checks + [dns], verbose=True)
    say("")
    (ok if passed else fail)("Ready." if passed else "Not ready: fix the ✗ lines above.")
    return passed


def _interrupt(signum, frame):
    raise KeyboardInterrupt


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    # A closed terminal or `kill` stops up the way Ctrl-C does, so its cleanup still runs: what a build
    # left in Docker is recorded for `down`, and the person's own images are put back.
    signal.signal(signal.SIGTERM, _interrupt)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, _interrupt)
    out = contract.JsonOut()
    if getattr(args, "json", False):
        out.activate()
        util.NON_INTERACTIVE = True
    the_target = getattr(args, "pr", None)
    try:
        if args.command == "contract":
            print(json.dumps({"contract": contract.CONTRACT, "version": __version__,
                              "reasons": sorted(contract.REASONS)}))
            return 0
        if args.command == "status":
            if out.active:
                out.emit({"ok": True, "stacks": stack.status_data()})
            else:
                stack.status()
            return 0
        if args.command == "cache":
            path = build.maven_repo()
            size = build.dir_size(path)
            if args.clear and size:
                say(f"The Maven cache at {path} holds {size / 1e9:.1f} GB: the next local build downloads it again.")
                if not ask("Clear it?", auto_approve=args.yes, flag="--yes"):
                    raise DvprError("Nothing was cleared.", code="needs_confirmation", hint="Pass --yes to clear it.")
                stack.clear_cache()
                ok("Cleared")
                size = 0
            elif not args.clear:
                say(f"{path}: {size / 1e9:.1f} GB of Maven downloads, kept between local builds")
                detail("gh dataverse-pr cache --clear removes it")
            out.emit({"ok": True, "path": str(path), "bytes": size})
            return 0
        if args.command == "doctor":
            return 0 if run_doctor(args.repo) else 1
        if args.command == "up":
            # Programs can't answer questions: the Windows warning is shown, and a yes is only assumed
            # with --auto-approve, as for a person.
            if not windows.confirm(auto_approve=args.auto_approve):
                say("Not starting.")
                out.emit(contract.failure(the_target, "error", "Not starting: declined the Windows warning."))
                return 1
            try:
                already = stack.is_up(stack.State.load(args.pr))
                state = stack.up(args.repo, args.pr, auto_approve=args.auto_approve, replace=args.replace,
                                 base_settings=args.base_settings, build_locally=args.build_locally,
                                 beside=args.beside)
            except stack.Declined as e:
                say(e.message)
                out.emit(contract.failure(the_target, e.code, e.message, e.hint))
                return 1
            except KeyboardInterrupt:
                say(f"\nInterrupted. Remove what was started with: gh dataverse-pr delete {args.pr}")
                out.emit(contract.failure(the_target, "interrupted", "Interrupted before the stack was ready.",
                                          f"Remove what was started with: gh dataverse-pr delete {args.pr}"))
                return contract.EXIT_INTERRUPTED
            out.emit({"ok": True, "already_up": already, **stack.describe(state)})
        elif args.command == "down":
            require_programs("docker")
            state = stack.down(args.repo, args.pr)
            out.emit({"ok": True, **stack.describe(state)})
        elif args.command == "delete":
            require_programs("docker")
            doomed = stack.what_delete_removes(args.pr)
            if doomed:
                say(f"delete removes {util.label(args.pr)}:")
                for line in doomed:
                    detail(line)
                if not ask(f"Delete {util.label(args.pr)}? To keep it, use down instead.", auto_approve=args.yes, flag="--yes"):
                    raise DvprError("Nothing was deleted.", code="needs_confirmation",
                                    hint=f"Pass --yes to delete, or stop it and keep it with: gh dataverse-pr down {args.pr}")
            stack.delete(args.repo, args.pr)
            out.emit({"ok": True, "target": the_target})
    except DvprError as e:
        fail(e.message)
        if e.hint:
            detail(e.hint)
        out.emit(contract.failure(the_target, e.code or "error", e.message, e.hint))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

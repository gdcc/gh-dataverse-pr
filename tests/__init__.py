"""The tests never reach the real machine's GitHub login, Docker or stacks.

This runs before any test module is imported, so it covers every way of running them
(python3 -m unittest discover -s tests -t ., one module, CI). It points everything the tool could
act on at an empty directory deleted when the run ends:

  - gh: no token in the environment and an empty GH_CONFIG_DIR, so gh is logged out
  - Docker: DOCKER_HOST is a socket that doesn't exist, so an unmocked docker command fails instead
    of removing a real container
  - the tool's state (XDG_STATE_HOME), HOME and its config, so no real stack's state is read or deleted

A test that forgets to mock a command then fails, rather than acting on this machine.
"""
import atexit
import os
import shutil
import tempfile

_SANDBOX = tempfile.mkdtemp(prefix="gh-dataverse-pr-tests-")
atexit.register(shutil.rmtree, _SANDBOX, True)

for _name in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN", "GH_HOST", "DOCKER_CONTEXT"):
    os.environ.pop(_name, None)
for _name, _sub in (("HOME", "home"), ("GH_CONFIG_DIR", "gh"), ("DOCKER_CONFIG", "docker"),
                    ("XDG_STATE_HOME", "state"), ("XDG_CONFIG_HOME", "config"), ("XDG_CACHE_HOME", "cache")):
    os.environ[_name] = os.path.join(_SANDBOX, _sub)
    os.makedirs(os.environ[_name], exist_ok=True)
os.environ["DOCKER_HOST"] = "unix://" + os.path.join(_SANDBOX, "no-docker.sock")

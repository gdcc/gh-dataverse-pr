"""The settings CI applies to its Dataverse stack, read from IQSS/dataverse's start-dataverse-stack action.

The values sit inside the Bash of two `run:` steps, not in YAML fields, so after parsing the YAML
this module picks them out of those scripts with patterns. That is known technical debt: if a step is
renamed or rewritten so the patterns find nothing, parse() fails loudly instead of starting a stack
with missing settings. A scheduled check in this repo runs it against IQSS/dataverse's develop branch.

Run as `python3 -m dataverse_pr.ci_settings action.yml` to print what it finds.
"""
from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass

from ._vendor import yaml
from .util import DvprError

ACTION_PATH = ".github/actions/start-dataverse-stack/action.yml"
START_STEP = "Start Dataverse stack"
SETTINGS_STEP = "Configure Dataverse API Settings"

# -Ddataverse.foo.bar=value on the `mvn -Pct docker:start` line. JAVA_AGENTS is passed the same way
# but isn't a dataverse.* property: it's the JaCoCo agent, which only CI's coverage needs.
FLAG = re.compile(r"-D(dataverse\.[\w.-]+)=(\S+)")
# [":SettingName"]="value" in the `declare -A settings=(...)` array
SETTING = re.compile(r'\[\s*"(:\w+)"\s*\]\s*=\s*"([^"]*)"')


@dataclass
class CISettings:
    # Maven properties given to `mvn -Pct docker:start`
    maven_properties: dict[str, str]
    # Database settings PUT to /api/admin/settings/<name> once Dataverse is up
    admin_settings: dict[str, str]


HINT = ("CI changed how it configures the stack, so this tool can no longer read the settings. "
        "Update the patterns in dataverse_pr/ci_settings.py to match.")


class CISettingsError(DvprError):
    def __init__(self, message: str) -> None:
        super().__init__(message, hint=HINT)


def _step_script(action: dict, name: str) -> str:
    try:
        steps = action["runs"]["steps"]
    except (KeyError, TypeError):
        raise CISettingsError(f"{ACTION_PATH} has no runs.steps list.") from None
    for step in steps:
        if isinstance(step, dict) and step.get("name") == name:
            script = step.get("run")
            if not isinstance(script, str):
                raise CISettingsError(f'Step "{name}" in {ACTION_PATH} has no run: script.')
            return script
    raise CISettingsError(f'{ACTION_PATH} has no step named "{name}".')


def parse(text: str) -> CISettings:
    try:
        action = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise CISettingsError(f"{ACTION_PATH} isn't valid YAML: {e}") from None

    props = dict(FLAG.findall(_step_script(action, START_STEP)))
    settings = dict(SETTING.findall(_step_script(action, SETTINGS_STEP)))

    if not props:
        raise CISettingsError(f'Found no -Ddataverse.* properties in step "{START_STEP}" of {ACTION_PATH}.')
    if not settings:
        raise CISettingsError(f'Found no [":Setting"]="value" pairs in step "{SETTINGS_STEP}" of {ACTION_PATH}.')
    return CISettings(maven_properties=props, admin_settings=settings)


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: python3 -m dataverse_pr.ci_settings <action.yml>", file=sys.stderr)
        return 2
    with open(argv[0], encoding="utf-8") as f:
        text = f.read()
    try:
        found = parse(text)
    except CISettingsError as e:
        print(f"error: {e.message}\n{HINT}", file=sys.stderr)
        return 1
    print(json.dumps({"maven_properties": found.maven_properties,
                      "admin_settings": found.admin_settings}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

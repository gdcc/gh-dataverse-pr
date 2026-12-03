# Vendored dependencies

The extension runs from its git checkout with no install step, so its few dependencies live here.

| Package | Version | Source | License |
|---|---|---|---|
| PyYAML | 6.0.2 | `pyyaml-6.0.2.tar.gz` from PyPI, sha256 `d584d9ec91ad65861cc08d42e834324ef890a082e591037abe114850ff7bbc3e` | MIT, see `yaml/LICENSE` |

PyYAML is the pure-Python part of `lib/yaml/`, unmodified, without `cyaml.py`. That module imports the optional C extension as `yaml._yaml`, which could pick up a different PyYAML installed on the system. Without it, PyYAML uses its pure-Python parser.

To update: download the new sdist, copy `lib/yaml/*.py` and `LICENSE` here, delete `cyaml.py`, and update this table.

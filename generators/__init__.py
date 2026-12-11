"""Source-data generators, one package per domain (retail, banking, ...).

Every generator is a package generators/<name>/ that follows the same contract, so the kickoff notebook
and the nightly job can drive any of them without knowing which industry they simulate:

    cli.main(argv)       backfill --start --end | daily --date, plus --output --systems --scale --seed --schema-version
                         (the same arguments as the retail simulator)
    config.SYSTEMS       the source systems it can deliver; each one becomes <output>/<system>/<table>/load_date=.../

A domain config (config/domains/<domain>.yml) picks its generator with the `generator:` key.
Shared building blocks (keyed RNG, chaos, writers, US calendar, CLI, day loop) live in generators/core/.
Every domain's history starts on 2025-01-01 and its world ends on 2027-12-31.
"""

from __future__ import annotations

# importlib - imports a module by its name given as a string, so only the chosen generator gets loaded.
import importlib
from collections.abc import Callable
from types import ModuleType

# Registered generators: name used in `generator:` -> package. A new domain = a new line here.
GENERATORS = {
    "retail": "generators.retail",
    "banking": "generators.banking",
    "energy": "generators.energy",
    "telco": "generators.telco",
}


def _package(name: str) -> str:
    if name not in GENERATORS:
        raise ValueError(f"Unknown generator {name!r}, available: {sorted(GENERATORS)}")
    return GENERATORS[name]


def generator_cli(name: str) -> Callable[[list[str]], int]:
    """The generator's main(argv) - the same call as the simulator command line."""
    module: ModuleType = importlib.import_module(f"{_package(name)}.cli")
    return module.main


def generator_systems(name: str) -> tuple[str, ...]:
    """Source systems the generator can deliver."""
    return importlib.import_module(f"{_package(name)}.config").SYSTEMS


def check_domain(name: str, source_systems: tuple[str, ...]) -> None:
    """Fails fast when the domain config lists a system its generator does not deliver.

    Otherwise the bootstrap would create a landing volume and a bronze schema that stay empty forever.
    """
    unknown = sorted(set(source_systems) - set(generator_systems(name)))
    if unknown:
        raise ValueError(
            f"Generator {name!r} does not deliver systems {unknown}, it delivers {generator_systems(name)}"
        )

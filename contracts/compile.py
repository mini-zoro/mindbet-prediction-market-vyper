#!/usr/bin/env python3
"""Compile all MindBet Vyper contracts into JSON build artifacts.

Discovers `.vy` source files under `vyper-version/contracts/src/` and
`vyper-version/contracts/src/mocks/`, invokes the Vyper compiler, and writes
structured JSON artifacts to `vyper-version/contracts/build/<ContractName>.json`.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any


CONTRACTS_DIR = Path(__file__).resolve().parent
SRC_DIR = CONTRACTS_DIR / "src"
MOCKS_DIR = SRC_DIR / "mocks"
BUILD_DIR = CONTRACTS_DIR / "build"


def find_vyper_binary() -> str:
    """Locate the `vyper` CLI binary, preferring the active Python environment."""
    venv_candidate = Path(sys.executable).resolve().parent / "vyper"
    if venv_candidate.is_file():
        return str(venv_candidate)

    project_venv = CONTRACTS_DIR.parent / ".venv" / "bin" / "vyper"
    if project_venv.is_file():
        return str(project_venv)

    found = shutil.which("vyper")
    if found:
        return found

    raise FileNotFoundError(
        "Could not locate `vyper` binary. Activate vyper-version/.venv or install vyper==0.4.3."
    )


def discover_sources(explicit_files: list[str] | None = None) -> list[Path]:
    """Return sorted `.vy` source paths from `src/` and `src/mocks/`."""
    if explicit_files:
        sources: list[Path] = []
        for raw in explicit_files:
            path = Path(raw)
            if not path.is_absolute():
                path = (CONTRACTS_DIR / path).resolve()
            if not path.is_file():
                raise FileNotFoundError(f"Source file not found: {raw}")
            sources.append(path)
        return sorted(sources)

    sources = []
    if SRC_DIR.is_dir():
        sources.extend(sorted(SRC_DIR.glob("*.vy")))
    if MOCKS_DIR.is_dir():
        sources.extend(sorted(MOCKS_DIR.glob("*.vy")))
    return sources


def bytecode_size(hex_str: str) -> int:
    if not hex_str:
        return 0
    cleaned = hex_str[2:] if hex_str.startswith("0x") else hex_str
    return len(cleaned) // 2


def compile_contract(
    vyper_bin: str,
    source_path: Path,
    evm_version: str | None = None,
) -> dict[str, Any]:
    """Compile a single `.vy` contract using `vyper -f combined_json`."""
    cmd = [
        vyper_bin,
        "-f",
        "combined_json",
        "--path",
        str(SRC_DIR),
    ]
    if evm_version:
        cmd.extend(["--evm-version", evm_version])
    cmd.append(str(source_path))

    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        err_text = (proc.stderr or proc.stdout or "unknown compiler error").strip()
        raise RuntimeError(err_text)

    combined = json.loads(proc.stdout)
    version = combined.get("version", "unknown")

    contract_payload: dict[str, Any] | None = None
    for key, value in combined.items():
        if key != "version" and isinstance(value, dict):
            contract_payload = value
            break

    if contract_payload is None:
        raise RuntimeError(f"Unexpected combined_json output for {source_path}")

    try:
        rel_source = str(source_path.resolve().relative_to(CONTRACTS_DIR))
    except ValueError:
        rel_source = str(source_path)

    return {
        "contractName": source_path.stem,
        "sourcePath": rel_source,
        "compiler": "vyper",
        "version": version,
        "abi": contract_payload.get("abi", []),
        "bytecode": contract_payload.get("bytecode", "0x"),
        "bytecode_runtime": contract_payload.get("bytecode_runtime", "0x"),
        "method_identifiers": contract_payload.get("method_identifiers", {}),
    }


def print_summary(rows: list[tuple[str, str, str, int, int, int]]) -> None:
    headers = ("Contract", "Source", "Status", "Init (B)", "Runtime (B)", "ABI")
    widths = [
        max(len(headers[0]), *(len(r[0]) for r in rows)),
        max(len(headers[1]), *(len(r[1]) for r in rows)),
        max(len(headers[2]), *(len(r[2]) for r in rows)),
        max(len(headers[3]), *(len(str(r[3])) for r in rows)),
        max(len(headers[4]), *(len(str(r[4])) for r in rows)),
        max(len(headers[5]), *(len(str(r[5])) for r in rows)),
    ]
    sep = "+-" + "-+-".join("-" * w for w in widths) + "-+"
    fmt = (
        f"| {{:<{widths[0]}}} | {{:<{widths[1]}}} | {{:<{widths[2]}}} "
        f"| {{:>{widths[3]}}} | {{:>{widths[4]}}} | {{:>{widths[5]}}} |"
    )
    print(sep)
    print(fmt.format(*headers))
    print(sep)
    for row in rows:
        print(fmt.format(*row))
    print(sep)


def main() -> int:
    parser = argparse.ArgumentParser(description="Compile MindBet Vyper contracts.")
    parser.add_argument(
        "files",
        nargs="*",
        help="Optional specific `.vy` files to compile (defaults to src/ and src/mocks/).",
    )
    parser.add_argument(
        "--clean",
        action="store_true",
        help="Remove existing JSON artifacts in build/ before compiling.",
    )
    parser.add_argument(
        "--evm-version",
        default=None,
        help="Optional EVM version override passed to `vyper --evm-version`.",
    )
    args = parser.parse_args()

    try:
        vyper_bin = find_vyper_binary()
        sources = discover_sources(args.files or None)
    except FileNotFoundError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if not sources:
        print(
            f"Error: No .vy files found in {SRC_DIR} or {MOCKS_DIR}.",
            file=sys.stderr,
        )
        return 1

    if args.clean and BUILD_DIR.exists():
        shutil.rmtree(BUILD_DIR)
    BUILD_DIR.mkdir(parents=True, exist_ok=True)

    rows: list[tuple[str, str, str, int, int, int]] = []
    errors: list[tuple[Path, str]] = []
    seen_names: dict[str, Path] = {}

    for src in sources:
        name = src.stem
        try:
            rel = str(src.resolve().relative_to(CONTRACTS_DIR))
        except ValueError:
            rel = str(src)

        if name in seen_names:
            msg = f"Duplicate contract name {name} ({seen_names[name]} and {src})"
            errors.append((src, msg))
            rows.append((name, rel, "FAIL", 0, 0, 0))
            continue
        seen_names[name] = src

        try:
            artifact = compile_contract(vyper_bin, src, evm_version=args.evm_version)
            out_path = BUILD_DIR / f"{name}.json"
            out_path.write_text(json.dumps(artifact, indent=2) + "\n", encoding="utf-8")
            rows.append(
                (
                    name,
                    rel,
                    "OK",
                    bytecode_size(artifact["bytecode"]),
                    bytecode_size(artifact["bytecode_runtime"]),
                    len(artifact["abi"]),
                )
            )
        except Exception as exc:  # noqa: BLE001
            errors.append((src, str(exc)))
            rows.append((name, rel, "FAIL", 0, 0, 0))

    print_summary(rows)

    if errors:
        print(f"\nCompilation failed for {len(errors)}/{len(sources)} contract(s):", file=sys.stderr)
        for src, err in errors:
            print(f"\n--- {src} ---\n{err}", file=sys.stderr)
        return 1

    print(f"Compiled {len(sources)} Vyper contract(s) into {BUILD_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

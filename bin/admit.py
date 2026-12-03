#!/usr/bin/env python3
"""Run one admit stage against a Ravencoin candidate tree and record the result.

A passing record is the exit code of that stage only. It does not imply that
earlier stages passed.
"""

import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

PROTOCOL_ROOT = Path(__file__).resolve().parents[1]
STAGES = ("version-bits", "unit", "functional", "persistent")


def load_json(path):
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def git_head(path):
    git_entry = path / ".git"
    if not git_entry.exists():
        return None
    result = subprocess.run(
        ["git", "-C", str(path), "rev-parse", "HEAD"],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def run_commands(commands, cwd, env=None):
    codes = []
    tails = []
    for cmd in commands:
        completed = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=env,
            check=False,
            capture_output=True,
            text=True,
        )
        codes.append(completed.returncode)
        combined = (completed.stdout or "") + (completed.stderr or "")
        tails.append(combined[-8000:])
        sys.stdout.write(combined)
    exit_code = 0 if codes and all(code == 0 for code in codes) else 1
    return codes, exit_code, tails


def write_record(suite_id, stage, source, command, exit_code, extra):
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    record = {
        "suite": suite_id,
        "stage": stage,
        "time_utc": stamp,
        "source": str(source),
        "source_commit": git_head(source),
        "protocol_commit": git_head(PROTOCOL_ROOT),
        "command": command,
        "exit_code": exit_code,
        "passed": exit_code == 0,
    }
    record.update(extra)
    out_dir = PROTOCOL_ROOT / "results"
    out_dir.mkdir(exist_ok=True)
    out_path = out_dir / f"{stamp}-{suite_id}-{stage}.json"
    out_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(f"record: {out_path}")
    print(f"passed: {record['passed']}")
    return exit_code


def stage_version_bits(source):
    checker = PROTOCOL_ROOT / "bin" / "check_version_bits.py"
    chainparams = source / "src" / "chainparams.cpp"
    if not chainparams.is_file():
        return [str(chainparams)], 1, {"error": "missing chainparams.cpp"}
    codes, exit_code, tails = run_commands(
        [[sys.executable, str(checker), str(chainparams)]],
        source,
    )
    return [sys.executable, str(checker), str(chainparams)], exit_code, {
        "command_exit_codes": codes,
        "output_tail": tails,
    }


def stage_unit(source, suite):
    binary = source / "src" / "test" / "test_raven"
    names = suite.get("unit") or []
    if not binary.is_file():
        return [str(binary)], 1, {"error": "missing test_raven"}
    if not names:
        return [], 1, {"error": "suite lists no unit tests"}
    commands = [[str(binary), f"--run_test={name}"] for name in names]
    codes, exit_code, tails = run_commands(commands, source)
    return commands, exit_code, {"command_exit_codes": codes, "output_tail": tails}


def stage_functional(source, suite):
    relatives = suite.get("functional") or []
    if not relatives:
        return [], 1, {"error": "suite lists no functional tests"}
    commands = []
    for relative in relatives:
        script = source / relative
        if not script.is_file():
            return [str(script)], 1, {"error": "missing functional test"}
        commands.append([sys.executable, str(script)])
    codes, exit_code, tails = run_commands(commands, source)
    return commands, exit_code, {"command_exit_codes": codes, "output_tail": tails}


def stage_persistent(source, suite, reset_reason):
    chain = load_json(PROTOCOL_ROOT / "chains" / f"{suite['chain']}.json")
    if not chain.get("allow_persistent", False):
        return ["refused", chain["id"]], 1, {"error": "chain closed", "chain": chain["id"]}
    script = source / suite["persistent"]["script"]
    if not script.is_file():
        return [str(script)], 1, {"error": "missing persistent runner", "chain": chain["id"]}
    datadir = Path(chain["datadir"])
    if reset_reason and datadir.exists():
        shutil.rmtree(datadir)
    datadir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env[suite["persistent"]["datadir_env"]] = str(datadir)
    env["P2AH_SKIP_BUILD"] = "1"
    env["P2AH_STRESS_ROUNDS"] = "1"
    codes, exit_code, tails = run_commands([["bash", str(script)]], source, env=env)
    return ["bash", str(script)], exit_code, {
        "command_exit_codes": codes,
        "output_tail": tails,
        "chain": chain["id"],
        "datadir": str(datadir),
        "reset_reason": reset_reason,
    }


def main(argv):
    parser = argparse.ArgumentParser(description="Admit one stage of a Ravencoin candidate")
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--suite", required=True)
    parser.add_argument("--stage", required=True, choices=STAGES)
    parser.add_argument("--reset-chain", action="store_true")
    parser.add_argument("--reset-reason", default="")
    args = parser.parse_args(argv)
    source = args.source.resolve()
    suite_path = PROTOCOL_ROOT / "suites" / f"{args.suite}.json"
    if not suite_path.is_file():
        print(f"unknown suite {args.suite}", file=sys.stderr)
        return 2
    if args.reset_chain and not args.reset_reason.strip():
        print("--reset-chain requires --reset-reason", file=sys.stderr)
        return 2
    if args.reset_chain and args.stage != "persistent":
        print("--reset-chain applies only to the persistent stage", file=sys.stderr)
        return 2
    suite = load_json(suite_path)
    if args.stage == "version-bits":
        command, code, extra = stage_version_bits(source)
    elif args.stage == "unit":
        command, code, extra = stage_unit(source, suite)
    elif args.stage == "functional":
        command, code, extra = stage_functional(source, suite)
    else:
        command, code, extra = stage_persistent(source, suite, args.reset_reason.strip())
    return write_record(args.suite, args.stage, source, command, code, extra)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

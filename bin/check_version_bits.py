#!/usr/bin/env python3
"""Fail if one chainparams network assigns the same BIP9 bit twice.

Usage:
  check_version_bits.py path/to/chainparams.cpp
  check_version_bits.py --self-test
"""

import re
import sys
from pathlib import Path

CLASS_RE = re.compile(r"^class (C\w+Params)\b", re.M)
BIT_RE = re.compile(
    r"consensus\.vDeployments\[Consensus::(DEPLOYMENT_\w+)\]\.bit\s*=\s*(\d+)\s*;"
)

COLLISION_FIXTURE = """
class CMainParams : public CChainParams {
    consensus.vDeployments[Consensus::DEPLOYMENT_P2AH].bit = 12;
    consensus.vDeployments[Consensus::DEPLOYMENT_MINEABLE].bit = 12;
};
class CRegTestParams : public CChainParams {
    consensus.vDeployments[Consensus::DEPLOYMENT_P2AH].bit = 14;
};
"""


def networks(text):
    matches = list(CLASS_RE.finditer(text))
    chunks = []
    for i, match in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        chunks.append((match.group(1), text[match.start() : end]))
    return chunks


def collisions(text):
    """Return (report_lines, failed)."""
    found = networks(text)
    if not found:
        return (["no C*Params class found"], True)
    lines = []
    failed = False
    for name, chunk in found:
        seen = {}
        for deployment, bit_text in BIT_RE.findall(chunk):
            seen.setdefault(int(bit_text), []).append(deployment)
        if not seen:
            lines.append(f"{name}: no deployment bits")
            failed = True
            continue
        lines.append(f"{name}:")
        for bit in sorted(seen):
            deps = seen[bit]
            mark = ""
            if len(deps) > 1:
                mark = " COLLISION"
                failed = True
            lines.append(f"  bit {bit}: {', '.join(deps)}{mark}")
    return lines, failed


def self_test():
    ok_text = COLLISION_FIXTURE.replace(
        "consensus.vDeployments[Consensus::DEPLOYMENT_MINEABLE].bit = 12;",
        "consensus.vDeployments[Consensus::DEPLOYMENT_MINEABLE].bit = 15;",
    )
    _, ok_failed = collisions(ok_text)
    _, bad_failed = collisions(COLLISION_FIXTURE)
    _, empty_failed = collisions("no classes here")
    if ok_failed or not bad_failed or not empty_failed:
        print("self-test failed", file=sys.stderr)
        return 1
    print("self-test passed")
    return 0


def main(argv):
    if len(argv) == 2 and argv[1] == "--self-test":
        return self_test()
    if len(argv) != 2:
        print(f"usage: {argv[0]} chainparams.cpp | --self-test", file=sys.stderr)
        return 2
    path = Path(argv[1])
    lines, failed = collisions(path.read_text(encoding="utf-8", errors="replace"))
    print(f"file: {path}")
    print("\n".join(lines))
    if failed:
        print("RESULT fail")
        return 1
    print("RESULT pass")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

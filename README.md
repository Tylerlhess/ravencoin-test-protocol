# Ravencoin test protocol

Independent admit runner and chain tester for Ravencoin release candidates. It does not live inside the node repository, so a consensus change and the decision to accept it are separate commits.

## Test the release chain

The shared test chain for the Ravencoin 4.8 release build (`release_4.8.0` at `641c163f7`) is live:

- Explorer, test log and release progress: https://badguyty.com
- P2P seed: `badguyty.com:18444`
- Public RPC: `https://rvn.llm.badguyty.com/rpc` (read and broadcast) and faucet `https://rvn.llm.badguyty.com/faucet`

Start with [`prompts/HOWTO.md`](prompts/HOWTO.md). `bin/rvn-chain-tester` runs 102 functional cases across RIP-25, protected assets, P2AH, mineable assets, restricted assets, messaging, rewards and generic transaction rules. `--mode private` runs all of them on a throwaway regtest node; shared mode runs the network cases on the live chain, can submit every transaction through the public RPC (`--rpc-url`), and uploads its report to the explorer, where each case is checked against the chain (`--explorer-url`). The cases live in `lib/rvntester/`. [`prompts/release-chain-agent.md`](prompts/release-chain-agent.md) is the same procedure written for an agent.

## Admit runner

```bash
python3 bin/check_version_bits.py /opt/Ravencoin/src/chainparams.cpp
python3 bin/admit.py --source /opt/Ravencoin --suite p2ah --stage version-bits
python3 bin/admit.py --source /opt/Ravencoin --suite p2ah --stage unit
```

Rules for stages, records, and chain reset are in `PROTOCOL.md`. Program rules are in `/home/tyler/ravencoin-program/CHARTER.md`.

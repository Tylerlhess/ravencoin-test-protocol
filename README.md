# Ravencoin test protocol

Independent admit runner and chain tester for Ravencoin release candidates. It does not live inside the node repository, so a consensus change and the decision to accept it are separate commits.

## Test the release chain

The shared test chain for the Ravencoin 5.0.1 release candidate (`release_5.0.1-fixes` at `379eb95af`) is live:

- Explorer, test log and release progress: https://badguyty.com
- P2P seed: `badguyty.com:18444`
- Public RPC: `https://rvn.llm.badguyty.com/rpc` (read and broadcast) and faucet `https://rvn.llm.badguyty.com/faucet`

Start with [`prompts/HOWTO.md`](prompts/HOWTO.md). `bin/rvn-chain-tester` runs 157 functional cases across RIP-25, protected assets, post-quantum asset pins, P2AH, every asset holder form, mineable assets, restricted assets, messaging, rewards and generic transaction rules. `--mode private` runs all of them on a throwaway regtest node; shared mode runs the network cases on the live chain, can submit every transaction through the public RPC (`--rpc-url`), and uploads its report to the explorer, where each case is checked against the chain (`--explorer-url`). The cases live in `lib/rvntester/`. [`prompts/release-chain-agent.md`](prompts/release-chain-agent.md) is the same procedure written for an agent.

## Admit runner

```bash
python3 bin/check_version_bits.py /opt/Ravencoin/src/chainparams.cpp
python3 bin/admit.py --source /opt/Ravencoin --suite p2ah --stage version-bits
python3 bin/admit.py --source /opt/Ravencoin --suite p2ah --stage unit
```

Rules for stages, records, and chain reset are in `PROTOCOL.md`. Program rules are in `/home/tyler/ravencoin-program/CHARTER.md`.

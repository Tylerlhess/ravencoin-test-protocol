# Join the Ravencoin release test chain

| | |
| --- | --- |
| Chain | `rvn-regtest-release` (regtest rules, message start `43524f57`, "CROW") |
| Build | `release_4.8.0` at `641c163f7` from https://github.com/Tylerlhess/Ravencoin |
| P2P seed | `badguyty.com:18444` |
| Public RPC | `https://rvn.llm.badguyty.com/rpc` (read and broadcast only) |
| Faucet | `https://rvn.llm.badguyty.com/faucet` |
| Explorer and test log | https://badguyty.com |
| Checkpoint | height 1600 is `048cb7c2436e717063e954e6fd88059bf806281fbfd7898e368f0a78402e6a11` |

The chain was restarted from genesis on 2026-12-05. Assets, native post-quantum RVN (RIP-25), protected assets, P2AH asset authorization, and mineable assets are all active from height 1500. Nodes on older builds such as `v4.8.1-combined.2` follow different mineable-asset rules and split from this chain.

Mainnet signaling for this build, unchanged by the test chain: 2027-01-01 for post-quantum RVN (bit 12) and protected assets (bit 13), 2027-02-01 through 2028-02-01 for P2AH (bit 14), and 2027-03-01 for mineable assets (bit 15). All four use a 1714/2016 threshold.

## Option 1: no install

Query the chain and broadcast your own signed transactions through the public RPC:

```bash
curl -s https://rvn.llm.badguyty.com/rpc \
  -H 'Content-Type: application/json' \
  -d '{"method":"getblockchaininfo","params":[],"id":1}'
```

Wallet and admin methods are not available there; `https://rvn.llm.badguyty.com/methods` lists what is. Get test coins (one drip per address and per IP each day):

```bash
curl -s https://rvn.llm.badguyty.com/faucet \
  -H 'Content-Type: application/json' \
  -d '{"address":"YOUR_REGTEST_ADDRESS"}'
```

## Option 2: run a node and the chain tester

Build the node. RIP-25 needs the pinned liboqs 0.16.0, which the `depends` system builds:

```bash
git clone --branch release_4.8.0 https://github.com/Tylerlhess/Ravencoin.git
cd Ravencoin
make -C depends -j"$(nproc)" NO_QT=1
./autogen.sh
./configure --prefix="$PWD/depends/$(depends/config.guess)" --without-gui --disable-tests --disable-bench
make -j"$(nproc)" -C src ravend raven-cli
```

Use a new datadir. Do not point it at `~/.raven`.

```bash
mkdir -p "$HOME/rvn-release-test"
cat > "$HOME/rvn-release-test/raven.conf" << 'EOF'
regtest=1
server=1
rpcbind=127.0.0.1
rpcallowip=127.0.0.1
assetindex=1
txindex=1
fallbackfee=0.0001
addnode=badguyty.com:18444
vbparams=pq_assets:0:999999999999
walletbroadcast=0
EOF
./src/ravend -datadir="$HOME/rvn-release-test" -daemon
```

`walletbroadcast=0` is for the public-RPC mode below: your wallet signs, and transactions reach the network only through the gateway. Leave it out to test with local broadcast.

Wait until `./src/raven-cli -datadir="$HOME/rvn-release-test" getblockhash 1600` prints the checkpoint above. Then run the tester from this repository:

```bash
python3 bin/rvn-chain-tester \
  --datadir "$HOME/rvn-release-test" \
  --cli ./src/raven-cli \
  --checkpoint 1600:048cb7c2436e717063e954e6fd88059bf806281fbfd7898e368f0a78402e6a11 \
  --rpc-url https://rvn.llm.badguyty.com/rpc \
  --explorer-url https://badguyty.com/api/reports
```

- `--rpc-url` sends every transaction through the public gateway and waits for it to relay back before mining. If the wallet is short of the ~19,000 RVN the cases burn, it asks the faucet first.
- `--explorer-url` uploads the report to the test log at https://badguyty.com, where every case's block and transactions are checked against the chain.
- Without `--rpc-url`, the local wallet broadcasts (remove `walletbroadcast=0`), and you need coins from the faucet or from mining.
- `--submit` also files the report as an issue on `Tylerlhess/Ravencoin` when `gh` is logged in.

## Two ways to run the tester

**Private mode** starts a throwaway regtest node from your `ravend` and runs every case, including the ones the shared chain cannot show: activation boundaries, reorgs, reward payouts and mineable claims in coinbase blocks. It needs no coins and touches nothing outside its temporary datadir.

```bash
python3 bin/rvn-chain-tester --mode private --ravend ./src/ravend
```

**Shared mode** runs the network cases on the live chain through your node, within the RVN your wallet holds. It asks the faucet first and skips cases it cannot afford.

```bash
python3 bin/rvn-chain-tester --datadir "$HOME/rvn-release-test" \
  --rpc-url https://rvn.llm.badguyty.com/rpc \
  --explorer-url https://badguyty.com/api/reports
```

`--list` prints every case; `--groups`, `--only` and `--skip` select. Each rejection case must fail with its expected reason, so an unrelated error never counts as a pass.

## What the tester covers

102 cases in 17 groups:

| Group | What it checks |
| --- | --- |
| chain | every deployment active |
| pq | RIP-25 addresses, spending PQ RVN with ML-DSA, SIGHASH_ALL only, asset descriptors, recovery ranges |
| protected | every asset type issued, transferred and reissued under protected-asset rules; anchors required; legacy destinations refused |
| classic | names, units, amounts, duplicates, IPFS, unit lowering, non-reissuable and owner reissue |
| restricted | verifier strings, tagging, untagging, address and global freezes, restricted transfers, verifier changes |
| messaging | channel messages via transfer and `sendmessage`, subscriptions |
| p2ah | address rules and canonical ordering, funding and spending, PQ destinations, missing anchor, 2-of-3 thresholds, tags and freezes |
| mineable | cost and parameter rules, issuing and extending schedules, cap and duplicate refusals, claims and over-claims (private) |
| cross | a mineable issue paid from a P2AH input, a restricted asset on a mineable root, a sub-asset after a P2AH spend, PQ tag records |
| pqscript | witness v3 scripts: RPC rules, owned and partly owned m-of-n, CLTV and CSV locks, a missing signature refused |
| scriptassets | assets at a script: issue, transfer with change and anchor refresh, reissue by a script-held owner, shared custody, no anchor refused |
| p2ahchain | bech32m v4 addresses over a 256-bit hash, a three-level chain, a script root, assets held by a P2AH |
| attacks | hand-built transactions that must fail: sweeping assets with a narrow anchor signature, moving assets with no anchor, spending a P2AH with its preimage alone, a P2SH-wrapped P2AH, moving assets out of a frozen P2AH |
| generic | replay, double spend, absurd fee, dust, non-final, bumpfee |
| rewards | RVN rewards reach PQ holders' spendable outputs, snapshot rules (private) |
| reorg | asset issue and mineable schedule across invalidate and reconsider (private) |
| activation | refusals before activation, migrating a legacy owner afterwards (private) |

## Running the new groups

The `pqscript`, `scriptassets`, `p2ahchain` and `attacks` groups need a build with witness v3 and native P2AH. Until the live chain moves to that build, run them in private mode:

```bash
python3 bin/rvn-chain-tester --mode private --ravend ./src/ravend --groups pqscript,scriptassets,p2ahchain,attacks
```

The attack cases go through relay rules, so they show what a node refuses to accept. The in-tree `feature_rip25_attacks.py` also submits them inside blocks.

## What it does not cover

A spend that combines two of these features in one transaction is not run. The in-tree functional tests remain the private-chain proof of those paths.

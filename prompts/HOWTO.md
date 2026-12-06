# Join the Ravencoin release test chain

| | |
| --- | --- |
| Chain | `rvn-regtest-release` (regtest rules, message start `43524f57`, "CROW") |
| Build | `release_4.8.0` at `168246956` from https://github.com/Tylerlhess/Ravencoin |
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

- `--rpc-url` sends every transaction through the public gateway and waits for it to relay back before mining. If the wallet is short of the ~3,700 RVN the cases burn, it asks the faucet first.
- `--explorer-url` uploads the report to the test log at https://badguyty.com, where every case's block and transactions are checked against the chain.
- Without `--rpc-url`, the local wallet broadcasts (remove `walletbroadcast=0`), and you need coins from the faucet or from mining.
- `--submit` also files the report as an issue on `Tylerlhess/Ravencoin` when `gh` is logged in.

## What the tester covers

Required: the five deployments are active, the checkpoint matches, a mature balance exists, issue, transfer, reissue, sub-asset, unique quantity 1, rejected bad unique quantity, rejected bad name, rejected over-transfer, rejected reissue of a locked asset, the mineable cost rule, a missing mineable schedule, a qualifier tag, one mined participation block, and (with `--rpc-url`) the gateway reaching the same tip.

Suggested: a post-quantum receive address, a faucet drip, a P2AH address for a new owner token, a rejected P2AH owner name, and a rejected replay of a confirmed transaction. `restricted_issue` currently fails before submission ("requires an owned protected authority asset"): the case does not yet issue the restricted root it needs. That failure is recorded, not hidden.

## What it does not cover

A spend that combines two of these features in one transaction is not run. The in-tree functional tests remain the private-chain proof of those paths.

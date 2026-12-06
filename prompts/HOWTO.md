# Join the Ravencoin release test chain

The seed is `badguyty.com` port `18444`. The chain is regtest for `v4.8.1-combined.2`. Its message bytes are `43524f57`. Height 1600 is block `4d8ff9578900081a66c9ea72cffcfce39ae35870dc9fafae531583ad7d51647c`. At that height, assets, native post-quantum, protected assets, P2AH, and mineable assets are active.

Mainnet signaling dates, for the same build, are 2027-01-01 (post-quantum and protected assets), 2027-02-01 (P2AH, through 2028-02-01), and 2027-03-01 (mineable assets). This chain does not move those dates.

## Download

- Node: https://github.com/Tylerlhess/Ravencoin/releases/download/v4.8.1-combined.2/ravencoin-4.8.1-combined.2-linux-x86_64.tar.gz
- Tester: https://github.com/Tylerlhess/Ravencoin/releases/download/v4.8.1-combined.2/ravencoin-4.8.1-chain-tester.tar.gz

The tester is `rvn-chain-tester`. It needs Python 3 and the `raven-cli` from the node tarball.

## Run

Use a new datadir. Do not point it at `~/.raven`.

```bash
mkdir -p "$HOME/rvn-release-test"
cat > "$HOME/rvn-release-test/raven.conf" << 'EOF'
regtest=1
server=1
listen=1
rpcbind=127.0.0.1
rpcallowip=127.0.0.1
assetindex=1
txindex=1
fallbackfee=0.0001
addnode=badguyty.com:18444
vbparams=pq_assets:0:999999999999
EOF
./ravencoin-4.8.1-combined.2/ravend -datadir="$HOME/rvn-release-test"
```

Wait until `getblockhash 1600` is the checkpoint above. Then:

```bash
python3 rvn-chain-tester \
  --datadir "$HOME/rvn-release-test" \
  --cli ./ravencoin-4.8.1-combined.2/raven-cli \
  --checkpoint 1600:4d8ff9578900081a66c9ea72cffcfce39ae35870dc9fafae531583ad7d51647c \
  --mine 1 \
  --submit
```

`--submit` opens a GitHub issue on Tylerlhess/Ravencoin when `gh` is logged in. Otherwise keep the `rvn-chain-report-*.json` file and attach it at https://github.com/Tylerlhess/Ravencoin/issues/new . The report names the chain, the genesis, the checkpoint, and the height and hash of every case.

An agent can run the same steps from `AGENT_PROMPT.md` in this archive.

## What the tester covers

Required: the five forks are active, the checkpoint matches, a mature balance exists, issue, transfer, reissue, sub-asset, unique quantity 1, rejected bad unique quantity, rejected bad name, rejected over-transfer, rejected reissue of a locked asset, the mineable cost rule, a missing mineable schedule, a qualifier tag, and one mined participation block.

Suggested: a post-quantum receive address, a P2AH address for the new owner token, a rejected P2AH owner name, and a rejected replay of a confirmed transaction. Issuing a restricted asset is attempted and can fail closed until a protected owner token exists. That failure is part of the report.

## What it does not cover

A spend that combines two of these features in one transaction is not run. The in-tree functional tests remain the private-chain proof of those paths.

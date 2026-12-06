# Agent prompt: Ravencoin release test chain

Paste this whole prompt to Grok or another agent. Do the work on the machine where you run it. Do not post to X. Do not spend mainnet coins. Do not use `~/.raven` or `~/.raven/testnet7`.

You are joining the Ravencoin release test chain for `v4.8.1-combined.2`. The seed is `badguyty.com:18444`. It is regtest, message start `43524f57`. Mainnet is not involved.

## Schedule this test is about

Mainnet signaling, only after miners run this build:

- 2027-01-01: native post-quantum RVN (bit 12) and protected assets (bit 13)
- 2027-02-01 through 2028-02-01: P2AH (bit 14)
- 2027-03-01: mineable assets (bit 15)

Thresholds stay 1714/2016 for bits 12, 13, and 14, and 1411/2016 for bit 15. This regtest chain already has all five forks active. Protected-asset rules on it require a post-quantum destination.

## Checkpoint

Height 1600 must be `4d8ff9578900081a66c9ea72cffcfce39ae35870dc9fafae531583ad7d51647c`. If it is not, you are on a different chain. Stop and sync. Do not mine until that hash matches.

## Do this

1. Download the Linux x86_64 node and the tester:

```bash
curl -L -o ravencoin-node.tar.gz https://github.com/Tylerlhess/Ravencoin/releases/download/v4.8.1-combined.2/ravencoin-4.8.1-combined.2-linux-x86_64.tar.gz
curl -L -o ravencoin-tester.tar.gz https://github.com/Tylerlhess/Ravencoin/releases/download/v4.8.1-combined.2/ravencoin-4.8.1-chain-tester.tar.gz
tar -xzf ravencoin-node.tar.gz
tar -xzf ravencoin-tester.tar.gz
```

2. Create a fresh datadir. RPC stays on localhost.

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

3. Wait until `./ravencoin-4.8.1-combined.2/raven-cli -datadir="$HOME/rvn-release-test" getblockhash 1600` prints the checkpoint hash above. That can take a while on the first sync. Do not call `generate` yourself before it matches.

4. Run the tester. It mines one participation block, issues assets, transfers and reissues them, rejects the bad unique quantity, the bad name, the over-transfer, and the non-reissuable reissue, checks the mineable cost rule, assigns a qualifier, creates a P2AH address, and rejects a replay. Every case in the JSON report has a height and a block hash.

```bash
python3 rvn-chain-tester \
  --datadir "$HOME/rvn-release-test" \
  --cli ./ravencoin-4.8.1-combined.2/raven-cli \
  --ravend ./ravencoin-4.8.1-combined.2/ravend \
  --checkpoint 1600:4d8ff9578900081a66c9ea72cffcfce39ae35870dc9fafae531583ad7d51647c \
  --mine 1 \
  --submit
```

5. `--submit` files the report as an issue on `Tylerlhess/Ravencoin`. If `gh` is not logged in, leave the `rvn-chain-report-*.json` file and tell the operator to attach it to https://github.com/Tylerlhess/Ravencoin/issues/new . A report whose checkpoint does not match is not a result for this chain.

6. Stop if the seed is unreachable. Say that TCP 18444 to badguyty.com is closed. Do not mine a private chain and call it this test.

## Known limit

`restricted_issue` can fail with "migrate the legacy authority first" on this build. Record that failure. Do not treat it as a pass. A cross-feature spend, one transaction that uses more than one of these features, is not part of this tester.

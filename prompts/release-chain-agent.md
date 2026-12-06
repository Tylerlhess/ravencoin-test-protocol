# Agent prompt: Ravencoin release test chain

Paste this whole prompt to an agent. Do the work on the machine where you run it. Do not post to social media. Do not spend mainnet coins. Do not use `~/.raven` or `~/.raven/testnet7`.

You are joining the Ravencoin release test chain `rvn-regtest-release`. The build is `release_4.8.0` at `641c163f7` from https://github.com/Tylerlhess/Ravencoin. The seed is `badguyty.com:18444`. It is regtest, message start `43524f57`. Mainnet is not involved.

## Schedule this test is about

Mainnet signaling, only after miners run this build:

- 2027-01-01: native post-quantum RVN (bit 12) and protected assets (bit 13)
- 2027-02-01 through 2028-02-01: P2AH (bit 14)
- 2027-03-01: mineable assets (bit 15)

Thresholds are 1714/2016 for all four. This regtest chain already has every deployment active from height 1500. Protected-asset rules on it require a post-quantum destination.

## Checkpoint

Height 1600 must be `048cb7c2436e717063e954e6fd88059bf806281fbfd7898e368f0a78402e6a11`. If it is not, you are on a different chain (the chain was restarted on 2026-12-05; the old `4d8ff957…` checkpoint is gone). Stop and sync. Do not mine until that hash matches.

## Do this

1. Build the node (RIP-25 needs the pinned liboqs 0.16.0 from `depends`):

```bash
git clone --branch release_4.8.0 https://github.com/Tylerlhess/Ravencoin.git
cd Ravencoin
make -C depends -j"$(nproc)" NO_QT=1
./autogen.sh
./configure --prefix="$PWD/depends/$(depends/config.guess)" --without-gui --disable-tests --disable-bench
make -j"$(nproc)" -C src ravend raven-cli
cd ..
git clone https://github.com/Tylerlhess/ravencoin-test-protocol.git
```

2. Create a fresh datadir. RPC stays on localhost. `walletbroadcast=0` makes the gateway the only way your transactions reach the network.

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
./Ravencoin/src/ravend -datadir="$HOME/rvn-release-test" -daemon
```

3. Wait until `./Ravencoin/src/raven-cli -datadir="$HOME/rvn-release-test" getblockhash 1600` prints the checkpoint hash above. Do not call `generate` yourself before it matches.

4. Run the tester. It takes test coins from the faucet if needed, issues assets, transfers and reissues them, rejects the bad unique quantity, the bad name, the over-transfer, and the non-reissuable reissue, checks the mineable cost rule, assigns a qualifier, creates a P2AH address, rejects a replay, and mines one participation block. Every transaction goes through the public RPC. Every case in the JSON report has a height and a block hash.

```bash
python3 ravencoin-test-protocol/bin/rvn-chain-tester \
  --datadir "$HOME/rvn-release-test" \
  --cli ./Ravencoin/src/raven-cli \
  --ravend ./Ravencoin/src/ravend \
  --checkpoint 1600:048cb7c2436e717063e954e6fd88059bf806281fbfd7898e368f0a78402e6a11 \
  --rpc-url https://rvn.llm.badguyty.com/rpc \
  --explorer-url https://badguyty.com/api/reports
```

4b. Also run the private suite. It needs no coins and covers activation, reorgs, rewards and mineable claims:

```bash
python3 ravencoin-test-protocol/bin/rvn-chain-tester --mode private --ravend ./Ravencoin/src/ravend
```

5. The report is uploaded to the test log at https://badguyty.com and checked against the chain. Tell the operator the run id the tester prints and whether it was verified. Keep the `rvn-chain-report-*.json` file. A report whose checkpoint does not match is not a result for this chain.

6. Stop if the seed is unreachable. Say that TCP 18444 to badguyty.com is closed. Do not mine a private chain and call it this test. If the faucet says this IP was already funded today, report that and stop rather than mining for coins.

## Reading the result

Every case is pass, fail, error or skip, with the expected behavior beside it. A required case that fails or errors makes the run fail. Report failures with the case id and the detail line. Skips in shared mode usually mean the wallet ran short of RVN; the private suite runs everything.

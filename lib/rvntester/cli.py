"""rvn-chain-tester command line."""

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone

from . import cases_assets, cases_features, cases_scripts, cases_holders, cases_chain  # noqa: F401  (register cases)
from .core import CASES, Ctx, Report, run_cases
from .rpc import Node, PublicRpc, RpcError, http_json
from .submit import Submitter
from .private import PrivateChain, mine_until_active, PQ_ASSETS_START

CHAIN_ID = "rvn-regtest-release"
REPO = "Tylerlhess/Ravencoin"
FORKS = cases_assets.REQUIRED_FORKS
GROUP_ORDER = ["chain", "pq", "protected", "pins", "classic", "restricted", "messaging", "p2ah", "mineable", "cross", "pqscript", "scriptassets", "p2ahchain", "attacks", "holders", "generic", "rewards", "reorg", "activation"]


def select(args, mode):
    groups = set(args.groups.split(",")) if args.groups else None
    only = set(args.only.split(",")) if args.only else None
    skip = set(args.skip.split(",")) if args.skip else set()
    out = []
    for g in GROUP_ORDER:
        for c in CASES:
            if c["group"] != g or c["id"] in skip or c["id"] == "pre_activation_refusals":
                continue
            if groups and g not in groups:
                continue
            if only and c["id"] not in only:
                continue
            if c["private"] and mode != "private":
                continue
            out.append(c)
    return out


def list_cases():
    for g in GROUP_ORDER:
        for c in CASES:
            if c["group"] == g:
                where = "private" if c["private"] else "shared+private"
                print(f"{g:<11} {c['id']:<44} {c['class']:<9} {where:<14} {c['cost']:>5} RVN  {c['doc']}")
    print(f"\n{len(CASES)} cases")


def faucet_url_for(args):
    if args.faucet_url:
        return args.faucet_url
    if args.rpc_url.rstrip("/").endswith("/rpc"):
        return args.rpc_url.rstrip("/")[:-4] + "/faucet"
    return ""


def bootstrap_private(chain, ctx_factory, report):
    """Pre-activation checks, a legacy root, then activate everything."""
    node = chain.node
    node.call("generate", 300)
    ctx = ctx_factory()
    pre = [c for c in CASES if c["group"] == "activation" and c["id"] == "pre_activation_refusals"]
    run_cases(ctx, pre)
    node.call("generate", 200)  # assets active (regtest window), protected assets still defined
    status = node.call("getblockchaininfo")["bip9_softforks"]
    if status.get("assets", {}).get("status") == "active" and status.get("pq_assets", {}).get("status") != "active":
        name = ctx.name("LEGACY")
        node.call("issue", name, 10, node.call("getnewaddress"), "", 0, True)
        node.call("generate", 1)
        ctx.fx["legacy_root"] = {"name": name}
    chain.node.call("setmocktime", PQ_ASSETS_START + 1000)
    node.call("generate", 20)
    mine_until_active(node, FORKS)
    node.call("generate", 101)
    return ctx


def main(argv=None):
    p = argparse.ArgumentParser(description="Exhaustive functional tester for the Ravencoin release test chain")
    p.add_argument("--mode", choices=["shared", "private"], default="shared",
                   help="shared: the live chain through your node; private: a throwaway regtest node (needs --ravend)")
    p.add_argument("--datadir", help="datadir of your node (shared mode)")
    p.add_argument("--rpc-port", type=int)
    p.add_argument("--rpc-user")
    p.add_argument("--rpc-password")
    p.add_argument("--cli", default="", help="raven-cli path (only used to record the client version)")
    p.add_argument("--ravend", default="", help="ravend path (private mode starts it; recorded in the report)")
    p.add_argument("--keep", action="store_true", help="keep the private chain's datadir")
    p.add_argument("--groups", default="", help="comma list of groups to run: " + ",".join(GROUP_ORDER))
    p.add_argument("--only", default="", help="comma list of case ids")
    p.add_argument("--skip", default="", help="comma list of case ids to skip")
    p.add_argument("--list", action="store_true", help="list every case and exit")
    p.add_argument("--checkpoint", default="", help="HEIGHT:HASH that must be on the chain (shared mode)")
    p.add_argument("--mine", type=int, default=1, help="participation blocks to mine at the end")
    p.add_argument("--rpc-url", default="", help="submit transactions through this public gateway (needs -walletbroadcast=0)")
    p.add_argument("--faucet-url", default="", help="faucet for a short wallet (default with --rpc-url: same host's /faucet)")
    p.add_argument("--explorer-url", default="", help="upload the report to this explorer endpoint (shared mode)")
    p.add_argument("--relay-timeout", type=int, default=90)
    p.add_argument("--report", default="")
    p.add_argument("--submit", action="store_true", help="file the report as a GitHub issue")
    p.add_argument("--chain-id", default=CHAIN_ID)
    args = p.parse_args(argv)

    if args.list:
        list_cases()
        return 0

    report = Report()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    version = ""
    if args.cli:
        version = subprocess.run([args.cli, "--version"], capture_output=True, text=True).stdout.strip().splitlines()[0:1]
        version = version[0] if version else ""

    chain = None
    public = None
    if args.mode == "private":
        if not args.ravend:
            print("--mode private needs --ravend", file=sys.stderr)
            return 2
        if args.rpc_url or args.explorer_url:
            print("--rpc-url and --explorer-url apply to the shared chain only", file=sys.stderr)
            return 2
        chain = PrivateChain(args.ravend, keep=args.keep)
        node = chain.start()
        print(f"private regtest node in {chain.dir}", flush=True)
    else:
        if not args.datadir:
            print("--datadir is required in shared mode", file=sys.stderr)
            return 2
        node = Node(args.datadir, args.rpc_port, args.rpc_user, args.rpc_password)
        public = PublicRpc(args.rpc_url) if args.rpc_url else None

    try:
        node.wait_ready(30)
        sub = Submitter(node, public, args.relay_timeout)
        make_ctx = lambda: Ctx(node, sub, report, args.mode)
        if chain:
            ctx = bootstrap_private(chain, make_ctx, report)
        else:
            if args.checkpoint:
                h, _, want = args.checkpoint.partition(":")
                if node.call("getblockhash", int(h)) != want:
                    print(f"this node is not on the release chain at height {h}", file=sys.stderr)
                    return 2
            if public and public.call("getblockhash", 0) != node.call("getblockhash", 0):
                print("the public RPC is on a different chain", file=sys.stderr)
                return 2
            ctx = make_ctx()

        selected = select(args, args.mode)
        need = sum(c["cost"] for c in selected) + 50
        if args.mode == "shared":
            fu = faucet_url_for(args)
            if fu and ctx.balance() < need:
                code, body = http_json(fu, {"address": node.call("getnewaddress")})
                h, bh = ctx.tip()
                if code == 200 and body.get("txid"):
                    sub.external.add(body["txid"])
                    sub.wait_local([body["txid"]]) if public else time.sleep(5)
                    ctx.mine(1)
                    report.add("faucet_drip", "chain", "suggested", "pass", h, bh, f"{body.get('amount')} RVN", [body["txid"]])
                else:
                    report.add("faucet_drip", "chain", "suggested", "skip", h, bh, str(body.get("error", body))[:200])
        else:
            if ctx.balance() < need:
                node.call("generate", 50)
        print(f"{len(selected)} cases selected; burns about {need - 50} RVN; wallet holds {ctx.balance():.2f} RVN", flush=True)

        reserve = 5
        run_cases(ctx, selected, budget_check=lambda c: c["cost"] == 0 or ctx.balance() >= c["cost"] + reserve)

        if args.mine > 0:
            hashes = ctx.mine(args.mine)
            h, bh = ctx.tip()
            report.add("participation_mine", "chain", "required", "pass", h, bh, f"mined {len(hashes)} block(s)", hashes)

        if public:
            h, bh = ctx.tip()
            got = None
            deadline = time.time() + args.relay_timeout
            while time.time() < deadline:
                try:
                    got = public.call("getbestblockhash")
                except RpcError:
                    got = None
                if got == bh:
                    break
                time.sleep(2)
            report.add("public_rpc_tip", "chain", "required", "pass" if got == bh else "fail", h, bh,
                       f"gateway tip {got}; {len(sub.submitted)} transaction(s) submitted via {args.rpc_url}", sub.submitted)

        h, bh = ctx.tip()
        forks = node.call("getblockchaininfo").get("bip9_softforks", {})
        counts = {s: sum(1 for c in report.cases if c["status"] == s) for s in ("pass", "fail", "error", "skip")}
        required_bad = [c for c in report.cases if c["class"] == "required" and c["status"] in ("fail", "error")]
        body = {
            "chain_id": args.chain_id if args.mode == "shared" else "private-regtest",
            "mode": args.mode,
            "network": "regtest",
            "message_start": "43524f57",
            "seed": "badguyty.com:18444",
            "created": stamp,
            "binary_version": version,
            "ravend": args.ravend,
            "tester_tag": ctx.tag,
            "genesis_hash": node.call("getblockhash", 0),
            "checkpoint": args.checkpoint,
            "tip": {"height": h, "hash": bh},
            "deployments": {name: forks.get(name, {}) for name in FORKS},
            "submission": {"mode": "public-rpc", "url": args.rpc_url} if public else {"mode": "local-wallet"},
            "summary": counts,
            "cases": report.cases,
            "result": "pass" if not required_bad else "fail",
        }
        out_path = args.report or os.path.join(os.getcwd(), f"rvn-chain-report-{args.mode}-{stamp}.json")
        with open(out_path, "w", encoding="utf-8") as handle:
            json.dump(body, handle, indent=2, sort_keys=True)
            handle.write("\n")
        print(f"\n{counts['pass']} passed, {counts['fail']} failed, {counts['error']} errors, {counts['skip']} skipped")
        print(f"report {out_path} result={body['result']} tip={h} {bh}")

        if args.explorer_url and args.mode == "shared":
            code, logged = http_json(args.explorer_url, body, timeout=180)
            if code == 200:
                state = "verified on chain" if logged.get("verified") else "NOT verified: " + "; ".join(logged.get("problems", [])[:3])
                print(f"explorer logged {logged.get('id')} ({state})")
            else:
                print(f"explorer upload failed: {code} {logged}", file=sys.stderr)

        if args.submit:
            title = f"Test report {body['chain_id']} height {h} {bh[:16]} ({counts['pass']} pass, {counts['fail']} fail)"
            filed = subprocess.run(["gh", "issue", "create", "--repo", REPO, "--title", title, "--body-file", out_path],
                                   capture_output=True, text=True)
            print(filed.stdout.strip() or filed.stderr.strip())

        return 0 if body["result"] == "pass" else 1
    finally:
        if chain:
            chain.stop()

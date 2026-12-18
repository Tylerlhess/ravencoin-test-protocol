"""Case registry, execution context and report for the release-chain tester."""

import re
import secrets
import time
import traceback

from .rpc import RpcError

CASES = []
PIN_MAX = 0.00001  # RVN outputs at or below this at a PQ address are treated as pins


def case(cid, group, cls="required", private=False, cost=0, after=()):
    """Register a case. cost is the RVN the case burns; private cases need a chain this tester controls."""
    def wrap(fn):
        CASES.append({"id": cid, "group": group, "class": cls, "private": private, "cost": cost,
                      "after": tuple(after), "fn": fn, "doc": (fn.__doc__ or "").strip().splitlines()[0] if fn.__doc__ else ""})
        return fn
    return wrap


class Skip(Exception):
    pass


class Expectation(Exception):
    pass


class Report:
    def __init__(self):
        self.cases = []

    def add(self, cid, group, cls, status, height, blockhash, detail, txids=None, expected=None):
        self.cases.append({"id": cid, "group": group, "class": cls, "status": status, "height": height,
                           "blockhash": blockhash, "txids": [t for t in (txids or []) if isinstance(t, str)],
                           "detail": detail[:600], "expected": expected})
        mark = {"pass": "PASS", "fail": "FAIL", "skip": "SKIP", "error": "ERR "}.get(status, status)
        print(f"{mark} {group:<11} {cid:<44} {detail[:110]}", flush=True)


def txid_list(result):
    if isinstance(result, list):
        return [t for t in result if isinstance(t, str)]
    if isinstance(result, dict) and isinstance(result.get("txid"), str):
        return [result["txid"]]
    return [result] if isinstance(result, str) and len(result) == 64 else []


class Ctx:
    """Everything a case needs: the node, transaction submission, mining, funding, shared fixtures."""

    def __init__(self, node, submitter, report, mode, tag=None):
        self.node = node
        self.sub = submitter
        self.report = report
        self.mode = mode  # "shared" or "private"
        self.tag = tag or "T" + secrets.token_hex(3).upper()
        self.fx = {}  # fixtures shared between cases (assets, descriptors) keyed by name
        self.txids = []
        self.change = node.call("getnewaddress")

    # ----- chain -----
    def tip(self):
        info = self.node.call("getblockchaininfo")
        return info["blocks"], info["bestblockhash"]

    def mine(self, n=1):
        hashes = self.node.call("generate", int(n))
        return hashes if isinstance(hashes, list) else [hashes]

    # ----- transactions -----
    def wtx(self, method, *params):
        """A wallet RPC that creates and broadcasts a transaction (through the gateway in public mode)."""
        result = self.sub.wallet_tx(method, *params)
        self.txids.extend(txid_list(result))
        return result

    def send_raw(self, hexstr):
        txid = self.sub.broadcast_raw(hexstr)
        if self.sub.public:
            self.sub.wait_local([txid])
        self.txids.append(txid)
        return txid

    def confirm(self, n=1):
        return self.mine(n)[-1]

    # ----- addresses and anchors -----
    def desc(self):
        """A fresh PQ-only asset descriptor 'assetID|pqaddress' owned by this wallet."""
        return self.node.call("getnewpqassetaddress")

    @staticmethod
    def asset_id(desc):
        return desc.split("|", 1)[0]

    @staticmethod
    def pq_half(desc):
        return desc.split("|", 1)[1]

    def anchor(self, desc, amount=1, mine=True):
        """Fund the witness-v2 anchor that protected spends from this descriptor need."""
        txid = self.wtx("sendtoaddress", self.pq_half(desc), amount)
        if mine:
            self.confirm()
        return txid

    def name(self, suffix):
        return f"{self.tag}{suffix}"

    def balance(self):
        return float(self.node.call("getbalance"))

    def unspent_for(self, address, minconf=1):
        return [u for u in self.node.call("listunspent", minconf, 9999999, [address])]

    def ordinary_for(self, address, minconf=1):
        """RVN at a PQ address other than pins (wallet pins are 1 sat). A pin only spends with its whole batch."""
        return [u for u in self.unspent_for(address, minconf) if float(u["amount"]) > PIN_MAX]

    @staticmethod
    def holder(address):
        """The holder ID of an address as RPCs report it ('holderID|pqaddress' for PQ asset outputs)."""
        return address.split("|", 1)[0]

    # ----- expectations -----
    def expect_ok(self, fn, what=""):
        try:
            return fn()
        except RpcError as exc:
            raise Expectation(f"expected success{(' for ' + what) if what else ''}, got {exc.code}: {exc.text.splitlines()[-1][:300]}")

    def expect_reject(self, fn, pattern, what=""):
        """The call must fail with an error matching pattern (regex, case-insensitive)."""
        try:
            result = fn()
        except RpcError as exc:
            text = exc.text.replace("\n", " ")
            if re.search(pattern, text, re.I):
                return text
            raise Expectation(f"rejected for the wrong reason: wanted /{pattern}/, got {exc.code}: {text[:300]}")
        self.txids.extend(txid_list(result))
        raise Expectation(f"expected rejection /{pattern}/{(' for ' + what) if what else ''}, but it was accepted: {str(result)[:120]}")


def run_cases(ctx, selected, budget_check=None):
    passed_ids = set()
    for c in selected:
        start = len(ctx.txids)
        missing = [a for a in c["after"] if a not in passed_ids]
        height, bhash = ctx.tip()
        if missing:
            ctx.report.add(c["id"], c["group"], c["class"], "skip", height, bhash, "needs " + ", ".join(missing), expected=c["doc"])
            continue
        if budget_check and not budget_check(c):
            ctx.report.add(c["id"], c["group"], c["class"], "skip", height, bhash, f"not enough RVN for its {c['cost']} RVN burn", expected=c["doc"])
            continue
        try:
            detail = c["fn"](ctx) or "ok"
            status = "pass"
            passed_ids.add(c["id"])
        except Skip as exc:
            status, detail = "skip", str(exc)
        except Expectation as exc:
            status, detail = "fail", str(exc)
        except RpcError as exc:
            status, detail = "error", f"unexpected RPC error {exc.code}: {exc.text.splitlines()[-1][:300]}"
        except Exception as exc:  # noqa: BLE001 - a crash in one case must not stop the run
            status, detail = "error", f"{type(exc).__name__}: {exc} | {traceback.format_exc(limit=2).splitlines()[-1]}"
        height, bhash = ctx.tip()
        ctx.report.add(c["id"], c["group"], c["class"], status, height, bhash, str(detail), ctx.txids[start:], expected=c["doc"])

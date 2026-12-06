"""Generic transaction rules, reorg handling, rewards and activation boundaries."""

from .core import case, Skip, Expectation
from .cases_assets import outpoints


def _plain_utxo(ctx, minimum):
    for u in ctx.node.call("listunspent", 1):
        if u.get("spendable") and float(u["amount"]) >= minimum and "|" not in u.get("address", ""):
            info = ctx.node.call("validateaddress", u["address"])
            if not info.get("ispqaddress"):
                return u
    raise Skip(f"no plain UTXO of {minimum} RVN")


def _signed(ctx, utxo, outputs, locktime=0, sequence=None):
    inp = {"txid": utxo["txid"], "vout": utxo["vout"]}
    if sequence is not None:
        inp["sequence"] = sequence
    raw = ctx.node.call("createrawtransaction", [inp], outputs, locktime)
    signed = ctx.node.call("signrawtransaction", raw)
    if not signed.get("complete"):
        raise Expectation(f"signing failed: {signed.get('errors')}")
    return signed["hex"]


# ---------------- generic transactions ----------------

@case("replay_confirmed_tx", "generic")
def replay_confirmed_tx(ctx):
    """Re-broadcasting a confirmed transaction is refused."""
    txid = ctx.wtx("sendtoaddress", ctx.change, 1)
    ctx.confirm()
    raw = ctx.node.call("getrawtransaction", txid)
    return ctx.expect_reject(lambda: ctx.send_raw(raw), r"already in block chain|Missing inputs")


@case("double_spend_refused", "generic")
def double_spend_refused(ctx):
    """A second transaction spending the same input is refused while the first is in the mempool."""
    u = _plain_utxo(ctx, 2)
    first = _signed(ctx, u, {ctx.change: round(float(u["amount"]) - 0.01, 8)})
    second = _signed(ctx, u, {ctx.node.call("getnewaddress"): round(float(u["amount"]) - 0.02, 8)})
    ctx.send_raw(first)
    try:
        return ctx.expect_reject(lambda: ctx.send_raw(second), r"txn-mempool-conflict|conflict|Missing inputs")
    finally:
        ctx.confirm()


@case("absurd_fee_refused", "generic")
def absurd_fee_refused(ctx):
    """A transaction paying more than the absurd-fee limit is refused without allowhighfees."""
    u = _plain_utxo(ctx, 1200)
    hexstr = _signed(ctx, u, {ctx.change: round(float(u["amount"]) - 1100, 8)})
    return ctx.expect_reject(lambda: ctx.send_raw(hexstr), r"absurdly-high-fee")


@case("dust_output_refused", "generic")
def dust_output_refused(ctx):
    """An output below the dust threshold is refused."""
    u = _plain_utxo(ctx, 1)
    hexstr = _signed(ctx, u, {ctx.change: round(float(u["amount"]) - 0.01, 8), ctx.node.call("getnewaddress"): 0.00000100})
    return ctx.expect_reject(lambda: ctx.send_raw(hexstr), r"dust")


@case("non_final_refused", "generic")
def non_final_refused(ctx):
    """A transaction locked to a future height is refused as non-final."""
    u = _plain_utxo(ctx, 1)
    height, _ = ctx.tip()
    hexstr = _signed(ctx, u, {ctx.change: round(float(u["amount"]) - 0.01, 8)}, locktime=height + 50, sequence=0)
    return ctx.expect_reject(lambda: ctx.send_raw(hexstr), r"non-final")


@case("bumpfee_deprecated", "generic", cls="suggested")
def bumpfee_deprecated(ctx):
    """bumpfee reports that it is deprecated on the RVN wallet."""
    return ctx.expect_reject(lambda: ctx.node.call("bumpfee", "00" * 32), r"deprecated")


# ---------------- reorg (private chain) ----------------

@case("reorg_asset_issue", "reorg", private=True, cost=500)
def reorg_asset_issue(ctx):
    """invalidateblock removes an issued asset; reconsiderblock restores it."""
    name = ctx.name("REORG")
    ctx.wtx("issue", name, 7, ctx.desc(), "", 0, True)
    bhash = ctx.confirm()
    ctx.node.call("invalidateblock", bhash)
    if ctx.node.call("getassetdata", name):
        raise Expectation("asset still present after invalidating its block")
    ctx.node.call("reconsiderblock", bhash)
    if not ctx.node.call("getassetdata", name):
        raise Expectation("asset not restored after reconsiderblock")
    return "removed and restored"


@case("reorg_mineable_schedule", "reorg", private=True, after=("mineable_issue",))
def reorg_mineable_schedule(ctx):
    """Invalidating blocks after the schedule leaves it intact and accrual follows the tip."""
    name = "&" + ctx.fx["mine"]["name"]
    ctx.mine(4)
    before = ctx.node.call("getmineableaccrual", name)
    tip = ctx.node.call("getbestblockhash")
    ctx.node.call("invalidateblock", tip)
    mid = ctx.node.call("getmineableaccrual", name)
    ctx.node.call("reconsiderblock", tip)
    after = ctx.node.call("getmineableaccrual", name)
    if after != before:
        raise Expectation(f"accrual changed across invalidate/reconsider: {before} -> {after}")
    return f"matured {before['matured_periods']} -> {mid['matured_periods']} -> {after['matured_periods']}"


# ---------------- rewards (private chain: needs -assetindex and a short payout delay) ----------------

@case("reward_rvn_to_pq_holders", "rewards", private=True, cost=500)
def reward_rvn_to_pq_holders(ctx):
    """An RVN reward paid to PQ-only holders arrives at outputs the holders' wallet can spend."""
    name = ctx.name("RWD")
    holder = ctx.desc()
    ctx.wtx("issue", name, 100, holder, "", 0, True)
    ctx.confirm()
    height, _ = ctx.tip()
    snap = height + 2
    ctx.node.call("requestsnapshot", name, snap)
    ctx.mine(8)
    before = float(ctx.node.call("getbalance"))
    ctx.expect_ok(lambda: ctx.node.call("distributereward", name, snap, "RVN", 50), "distributereward")
    for _ in range(5):
        ctx.mine(1)
    status = ctx.node.call("getdistributestatus", name, snap, "RVN", 50)
    after = float(ctx.node.call("getbalance"))
    # The wallet pays itself: a spendable payout costs only the fee; an unspendable one loses the 50 RVN.
    lost = before - after
    if lost > 5:
        raise Expectation(f"wallet balance fell by {lost:.4f} RVN: the payout went to outputs it cannot spend (status {status})")
    return f"paid; wallet change {-lost:+.4f} RVN"


@case("reward_rules", "rewards", private=True, cls="suggested")
def reward_rules(ctx):
    """requestsnapshot refuses a past height; distributereward refuses a missing snapshot."""
    height, _ = ctx.tip()
    ctx.expect_reject(lambda: ctx.node.call("requestsnapshot", ctx.name("ROOT"), height - 1), r"greater than current active chain height")
    ctx.expect_reject(lambda: ctx.node.call("distributereward", ctx.name("ROOT"), height + 500, "RVN", 1), r"not found|Snapshot|height")
    return "both refused"


# ---------------- activation boundaries (private chain, run before activation) ----------------

@case("pre_activation_refusals", "activation", private=True)
def pre_activation_refusals(ctx):
    """Before the deployments activate: no PQ asset descriptors, no mineable accrual."""
    forks = ctx.node.call("getblockchaininfo")["bip9_softforks"]
    if forks.get("pq_assets", {}).get("status") == "active":
        raise Skip("already active on this chain")
    ctx.expect_reject(lambda: ctx.node.call("getnewpqassetaddress"), r"PQ asset rules are not active")
    if forks.get("mineable_assets", {}).get("status") != "active":
        ctx.expect_reject(lambda: ctx.node.call("getmineableaccrual", "&ABC"), r"not active")
    return "refused before activation"


@case("legacy_owner_migrates", "activation", private=True, cost=600)
def legacy_owner_migrates(ctx):
    """A root issued before protected assets keeps a legacy owner; after activation it migrates to a descriptor and then authorizes a sub-asset."""
    fx = ctx.fx.get("legacy_root")
    if not fx:
        raise Skip("no legacy root was issued before activation on this chain")
    name = fx["name"]
    ctx.expect_reject(lambda: ctx.wtx("issue", name + "/EARLY", 1, ctx.desc(), "", 0, True), r"migrate the legacy authority|protected authority")
    desc = ctx.desc()
    ctx.wtx("transfer", name + "!", 1, desc)
    ctx.confirm()
    ctx.anchor(desc)
    ctx.wtx("issue", name + "/LATE", 1, ctx.desc(), "", 0, True)
    ctx.confirm()
    if not ctx.node.call("getassetdata", name + "/LATE"):
        raise Expectation("sub-asset missing after migration")
    return f"{name}! migrated; {name}/LATE issued"

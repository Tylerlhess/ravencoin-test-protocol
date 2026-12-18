"""Restricted assets, messaging, P2AH, mineable assets, and the cross-feature combinations."""

import struct

from .core import case, Skip, Expectation
from .cases_assets import owner_anchor, outpoints, anchor_all
from . import tx as T

ISSUE_BURN = {"regtest": "n1issueAssetXXXXXXXXXXXXXXXXWdnemQ"}


# ---------------- restricted assets ----------------

@case("restricted_setup", "restricted", cost=500 + 1000)
def restricted_setup(ctx):
    """Root R (owner protected and anchored) and qualifier #RQ for the restricted asset $R."""
    root = ctx.name("RES")
    desc = ctx.desc()
    ctx.wtx("issue", root, 1, desc, "", 0, True)
    q = "#" + ctx.name("RQ")
    qdesc = ctx.desc()
    ctx.wtx("issuequalifierasset", q, 10, qdesc)
    ctx.confirm()
    ctx.anchor(desc, mine=False)
    ctx.anchor(qdesc)
    ctx.fx["rroot"] = {"name": root, "desc": desc}
    ctx.fx["rqual"] = {"name": q, "desc": qdesc}
    return f"{root}, {q}"


@case("verifier_strings", "restricted", after=("restricted_setup",))
def verifier_strings(ctx):
    """isvalidverifierstring accepts a known qualifier and refuses empty, too-long and unknown verifiers."""
    q = ctx.fx["rqual"]["name"]
    ok = ctx.expect_ok(lambda: ctx.node.call("isvalidverifierstring", q))
    if "Valid" not in str(ok):
        raise Expectation(f"{q}: {ok}")
    ctx.expect_reject(lambda: ctx.node.call("isvalidverifierstring", ""), r"can not be empty")
    ctx.expect_reject(lambda: ctx.node.call("isvalidverifierstring", "#" + "A" * 40 + " & #" + "B" * 40), r"length greater than 80|too long|non-issued")
    ctx.expect_reject(lambda: ctx.node.call("isvalidverifierstring", "#" + ctx.name("NOPE")), r"non-issued|does not exist|qualifier")
    return "valid, empty, long, unknown"


@case("tag_address", "restricted", after=("restricted_setup",))
def tag_address(ctx):
    """A qualifier tags a holder's assetID; checkaddresstag and listaddressesfortag see it."""
    q = ctx.fx["rqual"]["name"]
    holder = ctx.desc()
    owner_anchor(ctx, "rqual")
    ctx.wtx("addtagtoaddress", q, ctx.asset_id(holder))
    ctx.confirm()
    if ctx.node.call("checkaddresstag", ctx.asset_id(holder), q) is not True:
        raise Expectation("checkaddresstag is not true")
    if ctx.asset_id(holder) not in ctx.node.call("listaddressesfortag", q):
        raise Expectation("listaddressesfortag missing the address")
    ctx.fx["tagged"] = {"desc": holder}
    return f"{q} on {ctx.asset_id(holder)}"


@case("tag_twice_rejected", "restricted", after=("tag_address",))
def tag_twice_rejected(ctx):
    """Tagging an address that already has the tag is refused."""
    owner_anchor(ctx, "rqual")
    return ctx.expect_reject(lambda: ctx.wtx("addtagtoaddress", ctx.fx["rqual"]["name"], ctx.asset_id(ctx.fx["tagged"]["desc"])),
                             r"already-assigned|already assigned")


@case("tag_pq_address_rejected", "restricted", after=("restricted_setup",))
def tag_pq_address_rejected(ctx):
    """A bare witness-v2 address cannot be tagged; tags apply to the assetID."""
    owner_anchor(ctx, "rqual")
    return ctx.expect_reject(lambda: ctx.wtx("addtagtoaddress", ctx.fx["rqual"]["name"], ctx.node.call("getnewpqaddress")),
                             r"witness-v2 destinations|Invalid")


@case("issue_restricted", "restricted", cost=1500, after=("tag_address",))
def issue_restricted(ctx):
    """$R issues with verifier #RQ to a tagged holder; getverifierstring returns the verifier."""
    root, q = ctx.fx["rroot"]["name"], ctx.fx["rqual"]["name"]
    owner_anchor(ctx, "rroot")
    ctx.wtx("issuerestrictedasset", "$" + root, 100, q, ctx.fx["tagged"]["desc"], "", 0, True)
    ctx.confirm()
    v = ctx.node.call("getverifierstring", "$" + root)
    if q.lstrip("#") not in str(v):
        raise Expectation(f"verifier {v}")
    ctx.fx["restricted"] = {"name": "$" + root}
    return f"${root} verifier {v}"


@case("restricted_missing_root_rejected", "restricted")
def restricted_missing_root_rejected(ctx):
    """A restricted asset whose root does not exist is refused."""
    return ctx.expect_reject(lambda: ctx.wtx("issuerestrictedasset", "$" + ctx.name("NOROOT"), 1, "true", ctx.desc()),
                             r"protected authority|owner|does not exist|Wallet doesn't")


@case("restricted_to_untagged_rejected", "restricted", after=("issue_restricted",))
def restricted_to_untagged_rejected(ctx):
    """Transferring $R to an address without the qualifier is refused."""
    return ctx.expect_reject(lambda: ctx.wtx("transfer", ctx.fx["restricted"]["name"], 1, ctx.desc()),
                             r"verifier|failed-verification|not pass")


@case("restricted_to_tagged_ok", "restricted", after=("issue_restricted",))
def restricted_to_tagged_ok(ctx):
    """Transferring $R between tagged addresses works."""
    q = ctx.fx["rqual"]["name"]
    dest = ctx.desc()
    owner_anchor(ctx, "rqual")
    ctx.wtx("addtagtoaddress", q, ctx.asset_id(dest))
    ctx.confirm()
    anchor_all(ctx, ctx.fx["restricted"]["name"])
    ctx.wtx("transfer", ctx.fx["restricted"]["name"], 5, dest)
    ctx.confirm()
    return f"5 {ctx.fx['restricted']['name']} to {ctx.asset_id(dest)}"


@case("freeze_address", "restricted", after=("issue_restricted",))
def freeze_address(ctx):
    """A frozen holder cannot transfer $R from its address; after unfreezing it can."""
    r = ctx.fx["restricted"]["name"]
    op = outpoints(ctx, r)
    if not op:
        raise Expectation(f"wallet holds no {r}")
    holder_id = ctx.holder(ctx.node.call("gettxout", op[0]["txid"], op[0]["vout"], True)["scriptPubKey"]["addresses"][0])
    # Freezes apply to the assetID; transferfromaddress names a PQ-only source by its full descriptor.
    holder_desc = {d.split("|", 1)[0]: d for d in ctx.node.call("listpqassetaddresses")["addresses"]}.get(holder_id)
    if not holder_desc:
        raise Expectation(f"no descriptor in this wallet for {holder_id}")
    owner_anchor(ctx, "rroot")
    ctx.wtx("freezeaddress", r, holder_id)
    ctx.confirm()
    if ctx.node.call("checkaddressrestriction", holder_id, r) is not True:
        raise Expectation("checkaddressrestriction is not true after freezing")
    anchor_all(ctx, r)
    ctx.expect_reject(lambda: ctx.wtx("transferfromaddress", r, holder_desc, 1, ctx.fx["tagged"]["desc"]),
                      r"frozen|No asset outpoints are selected")  # the wallet leaves frozen coins out of selection
    owner_anchor(ctx, "rroot")
    ctx.wtx("unfreezeaddress", r, holder_id)
    ctx.confirm()
    if ctx.node.call("checkaddressrestriction", holder_id, r) is not False:
        raise Expectation("still restricted after unfreezing")
    anchor_all(ctx, r)
    ctx.expect_ok(lambda: ctx.wtx("transferfromaddress", r, holder_desc, 1, ctx.fx["tagged"]["desc"]), "transfer after unfreezing")
    ctx.confirm()
    return f"{holder_id}: frozen, refused, unfrozen, transferred"


@case("global_freeze", "restricted", after=("issue_restricted",))
def global_freeze(ctx):
    """A globally frozen $R cannot move; unfreezing restores transfers."""
    r = ctx.fx["restricted"]["name"]
    owner_anchor(ctx, "rroot")
    ctx.wtx("freezerestrictedasset", r)
    ctx.confirm()
    if ctx.node.call("checkglobalrestriction", r) is not True:
        raise Expectation("checkglobalrestriction is not true")
    holder = ctx.fx["tagged"]["desc"]
    anchor_all(ctx, r)
    ctx.expect_reject(lambda: ctx.wtx("transfer", r, 1, holder), r"globally frozen|global")
    owner_anchor(ctx, "rroot")
    ctx.expect_reject(lambda: ctx.wtx("freezerestrictedasset", r), r"already|frozen")
    ctx.wtx("unfreezerestrictedasset", r)
    ctx.confirm()
    if ctx.node.call("checkglobalrestriction", r) is not False:
        raise Expectation("still globally frozen")
    return "frozen, refused, double-freeze refused, unfrozen"


@case("untag_address", "restricted", after=("tag_address",))
def untag_address(ctx):
    """Removing a tag works; removing it again is refused."""
    q = ctx.fx["rqual"]["name"]
    addr = ctx.desc()
    owner_anchor(ctx, "rqual")
    ctx.wtx("addtagtoaddress", q, ctx.asset_id(addr))
    ctx.confirm()
    owner_anchor(ctx, "rqual")
    ctx.wtx("removetagfromaddress", q, ctx.asset_id(addr))
    ctx.confirm()
    if ctx.node.call("checkaddresstag", ctx.asset_id(addr), q) is not False:
        raise Expectation("tag still present")
    owner_anchor(ctx, "rqual")
    ctx.expect_reject(lambda: ctx.wtx("removetagfromaddress", q, ctx.asset_id(addr)), r"not-assigned|not assigned")
    return "removed; second removal refused"


@case("reissue_restricted_verifier", "restricted", cost=100, after=("issue_restricted",))
def reissue_restricted_verifier(ctx):
    """reissuerestrictedasset can change the verifier to 'true'."""
    r = ctx.fx["restricted"]["name"]
    owner_anchor(ctx, "rroot")
    ctx.wtx("reissuerestrictedasset", r, 1, ctx.fx["tagged"]["desc"], True, "true")
    ctx.confirm()
    v = ctx.node.call("getverifierstring", r)
    if str(v).lower() != "true":
        raise Expectation(f"verifier now {v}")
    return "verifier changed to true"


# ---------------- messaging ----------------

@case("message_via_transfer", "messaging", after=("issue_msg_channel",))
def message_via_transfer(ctx):
    """A channel token transfer can carry an IPFS message."""
    chan = ctx.fx["channel"]["name"]
    anchor_all(ctx, chan)
    ipfs = "QmTqu3Lk3gmTsQVtjU7rYYM37EAW4xNmbuEAp2Mjr4AV7E"
    ctx.wtx("transfer", chan, 1, ctx.desc(), ipfs, 0)
    ctx.confirm()
    return "message attached"


@case("sendmessage", "messaging", after=("issue_msg_channel",))
def sendmessage(ctx):
    """sendmessage broadcasts on a channel the wallet owns."""
    chan = ctx.fx["channel"]["name"]
    anchor_all(ctx, chan)
    ipfs = "QmTqu3Lk3gmTsQVtjU7rYYM37EAW4xNmbuEAp2Mjr4AV7E"
    ctx.expect_ok(lambda: ctx.wtx("sendmessage", chan, ipfs), "sendmessage on " + chan)
    ctx.confirm()
    return "sent"


@case("channel_subscription", "messaging", cls="suggested", after=("issue_msg_channel",))
def channel_subscription(ctx):
    """subscribetochannel and viewallmessagechannels track the channel."""
    chan = ctx.fx["channel"]["name"]
    ctx.node.call("subscribetochannel", chan)
    if chan not in ctx.node.call("viewallmessagechannels"):
        raise Expectation("channel not listed")
    return "subscribed"


@case("sendmessage_not_owned", "messaging", cls="suggested")
def sendmessage_not_owned(ctx):
    """sendmessage on a channel the wallet does not hold is refused."""
    return ctx.expect_reject(lambda: ctx.wtx("sendmessage", ctx.name("ZZ") + "~X", "QmTqu3Lk3gmTsQVtjU7rYYM37EAW4xNmbuEAp2Mjr4AV7E"),
                             r"doesn't own|Invalid")


# ---------------- P2AH ----------------

@case("p2ah_address_rules", "p2ah")
def p2ah_address_rules(ctx):
    """createassetauthaddress refuses bad thresholds, duplicates, more than 15 names, and non-owner names."""
    ctx.expect_reject(lambda: ctx.node.call("createassetauthaddress", 0, ["A!"]), r"at least one")
    ctx.expect_reject(lambda: ctx.node.call("createassetauthaddress", 2, ["AAA!"]), r"not enough owner assets")
    ctx.expect_reject(lambda: ctx.node.call("createassetauthaddress", 1, ["AAA!", "AAA!"]), r"duplicate")
    ctx.expect_reject(lambda: ctx.node.call("createassetauthaddress", 1, [f"N{i:02d}AA!" for i in range(16)]), r"larger than 15")
    for bad in ("#QQQ", "AAA#U", "AAA~C", "$XXX", "AAA"):
        ctx.expect_reject(lambda b=bad: ctx.node.call("createassetauthaddress", 1, [b]), r"not a valid owner asset name", bad)
    return "9 refusals"


def pinned_owners(ctx, suffix):
    """Three owner tokens at PQ holders, each placed with its pin (a root and two sub-assets), so a P2AH traces back."""
    root, desc = ctx.name(suffix), ctx.desc()
    ctx.wtx("issue", root, 1, desc, "", 0, True)
    ctx.confirm()
    for sub in ("A", "B"):
        ctx.wtx("issue", f"{root}/{sub}", 1, ctx.desc(), "", 0, True)
        ctx.confirm()
    return [root + "!", root + "/A!", root + "/B!"]


@case("p2ah_untraceable_refused", "p2ah")
def p2ah_untraceable_refused(ctx):
    """A P2AH whose signatory doesn't trace back to a pinned PQ owner is refused: an owner nobody issued, or a classic owner."""
    ctx.expect_reject(lambda: ctx.node.call("createassetauthaddress", 1, ["AAA!"]), r"does not trace back to a PQ-anchored owner")
    ctx.expect_reject(lambda: ctx.node.call("addassetauthaddress", 1, [ctx.name("NONE") + "!"]), r"does not trace back")
    legacy = ctx.fx.get("legacy_root")
    if legacy and ctx.node.call("getassetdata", legacy["name"]):
        owner = outpoints(ctx, legacy["name"] + "!")
        out = ctx.node.call("gettxout", owner[0]["txid"], owner[0]["vout"], True) if owner else None
        if out and not out["scriptPubKey"]["hex"].startswith("51"):
            ctx.expect_reject(lambda: ctx.node.call("createassetauthaddress", 1, [legacy["name"] + "!"]), r"does not trace back")
            return "unissued and classic owners refused"
    return "unissued owners refused"


@case("p2ah_canonical", "p2ah", cost=700)
def p2ah_canonical(ctx):
    """Owner name order does not change the address; getassetauthinfo and validateaddress describe it."""
    o = pinned_owners(ctx, "CAN")
    a = ctx.node.call("createassetauthaddress", 2, [o[1], o[0], o[2]])
    b = ctx.node.call("createassetauthaddress", 2, [o[2], o[0], o[1]])
    if a["address"] != b["address"]:
        raise Expectation("order changed the address")
    info = ctx.node.call("getassetauthinfo", a["preimage"])
    if info.get("nrequired") != 2 or sorted(info.get("owner_assets", [])) != sorted(o):
        raise Expectation(f"getassetauthinfo: {info}")
    if not ctx.node.call("validateaddress", a["address"]).get("isassetauth"):
        raise Expectation("validateaddress does not flag isassetauth")
    return a["address"]


@case("p2ah_fund_and_spend", "p2ah", after=("issue_root_protected",))
def p2ah_fund_and_spend(ctx):
    """RVN at P2AH(ROOT!) is spent by spendassetauth using the protected ROOT! and its anchor."""
    root = ctx.fx["root"]["name"]
    j = ctx.node.call("addassetauthaddress", 1, [root + "!"])["address"]
    ctx.wtx("sendtoaddress", j, 5)
    ctx.confirm()
    if not ctx.node.call("listassetauthutxos", j):
        raise Expectation("listassetauthutxos is empty")
    owner_anchor(ctx, "root")
    dest = ctx.node.call("getnewaddress")
    out = ctx.expect_ok(lambda: ctx.wtx("spendassetauth", j, {dest: 1}), "spendassetauth")
    ctx.confirm()
    if root + "!" not in out.get("owner_assets_moved", []):
        raise Expectation(f"owner_assets_moved: {out.get('owner_assets_moved')}")
    if not outpoints(ctx, root + "!"):
        raise Expectation("owner token did not come back")
    ctx.fx["p2ah"] = {"address": j}
    return f"spent 1 RVN from {j}"


@case("p2ah_spend_to_pq", "p2ah", after=("p2ah_fund_and_spend",))
def p2ah_spend_to_pq(ctx):
    """spendassetauth can pay a witness-v2 PQ address."""
    owner_anchor(ctx, "root")
    dest = ctx.node.call("getnewpqaddress")
    ctx.expect_ok(lambda: ctx.wtx("spendassetauth", ctx.fx["p2ah"]["address"], {dest: 1}), "spend to PQ")
    ctx.confirm()
    if not ctx.unspent_for(dest):
        raise Expectation("PQ destination did not receive the RVN")
    return dest


@case("p2ah_no_anchor_refused", "p2ah", after=("p2ah_fund_and_spend",))
def p2ah_no_anchor_refused(ctx):
    """Without the owner's anchor the wallet cannot authorize a P2AH spend."""
    desc = ctx.fx["root"]["desc"]
    utxos = ctx.unspent_for(ctx.pq_half(desc))
    lock = [{"txid": u["txid"], "vout": u["vout"]} for u in utxos]
    if lock:
        ctx.node.call("lockunspent", False, lock)
    try:
        return ctx.expect_reject(lambda: ctx.wtx("spendassetauth", ctx.fx["p2ah"]["address"], {ctx.change: 1}), r"cannot authorize")
    finally:
        if lock:
            ctx.node.call("lockunspent", True, lock)


@case("p2ah_threshold", "p2ah", cost=2000)
def p2ah_threshold(ctx):
    """A 2-of-3 P2AH spends with two owners held; with one owner held (the other at a script it can't sign) the wallet refuses."""
    names = [ctx.name(s) for s in ("TA", "TB", "TC")]
    descs = {}
    for n in names:
        descs[n] = ctx.desc()
        ctx.wtx("issue", n, 1, descs[n], "", 0, False)
    ctx.confirm()
    j = ctx.node.call("addassetauthaddress", 2, [n + "!" for n in names])["address"]
    ctx.wtx("sendtoaddress", j, 3)
    ctx.confirm()
    # fund anchors after the P2AH: an ordinary send may otherwise spend them as inputs
    for n in names[:2]:
        ctx.anchor(descs[n], mine=False)
    ctx.confirm()
    out = ctx.expect_ok(lambda: ctx.wtx("spendassetauth", j, {ctx.change: 1}), "2-of-3 spend")
    ctx.confirm()
    if len(out.get("owner_assets_moved", [])) != 2:
        raise Expectation(f"moved {out.get('owner_assets_moved')}")
    # The second signatory must trace back to a pinned PQ owner, but this wallet can't sign for it:
    # put it at a 2-of-2 script with a key from outside the wallet.
    zx = ctx.name("ZX")
    ctx.wtx("issue", zx, 1, ctx.desc(), "", 0, False)
    ctx.confirm()
    foreign = ctx.node.call("addpqmultisigaddress", 2, [ctx.node.call("getpqpubkey", ctx.node.call("getnewpqaddress")), (b"\x07" * 1312).hex()])
    ctx.wtx("transfer", zx + "!", 1, foreign["asset_destination"])
    ctx.confirm()
    j1 = ctx.node.call("addassetauthaddress", 2, [names[0] + "!", zx + "!"])["address"]
    ctx.wtx("sendtoaddress", j1, 2)
    ctx.confirm()
    if not ctx.ordinary_for(ctx.pq_half(descs[names[0]])):
        ctx.anchor(descs[names[0]])
    ctx.expect_reject(lambda: ctx.wtx("spendassetauth", j1, {ctx.change: 1}), r"cannot authorize")
    return "2-of-3 spent; 1-of-2-held refused"


@case("p2ah_tag_and_freeze", "p2ah", cls="suggested", after=("restricted_setup", "issue_restricted"))
def p2ah_tag_and_freeze(ctx):
    """A P2AH address can be tagged and frozen (bookkeeping records)."""
    j = ctx.node.call("createassetauthaddress", 1, [ctx.fx["rroot"]["name"] + "!"])["address"]
    owner_anchor(ctx, "rqual")
    ctx.wtx("addtagtoaddress", ctx.fx["rqual"]["name"], j)
    owner_anchor(ctx, "rroot")
    ctx.wtx("freezeaddress", ctx.fx["restricted"]["name"], j)
    ctx.confirm()
    if ctx.node.call("checkaddresstag", j, ctx.fx["rqual"]["name"]) is not True:
        raise Expectation("tag missing on the P2AH address")
    return j


# ---------------- mineable assets ----------------

@case("mineable_cost_rule", "mineable")
def mineable_cost_rule(ctx):
    """issuemineabletestrun: 500 RVN floor, 1 RVN per period above it."""
    floor = ctx.node.call("issuemineabletestrun", ctx.name("MC"), 1000, 100, 10)
    big = ctx.node.call("issuemineabletestrun", ctx.name("MC"), 100000, 100, 10)
    if int(float(floor["cost"])) != 500 or int(float(big["cost"])) != 1000:
        raise Expectation(f"floor {floor['cost']}, 1000 periods {big['cost']}")
    return f"floor 500, 1000 periods {big['cost']}"


@case("mineable_param_rules", "mineable")
def mineable_param_rules(ctx):
    """Schedule parameters out of range are refused."""
    n = ctx.name("MP")
    cases = [
        ((n, 1001, 100, 10), r"per-block"),
        ((n, 1000, 100, 0), r"nth-block"),
        ((n, 1000, 100, 10081), r"nth-block"),
        ((n, 1000, 100, 10, 200), r"fund-amt"),
        ((n, 1000, 100, 10, 0, 9), r"units"),
        ((n + "/S", 1000, 100, 10), r"root-invalid"),
    ]
    for params, pat in cases:
        ctx.expect_reject(lambda p=params: ctx.node.call("issuemineabletestrun", *p), pat, str(params))
    return f"{len(cases)} refusals"


@case("mineable_accrual_errors", "mineable")
def mineable_accrual_errors(ctx):
    """getmineableaccrual needs the & prefix and an existing schedule."""
    ctx.expect_reject(lambda: ctx.node.call("getmineableaccrual", ctx.name("GOLD")), r"must use & prefix")
    ctx.expect_reject(lambda: ctx.node.call("getmineableaccrual", "&" + ctx.name("NONE")), r"no active mineable schedule")
    return "both refused"


def mineable_tx(ctx, root_fx, marker, payload, burn):
    """Spend the protected ROOT! plus its anchor, pay the burn, return ROOT! and the anchor, add the schedule output."""
    root, desc = root_fx["name"], root_fx["desc"]
    owner = outpoints(ctx, root + "!")
    if not owner:
        raise Expectation(f"{root}! not in the wallet")
    anchors = ctx.ordinary_for(ctx.pq_half(desc))
    if not anchors:
        ctx.anchor(desc)
        anchors = ctx.ordinary_for(ctx.pq_half(desc))
    anchor = anchors[0]
    need = burn + 0.05
    funds = [u for u in ctx.node.call("listunspent", 1) if u.get("spendable") and float(u["amount"]) >= need
             and u["address"] != ctx.pq_half(desc)]
    if not funds:
        raise Skip(f"no single UTXO of {need} RVN for the burn")
    fund = funds[0]
    inputs = [{"txid": owner[0]["txid"], "vout": owner[0]["vout"]},
              {"txid": anchor["txid"], "vout": anchor["vout"]},
              {"txid": fund["txid"], "vout": fund["vout"]}]
    change = round(float(fund["amount"]) - burn - 0.02, 8)
    outputs = {ISSUE_BURN["regtest"]: burn, desc: {"transfer": {root + "!": 1}},
               ctx.pq_half(desc): float(anchor["amount"]), ctx.change: change}
    raw = T.RawTx(ctx.node.call("createrawtransaction", inputs, T.with_pins(outputs)))
    h160 = bytes.fromhex(ctx.node.call("validateaddress", ctx.asset_id(desc))["scriptPubKey"])[3:23]
    prefix = bytes([0x51, 0x51, 20]) + h160 + bytes([0x75, 0x75])
    raw.add_output(0, T.schedule_script(prefix, marker, payload))
    signed = ctx.node.call("signrawtransaction", raw.hex())
    if not signed.get("complete"):
        raise Expectation(f"signing failed: {signed.get('errors')}")
    return signed["hex"]


@case("mineable_issue", "mineable", cost=500, after=("issue_root_protected",))
def mineable_issue(ctx):
    """A mineable schedule &ROOT issues from the protected ROOT! (owner returned, 500 RVN burned)."""
    rootfx = {"name": ctx.name("MINE"), "desc": ctx.desc()}
    ctx.wtx("issue", rootfx["name"], 1, rootfx["desc"], "", 0, True)
    ctx.confirm()
    ctx.anchor(rootfx["desc"])
    total, per, nth = 100 * T.COIN, 1 * T.COIN, 2
    cost = float(ctx.node.call("issuemineabletestrun", rootfx["name"], 100, 1, nth)["cost"])
    hexstr = mineable_tx(ctx, rootfx, b"M", T.rvnm_payload(rootfx["name"], total, per, nth, allow_ext=True, max_total=200 * T.COIN), cost)
    ctx.send_raw(hexstr)
    ctx.confirm()
    acc = ctx.expect_ok(lambda: ctx.node.call("getmineableaccrual", "&" + rootfx["name"]), "accrual after issue")
    if not ctx.node.call("getassetdata", "&" + rootfx["name"]):
        raise Expectation("&asset metadata missing")
    ctx.fx["mine"] = {**rootfx, "nth": nth, "per": per}
    return f"&{rootfx['name']} schedule active, accrual {acc}"


@case("mineable_schedule_exists", "mineable", after=("mineable_issue",))
def mineable_schedule_exists(ctx):
    """A second schedule for the same root is refused."""
    f = ctx.fx["mine"]
    hexstr = mineable_tx(ctx, f, b"M", T.rvnm_payload(f["name"], 10 * T.COIN, T.COIN, 2), 500)
    return ctx.expect_reject(lambda: ctx.send_raw(hexstr), r"schedule-exists|chaining")


@case("mineable_extend", "mineable", cost=50, after=("mineable_issue",))
def mineable_extend(ctx):
    """An extendable schedule grows by RVNE within its cap, burning 1 RVN per added period."""
    f = ctx.fx["mine"]
    add = 50 * T.COIN
    hexstr = mineable_tx(ctx, f, b"E", T.rvne_payload(f["name"], add), 50)
    ctx.send_raw(hexstr)
    ctx.confirm()
    return "extended by 50 periods"


@case("mineable_extend_cap", "mineable", after=("mineable_extend",))
def mineable_extend_cap(ctx):
    """An extension past the schedule's maximum is refused."""
    f = ctx.fx["mine"]
    hexstr = mineable_tx(ctx, f, b"E", T.rvne_payload(f["name"], 100 * T.COIN), 100)
    return ctx.expect_reject(lambda: ctx.send_raw(hexstr), r"reissue-cap")


@case("mineable_extend_fixed_rate", "mineable", cost=1, after=("mineable_extend_cap",))
def mineable_extend_fixed_rate(ctx):
    """An extension adds periods only. Bytes where a new nth once went change nothing."""
    f = ctx.fx["mine"]
    before = ctx.node.call("getmineableaccrual", "&" + f["name"])
    hexstr = mineable_tx(ctx, f, b"E", T.rvne_payload(f["name"], T.COIN) + struct.pack("<i", 1), 1)
    ctx.send_raw(hexstr)
    ctx.confirm()
    after = ctx.node.call("getmineableaccrual", "&" + f["name"])
    if after["funded_periods"] != before["funded_periods"] + 1:
        raise Expectation(f"funded periods: {before} -> {after}")
    if after["matured_periods"] > before["matured_periods"] + 1:
        raise Expectation(f"maturity sped up: {before} -> {after}")
    return "one period added, rate unchanged"


def claim_outputs(ctx, destination, name, amount):
    """Coinbase outputs claiming an amount at a destination: a 0 sat pin first when it is a PQ holder."""
    raw = T.RawTx(ctx.node.call("createrawtransaction", [{"txid": "00" * 32, "vout": 0}],
                                T.with_pins({destination: {"transfer": {name: amount}}}, pin=0)))
    return [(value, script) for value, script in raw.vout]


@case("mineable_claim", "mineable", private=True, after=("mineable_issue",))
def mineable_claim(ctx):
    """A miner claims matured periods in the coinbase; accrual resets and the claim is a protected &asset."""
    f = ctx.fx["mine"]
    name = "&" + f["name"]
    for _ in range(12):
        if float(ctx.node.call("getmineableaccrual", name)["accrued_miner"]) > 0:
            break
        ctx.mine(1)
    payout = bytes.fromhex(ctx.node.call("validateaddress", ctx.change)["scriptPubKey"])
    dest = ctx.desc()
    tries = []
    for _ in range(3):
        acc = ctx.node.call("getmineableaccrual", name)
        if float(acc["accrued_miner"]) <= 0:
            raise Expectation(f"nothing accrued: {acc}")
        result, bhash = T.mine_coinbase(ctx.node, payout, claim_outputs(ctx, dest, name, float(acc["accrued_miner"])))
        if result is None:
            break
        tries.append(result)
        ctx.mine(1)  # a period may have matured at the next height; retry with the fresh accrual
    else:
        raise Expectation(f"claim blocks refused: {tries}")
    after = ctx.node.call("getmineableaccrual", name)
    if float(after["accrued_miner"]) != 0 or int(after["claimed_periods"]) <= int(acc["claimed_periods"]):
        raise Expectation(f"accrual after claim: {after}")
    return f"claimed {acc['accrued_miner']} {name} in {bhash[:16]}"


@case("mineable_over_claim_refused", "mineable", private=True, after=("mineable_claim",))
def mineable_over_claim_refused(ctx):
    """A coinbase claiming more than has accrued is refused."""
    f = ctx.fx["mine"]
    name = "&" + f["name"]
    acc = ctx.node.call("getmineableaccrual", name)
    too_much = float(acc["accrued_miner"]) + 50  # at most one period (1 unit) can mature in the next block
    dest = ctx.desc()
    payout = bytes.fromhex(ctx.node.call("validateaddress", ctx.change)["scriptPubKey"])
    result, _ = T.mine_coinbase(ctx.node, payout, claim_outputs(ctx, dest, name, too_much))
    if result is None:
        raise Expectation(f"a block claiming {too_much} {name} was accepted with {acc['accrued_miner']} accrued")
    if "pin" in result:
        raise Expectation(f"refused for the pin, not the amount: {result}")
    return f"refused: {result}"


# ---------------- cross-feature ----------------

@case("cross_mineable_with_p2ah_burn", "cross", cost=500)
def cross_mineable_with_p2ah_burn(ctx):
    """One transaction: protected ROOT! authorizes a P2AH(ROOT!) input that pays the mineable issue burn."""
    rootfx = {"name": ctx.name("XMP"), "desc": ctx.desc()}
    ctx.wtx("issue", rootfx["name"], 1, rootfx["desc"], "", 0, True)
    ctx.confirm()
    j = ctx.node.call("addassetauthaddress", 1, [rootfx["name"] + "!"])
    ctx.wtx("sendtoaddress", j["address"], 501)
    ctx.confirm()
    ctx.anchor(rootfx["desc"])  # after funding: an ordinary send may spend an existing anchor
    p2ah_utxo = ctx.node.call("listassetauthutxos", j["address"])[0]
    owner = outpoints(ctx, rootfx["name"] + "!")[0]
    anchor = ctx.ordinary_for(ctx.pq_half(rootfx["desc"]))[0]
    inputs = [{"txid": owner["txid"], "vout": owner["vout"]}, {"txid": anchor["txid"], "vout": anchor["vout"]},
              {"txid": p2ah_utxo["txid"], "vout": p2ah_utxo["vout"]}]
    outputs = {ISSUE_BURN["regtest"]: 500, rootfx["desc"]: {"transfer": {rootfx["name"] + "!": 1}},
               ctx.pq_half(rootfx["desc"]): float(anchor["amount"]), ctx.change: round(float(p2ah_utxo["amount"]) - 500 - 0.02, 8)}
    raw = T.RawTx(ctx.node.call("createrawtransaction", inputs, T.with_pins(outputs)))
    h160 = bytes.fromhex(ctx.node.call("validateaddress", ctx.asset_id(rootfx["desc"]))["scriptPubKey"])[3:23]
    raw.add_output(0, T.schedule_script(bytes([0x51, 0x51, 20]) + h160 + bytes([0x75, 0x75]), b"M",
                                        T.rvnm_payload(rootfx["name"], 10 * T.COIN, T.COIN, 5)))
    spk = ctx.node.call("validateaddress", j["address"])["scriptPubKey"]
    signed = ctx.node.call("signrawtransaction", raw.hex(), [{"txid": p2ah_utxo["txid"], "vout": p2ah_utxo["vout"], "scriptPubKey": spk,
                                                            "amount": p2ah_utxo["amount"], "assetAuthPreimage": j["preimage"]}])
    if not signed.get("complete"):
        raise Expectation(f"signing failed: {signed.get('errors')}")
    ctx.send_raw(signed["hex"])
    ctx.confirm()
    ctx.expect_ok(lambda: ctx.node.call("getmineableaccrual", "&" + rootfx["name"]), "schedule after P2AH-funded issue")
    return f"&{rootfx['name']} issued with the burn paid from {j['address']}"


@case("cross_restricted_on_mineable_root", "cross", cost=500 + 1500, after=("mineable_issue",))
def cross_restricted_on_mineable_root(ctx):
    """A root with a mineable schedule can also carry a restricted asset $ROOT."""
    f = ctx.fx["mine"]
    if not ctx.ordinary_for(ctx.pq_half(f["desc"])):
        ctx.anchor(f["desc"])
    ctx.wtx("issuerestrictedasset", "$" + f["name"], 10, "true", ctx.desc(), "", 0, True)
    ctx.confirm()
    if not ctx.node.call("getassetdata", "$" + f["name"]):
        raise Expectation("restricted asset missing")
    return "$" + f["name"]


@case("cross_sub_after_p2ah_spend", "cross", cost=100, after=("p2ah_fund_and_spend",))
def cross_sub_after_p2ah_spend(ctx):
    """After ROOT! has authorized a P2AH spend, it still authorizes a sub-asset issue."""
    owner_anchor(ctx, "root")
    sub = ctx.fx["root"]["name"] + "/AFTERJ"
    ctx.wtx("issue", sub, 1, ctx.desc(), "", 0, False)
    ctx.confirm()
    if not ctx.node.call("getassetdata", sub):
        raise Expectation("sub-asset missing")
    return sub


@case("cross_restricted_to_pq_holder_tagged", "cross", after=("issue_restricted",))
def cross_restricted_to_pq_holder_tagged(ctx):
    """listtagsforaddress and listaddressrestrictions read the PQ assetID records."""
    tags = ctx.node.call("listtagsforaddress", ctx.asset_id(ctx.fx["tagged"]["desc"]))
    if ctx.fx["rqual"]["name"] not in tags:
        raise Expectation(f"tags: {tags}")
    return f"tags {tags}"

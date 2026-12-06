"""Chain state, RIP-25 post-quantum RVN, protected assets (bit 13), and the classic asset rules."""

from .core import case, Skip, Expectation

REQUIRED_FORKS = ("assets", "messaging_restricted", "transfer_script", "pq_hybrid", "pq_assets", "assetauth", "mineable_assets")


def owner_anchor(ctx, name):
    """Make sure the descriptor holding NAME! (fixture) has a funded anchor."""
    desc = ctx.fx[name]["desc"]
    if not ctx.unspent_for(ctx.pq_half(desc)):
        ctx.anchor(desc)
    return desc


def anchor_all(ctx, asset):
    """Fund the anchor of every program in this wallet that holds the asset (transfers may pick any of them)."""
    descs = {d.split("|", 1)[0]: d for d in ctx.node.call("listpqassetaddresses").get("addresses", [])}
    funded = False
    for op in outpoints(ctx, asset):
        out = ctx.node.call("gettxout", op["txid"], op["vout"], True)
        addrs = (out or {}).get("scriptPubKey", {}).get("addresses", [])
        desc = descs.get(addrs[0]) if addrs else None
        if desc and not ctx.unspent_for(ctx.pq_half(desc)):
            ctx.anchor(desc, mine=False)
            funded = True
    if funded:
        ctx.confirm()


def outpoints(ctx, asset):
    data = ctx.node.call("listmyassets", asset, True)
    entry = data.get(asset) if isinstance(data, dict) else None
    return entry.get("outpoints", []) if entry else []


# ---------------- chain ----------------

@case("deployments_active", "chain")
def deployments_active(ctx):
    """Every asset and RIP-25/P2AH/mineable deployment is active."""
    forks = ctx.node.call("getblockchaininfo").get("bip9_softforks", {})
    off = [f for f in REQUIRED_FORKS if forks.get(f, {}).get("status") != "active"]
    if off:
        raise Expectation("not active: " + ", ".join(off))
    return "active: " + ", ".join(REQUIRED_FORKS)


# ---------------- RIP-25 post-quantum RVN ----------------

@case("pq_address_format", "pq")
def pq_address_format(ctx):
    """getnewpqaddress returns a witness-v2 address that validateaddress marks as post-quantum."""
    addr = ctx.node.call("getnewpqaddress")
    info = ctx.node.call("validateaddress", addr)
    if not (info.get("isvalid") and info.get("ispqaddress") and info.get("witness_version") == 2):
        raise Expectation(f"validateaddress: {info}")
    ctx.fx["pq_rvn"] = addr
    return addr


@case("pq_receive_and_spend", "pq", after=("pq_address_format",))
def pq_receive_and_spend(ctx):
    """RVN sent to a PQ address confirms and can be spent again with an ML-DSA signature."""
    addr = ctx.fx["pq_rvn"]
    ctx.wtx("sendtoaddress", addr, 3)
    ctx.confirm()
    utxo = ctx.expect_ok(lambda: ctx.unspent_for(addr)[0], "finding the PQ output")
    raw = ctx.node.call("createrawtransaction", [{"txid": utxo["txid"], "vout": utxo["vout"]}], {ctx.change: round(float(utxo["amount"]) - 0.01, 8)})
    signed = ctx.node.call("signrawtransaction", raw)
    if not signed.get("complete"):
        raise Expectation(f"could not sign the PQ input: {signed.get('errors')}")
    txid = ctx.send_raw(signed["hex"])
    ctx.confirm()
    tx = ctx.node.call("getrawtransaction", txid, True)
    wit = tx["vin"][0].get("txinwitness", [])
    if len(wit) != 2:
        raise Expectation(f"expected a 2-item ML-DSA witness, got {len(wit)} items")
    return f"spent {utxo['amount']} RVN from {addr[:16]}… with a {len(wit[0]) // 2}-byte signature"


@case("pq_sighash_all_only", "pq", after=("pq_address_format",))
def pq_sighash_all_only(ctx):
    """signrawtransaction will not produce a non-ALL signature for a PQ input."""
    addr = ctx.fx["pq_rvn"]
    ctx.wtx("sendtoaddress", addr, 1)
    ctx.confirm()
    utxo = ctx.unspent_for(addr)[0]
    raw = ctx.node.call("createrawtransaction", [{"txid": utxo["txid"], "vout": utxo["vout"]}], {ctx.change: round(float(utxo["amount"]) - 0.01, 8)})
    signed = ctx.node.call("signrawtransaction", raw, None, None, "NONE")
    if signed.get("complete"):
        raise Expectation("a PQ input was signed with SIGHASH_NONE")
    return "SIGHASH_NONE left the PQ input unsigned"


@case("pq_asset_descriptor", "pq")
def pq_asset_descriptor(ctx):
    """getnewpqassetaddress returns 'assetID|pqaddress' and listpqassetaddresses reports it as active."""
    desc = ctx.desc()
    if desc.count("|") != 1:
        raise Expectation(f"not a descriptor: {desc}")
    listed = ctx.node.call("listpqassetaddresses")
    if not listed.get("active") or desc not in listed.get("addresses", []):
        raise Expectation(f"listpqassetaddresses: active={listed.get('active')}, listed={desc in listed.get('addresses', [])}")
    return desc


@case("pq_recover_bad_ranges", "pq", cls="suggested")
def pq_recover_bad_ranges(ctx):
    """recoverpqkeys refuses an index range over 100 and an inverted height range."""
    ctx.expect_reject(lambda: ctx.node.call("recoverpqkeys", 0, 200, 0, 10), r"Invalid PQ index range")
    ctx.expect_reject(lambda: ctx.node.call("recoverpqkeys", 0, 2, 50, 10), r"Invalid block height range")
    return "both ranges refused"


# ---------------- protected assets (bit 13) ----------------

@case("issue_root_protected", "protected", cost=500)
def issue_root_protected(ctx):
    """A root asset issued to a PQ-only descriptor; NAME and NAME! both land on its program."""
    name = ctx.name("ROOT")
    desc = ctx.desc()
    ctx.wtx("issue", name, 1000, desc, "", 0, True)
    ctx.confirm()
    data = ctx.node.call("getassetdata", name)
    if not data or float(data["amount"]) != 1000:
        raise Expectation(f"getassetdata: {data}")
    if not outpoints(ctx, name + "!"):
        raise Expectation("owner token not in the wallet")
    ctx.fx["root"] = {"name": name, "desc": desc}
    ctx.anchor(desc)
    return f"{name} 1000 to {desc[:20]}…"


@case("issue_to_bare_pq_rejected", "protected")
def issue_to_bare_pq_rejected(ctx):
    """Issuing to a bare witness-v2 address is refused: assets need a PQ-only descriptor."""
    return ctx.expect_reject(lambda: ctx.wtx("issue", ctx.name("BARE"), 1, ctx.node.call("getnewpqaddress"), "", 0, True),
                             r"canonical PQ-only asset destination")


@case("issue_to_legacy_rejected", "protected")
def issue_to_legacy_rejected(ctx):
    """Issuing to a legacy P2PKH address is refused once protected assets are active."""
    return ctx.expect_reject(lambda: ctx.wtx("issue", ctx.name("LEG"), 1, ctx.node.call("getnewaddress"), "", 0, True),
                             r"canonical PQ-only asset destination")


@case("issue_auto_destination", "protected", cost=500)
def issue_auto_destination(ctx):
    """Issuing with an empty destination generates a PQ-only descriptor automatically."""
    name = ctx.name("AUTO")
    ctx.wtx("issue", name, 5, "", "", 0, False)
    ctx.confirm()
    if not ctx.node.call("getassetdata", name):
        raise Expectation("asset missing")
    ctx.fx["locked"] = {"name": name}
    return name


@case("sub_needs_anchor", "protected", after=("issue_root_protected",))
def sub_needs_anchor(ctx):
    """A sub-asset needs the parent owner's anchor: with the anchor locked, the wallet refuses."""
    desc = ctx.fx["root"]["desc"]
    utxos = ctx.unspent_for(ctx.pq_half(desc))
    if not utxos:
        ctx.anchor(desc)
        utxos = ctx.unspent_for(ctx.pq_half(desc))
    lock = [{"txid": u["txid"], "vout": u["vout"]} for u in utxos]
    ctx.node.call("lockunspent", False, lock)
    try:
        return ctx.expect_reject(lambda: ctx.wtx("issue", ctx.fx["root"]["name"] + "/NOANCHOR", 1, ctx.desc(), "", 0, True),
                                 r"funded matching PQ anchor")
    finally:
        ctx.node.call("lockunspent", True, lock)


@case("issue_subasset", "protected", cost=100, after=("issue_root_protected",))
def issue_subasset(ctx):
    """A sub-asset issues once the parent owner is protected and anchored; the owner returns to its program."""
    root = ctx.fx["root"]["name"]
    owner_anchor(ctx, "root")
    sub = root + "/SUB"
    ctx.wtx("issue", sub, 10, ctx.desc(), "", 0, True)
    ctx.confirm()
    if not ctx.node.call("getassetdata", sub):
        raise Expectation("sub-asset missing")
    ctx.fx["sub"] = {"name": sub}
    return sub


@case("issue_unique", "protected", cost=10, after=("issue_root_protected",))
def issue_unique(ctx):
    """Unique assets (quantity 1) issue under a protected root."""
    root = ctx.fx["root"]["name"]
    owner_anchor(ctx, "root")
    ctx.wtx("issueunique", root, ["ONE", "TWO"])
    ctx.confirm()
    for tag in ("ONE", "TWO"):
        d = ctx.node.call("getassetdata", f"{root}#{tag}")
        if not d or float(d["amount"]) != 1:
            raise Expectation(f"{root}#{tag}: {d}")
    return f"{root}#ONE, {root}#TWO"


@case("unique_bad_qty", "protected", after=("issue_root_protected",))
def unique_bad_qty(ctx):
    """A unique asset with quantity 2 is refused."""
    root = ctx.fx["root"]["name"]
    return ctx.expect_reject(lambda: ctx.wtx("issue", f"{root}#BAD", 2, "", "", 0, False), r"Invalid parameters for issuing a unique asset")


@case("issue_msg_channel", "protected", cost=100, after=("issue_root_protected",))
def issue_msg_channel(ctx):
    """A message channel ROOT~CHAN issues under a protected root."""
    root = ctx.fx["root"]["name"]
    owner_anchor(ctx, "root")
    chan = root + "~NEWS"
    ctx.wtx("issue", chan, 1, ctx.desc(), "", 0, False)
    ctx.confirm()
    if not ctx.node.call("getassetdata", chan):
        raise Expectation("channel missing")
    ctx.fx["channel"] = {"name": chan}
    return chan


@case("issue_qualifier", "protected", cost=1000)
def issue_qualifier(ctx):
    """A qualifier #Q issues to a PQ-only descriptor."""
    q = "#" + ctx.name("KYC")
    desc = ctx.desc()
    ctx.wtx("issuequalifierasset", q, 10, desc)
    ctx.confirm()
    if not ctx.node.call("getassetdata", q):
        raise Expectation("qualifier missing")
    ctx.fx["qual"] = {"name": q, "desc": desc}
    ctx.anchor(desc)
    return q


@case("qualifier_qty_limit", "protected")
def qualifier_qty_limit(ctx):
    """A qualifier quantity above 10 is refused."""
    return ctx.expect_reject(lambda: ctx.wtx("issuequalifierasset", "#" + ctx.name("BIG"), 11, ""), r"between 1 and 10")


@case("issue_sub_qualifier", "protected", cost=100, after=("issue_qualifier",))
def issue_sub_qualifier(ctx):
    """A sub-qualifier #Q/#S issues when #Q is protected and anchored; #Q returns to its program."""
    q = ctx.fx["qual"]["name"]
    owner_anchor(ctx, "qual")
    sq = f"{q}/#SUB"
    ctx.wtx("issuequalifierasset", sq, 1, ctx.desc())
    ctx.confirm()
    if not ctx.node.call("getassetdata", sq):
        raise Expectation("sub-qualifier missing")
    return sq


@case("transfer_protected", "protected", after=("issue_root_protected",))
def transfer_protected(ctx):
    """A protected asset transfers to another descriptor; asset change returns to the source program."""
    root = ctx.fx["root"]["name"]
    owner_anchor(ctx, "root")
    dest = ctx.desc()
    ctx.wtx("transfer", root, 2, dest)
    ctx.confirm()
    bal = ctx.node.call("listassetbalancesbyaddress", ctx.asset_id(dest))
    if float(bal.get(root, 0)) != 2:
        raise Expectation(f"destination balance: {bal}")
    ctx.fx["holder"] = {"desc": dest}
    return f"2 {root} to {ctx.asset_id(dest)}"


@case("transfer_to_legacy_rejected", "protected", after=("issue_root_protected",))
def transfer_to_legacy_rejected(ctx):
    """Transferring a protected asset to a legacy address is refused."""
    root = ctx.fx["root"]["name"]
    return ctx.expect_reject(lambda: ctx.wtx("transfer", root, 1, ctx.node.call("getnewaddress")), r"canonical PQ-only asset destination")


@case("transfer_to_p2ah_rejected", "protected", after=("issue_root_protected",))
def transfer_to_p2ah_rejected(ctx):
    """Assets cannot be sent to a P2AH address once protected assets are active."""
    root = ctx.fx["root"]["name"]
    j = ctx.node.call("createassetauthaddress", 1, [root + "!"])["address"]
    return ctx.expect_reject(lambda: ctx.wtx("transfer", root, 1, j), r"canonical PQ-only asset destination")


@case("over_transfer", "protected", after=("issue_root_protected",))
def over_transfer(ctx):
    """Transferring more than the wallet holds is refused."""
    root = ctx.fx["root"]["name"]
    return ctx.expect_reject(lambda: ctx.wtx("transfer", root, 100000000, ctx.desc()), r"Insufficient asset funds")


@case("transfer_zero", "protected", cls="suggested", after=("issue_root_protected",))
def transfer_zero(ctx):
    """A zero-quantity transfer is refused."""
    root = ctx.fx["root"]["name"]
    return ctx.expect_reject(lambda: ctx.wtx("transfer", root, 0, ctx.desc()), r"greater than 0|Amount")


@case("owner_qty_must_be_one", "protected", cls="suggested", after=("issue_root_protected",))
def owner_qty_must_be_one(ctx):
    """An owner token cannot be transferred in a quantity other than 1."""
    root = ctx.fx["root"]["name"]
    return ctx.expect_reject(lambda: ctx.wtx("transfer", root + "!", 2, ctx.desc()), r"Ownership Asset|amount must always be 1|Insufficient")


@case("reissue_protected", "protected", cost=100, after=("issue_root_protected",))
def reissue_protected(ctx):
    """Reissue adds supply; the owner token returns to its own program."""
    root = ctx.fx["root"]["name"]
    owner_anchor(ctx, "root")
    before = float(ctx.node.call("getassetdata", root)["amount"])
    ctx.wtx("reissue", root, 5, ctx.desc())
    ctx.confirm()
    after = float(ctx.node.call("getassetdata", root)["amount"])
    if after != before + 5:
        raise Expectation(f"supply {before} -> {after}")
    if not outpoints(ctx, root + "!"):
        raise Expectation("owner token left the wallet")
    return f"{before:g} -> {after:g}"


@case("reissue_to_legacy_rejected", "protected", after=("issue_root_protected",))
def reissue_to_legacy_rejected(ctx):
    """Reissuing to a legacy address is refused."""
    root = ctx.fx["root"]["name"]
    return ctx.expect_reject(lambda: ctx.wtx("reissue", root, 1, ctx.node.call("getnewaddress")), r"canonical PQ-only asset destination")


@case("reissue_chaining_rejected", "protected", cost=100, after=("issue_root_protected",))
def reissue_chaining_rejected(ctx):
    """A second reissue of the same asset is refused while the first is unconfirmed."""
    root = ctx.fx["root"]["name"]
    owner_anchor(ctx, "root")
    ctx.wtx("reissue", root, 1, ctx.desc())
    try:
        return ctx.expect_reject(lambda: ctx.wtx("reissue", root, 1, ctx.desc()), r"reissue-chaining-not-allowed|anchor|already")
    finally:
        ctx.confirm()


# ---------------- classic asset rules ----------------

@case("name_rules", "classic")
def name_rules(ctx):
    """Invalid names are refused: too long, too short, bad characters, reserved, bad punctuation."""
    bad = {
        "A" * 31: r"greater than max length of 30|Invalid asset name",
        "AB": r"Name must be contain 3 characters|Invalid asset name",
        "bad name": r"invalid characters|Invalid asset name",
        "RAVEN": r"Invalid asset name|reserved",
        "_ABC": r"Invalid asset name|punctuation",
        "ABC..D": r"Invalid asset name|punctuation",
    }
    for n, pat in bad.items():
        ctx.expect_reject(lambda n=n: ctx.wtx("issue", n, 1, "", "", 0, True), pat, n)
    return f"{len(bad)} names refused"


@case("wrong_rpc_for_type", "classic", cls="suggested")
def wrong_rpc_for_type(ctx):
    """The generic issue call refuses restricted, qualifier and owner names."""
    ctx.expect_reject(lambda: ctx.wtx("issue", "$" + ctx.name("X"), 1, "", "", 0, True), r"issuerestricted")
    ctx.expect_reject(lambda: ctx.wtx("issue", "#" + ctx.name("X"), 1, "", "", 0, True), r"issuequalifierasset")
    ctx.expect_reject(lambda: ctx.wtx("issue", ctx.name("X") + "!", 1, "", "", 0, True), r"Unsupported asset type")
    return "three refusals"


@case("units_and_amounts", "classic")
def units_and_amounts(ctx):
    """Units above 8, amounts not divisible by the units, and supply above 21 billion are refused."""
    ctx.expect_reject(lambda: ctx.wtx("issue", ctx.name("U9"), 1, "", "", 9, True), r"units must be between 0-8")
    ctx.expect_reject(lambda: ctx.wtx("issue", ctx.name("FRAC"), 1.5, "", "", 0, True), r"divisible")
    ctx.expect_reject(lambda: ctx.wtx("issue", ctx.name("HUGE"), 21000000001, "", "", 0, True), r"out of range|Amount")
    return "three refusals"


@case("duplicate_name", "classic", after=("issue_root_protected",))
def duplicate_name(ctx):
    """Issuing a name that already exists is refused."""
    return ctx.expect_reject(lambda: ctx.wtx("issue", ctx.fx["root"]["name"], 1, "", "", 0, True), r"already been used|already in the mempool")


@case("reissue_rules", "classic", cost=100, after=("issue_root_protected",))
def reissue_rules(ctx):
    """Reissue cannot lower units, cannot use a malformed IPFS hash, and works with equal units."""
    root = ctx.fx["root"]["name"]
    owner_anchor(ctx, "root")
    ctx.expect_reject(lambda: ctx.wtx("reissue", root, 1, ctx.desc(), "", True, -1, "Qmshort"), r"Invalid IPFS|46 characters")
    ctx.wtx("reissue", root, 1, ctx.desc(), "", True, 2)
    ctx.confirm()
    owner_anchor(ctx, "root")
    ctx.expect_reject(lambda: ctx.wtx("reissue", root, 1, ctx.desc(), "", True, 1), r"unit must be larger")
    units = ctx.node.call("getassetdata", root)["units"]
    if units != 2:
        raise Expectation(f"units now {units}")
    return "IPFS and unit-lowering refused; units raised to 2"


@case("non_reissuable", "classic", after=("issue_auto_destination",))
def non_reissuable(ctx):
    """An asset issued with reissuable=false cannot be reissued."""
    name = ctx.fx["locked"]["name"]
    return ctx.expect_reject(lambda: ctx.wtx("reissue", name, 1, ctx.desc()), r"reissuable is set to false|protected authority|anchor")


@case("owner_not_reissuable", "classic", cls="suggested", after=("issue_root_protected",))
def owner_not_reissuable(ctx):
    """Owner tokens cannot be reissued."""
    root = ctx.fx["root"]["name"]
    return ctx.expect_reject(lambda: ctx.wtx("reissue", root + "!", 1, ctx.desc()), r"Owner Assets are not able to be reissued|Invalid|Unsupported")

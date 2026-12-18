"""Operations under every asset holder form: PQ key (5151), PQ script (5153) and P2AH (5154)."""

from .core import case, Expectation
from .rpc import RpcError
from .cases_assets import outpoints
from .cases_scripts import (FEE, HELD_AT_KEY, HELD_AT_SCRIPT, HELD_BY_P2AH, asset_output_for, asset_outputs,
                            balance, fund_anchors, issue_root, owned_script, require_balance, require_form)
from . import tx as T

REGTEST_P2PKH = 111
IPFS = "QmTqu3Lk3gmTsQVtjU7rYYM37EAW4xNmbuEAp2Mjr4AV7E"
FAILED_VERIFICATION = r"verifier|failed-verification"
NO_AUTHORITY = r"requires an owned protected authority asset"
ISSUE_BURN = "n1issueAssetXXXXXXXXXXXXXXXXWdnemQ"
SUB_BURN = "n1issueSubAssetXXXXXXXXXXXXXbNiH6v"
AMOUNT_MISMATCH = ("bad-mineable-claim-amount", "bad-mineable-fund-amount")


# ---------------- helpers ----------------

def b58check(payload):
    data = payload + T.sha256d(payload)[:4]
    alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    number = int.from_bytes(data, "big")
    text = ""
    while number:
        number, digit = divmod(number, 58)
        text = alphabet[digit] + text
    return "1" * (len(data) - len(data.lstrip(b"\0"))) + text


def held_spk(ctx, destination, name):
    """The scriptPubKey the node builds for an asset output to this destination."""
    return asset_output_for(ctx, destination, name, 1)[1]


def holder_id(ctx, destination, name):
    """The base58 spelling of the 20-byte holder ID inside a protected output."""
    return b58check(bytes([REGTEST_P2PKH]) + held_spk(ctx, destination, name)[3:23])


def spk_of(ctx, address):
    return bytes.fromhex(ctx.node.call("validateaddress", address)["scriptPubKey"])


def script_root(ctx, suffix, quantity=10):
    """A root asset issued with its owner token to a new wallet-owned script."""
    script = owned_script(ctx)
    name = ctx.name(suffix)
    ctx.wtx("issue", name, quantity, script["asset_destination"], "", 0, True)
    ctx.confirm()
    return name, script


def tag_id(script):
    return script["asset_destination"].split("|", 1)[0]


def require_stayed_at_script(ctx, txid, name, script):
    """Every output of an authority token is at the script. If not, say what the wallet can still do with it."""
    forms = [s[:4] for n, _, s in asset_outputs(ctx, txid) if n == name]
    if forms and all(f == HELD_AT_SCRIPT for f in forms):
        return
    # Can the script's own anchor rescue the token? Try it, signed by hand, since the wallet no longer lists the coin.
    fund_anchors(ctx, script["address"])
    coin = held_output(ctx, txid, name, HELD_AT_KEY)
    anchor = anchor_of(ctx, script["address"])
    raw = ctx.node.call("createrawtransaction", [ref(coin), ref(anchor)],
                        T.with_pins({script["asset_destination"]: {"transfer": {name: coin["amount"]}},
                                     script["address"]: round(float(anchor["amount"]) - FEE, 8)}))
    hexstr = ctx.node.call("signrawtransaction", raw)["hex"]
    try:
        rescue = "a rescue with the script's anchor was accepted: " + ctx.send_raw(hexstr)
    except RpcError as exc:
        rescue = "a rescue with the script's anchor is refused: " + exc.text[:80]
    raise Expectation(f"PRODUCT BUG: {name} left the script for forms {forms}, keeping the script's hash as its program, "
                      f"which no key matches; wallet now shows {balance(ctx, name)}; {rescue}")


def owner_still_moves(ctx, name, script):
    """The token at the script can really move: this spends it, with its anchor, back to the script."""
    fund_anchors(ctx, script["address"])
    txid = ctx.wtx("transfer", name, 1, script["asset_destination"])[0]
    ctx.confirm()
    require_stayed_at_script(ctx, txid, name, script)


def vault(ctx, suffix):
    """A P2AH address whose single authority is a new key-held owner token."""
    root, key = issue_root(ctx, suffix)
    info = ctx.node.call("addassetauthaddress", 1, [root + "!"])
    return {"address": info["address"], "preimage": info["preimage"], "root": root, "key": key}


def vault_ready(ctx, box, rvn=5):
    """RVN for the spend and the root's anchor, in one transaction, so that one can't spend the other."""
    ctx.wtx("sendmany", "", {box["address"]: rvn, ctx.pq_half(box["key"]): 2})
    ctx.confirm()


def vault_spend(ctx, box, outputs, what="P2AH spend"):
    vault_ready(ctx, box)
    out = ctx.expect_ok(lambda: ctx.wtx("spendassetauth", box["address"], outputs), what)
    ctx.confirm()
    return out


def auth_utxos(ctx, address):
    return ctx.node.call("listassetauthutxos", address)


def auth_outpoints(ctx, address):
    return sorted((u["txid"], u["vout"]) for u in auth_utxos(ctx, address))


def vault_coin(ctx, address, name):
    coins = [u for u in auth_utxos(ctx, address) if u.get("asset", {}).get("name") == name]
    if not coins:
        raise Expectation(f"no {name} at {address}: {auth_utxos(ctx, address)}")
    return coins[0]


def coin_at(ctx, name, form, identity=None):
    """A wallet coin of this asset in the given form, optionally at one holder ID."""
    for coin in outpoints(ctx, name):
        out = ctx.node.call("gettxout", coin["txid"], coin["vout"], True)
        if out and out["scriptPubKey"]["hex"].startswith(form) and identity in (None, ctx.holder(out["scriptPubKey"]["addresses"][0])):
            return {"txid": coin["txid"], "vout": coin["vout"], "amount": float(out["scriptPubKey"]["asset"]["amount"])}
    raise Expectation(f"the wallet has no {name} in form {form}")


def ref(coin):
    return {"txid": coin["txid"], "vout": coin["vout"]}


def anchor_of(ctx, address):
    """Ordinary RVN at a PQ address to sign with: never a pin, which only spends with its whole batch."""
    coins = ctx.ordinary_for(address)
    if not coins:
        raise Expectation(f"no funded anchor at {address}")
    return max(coins, key=lambda c: float(c["amount"]))  # a refreshed anchor can be too small to pay a fee


def signed_tx(ctx, inputs, outputs):
    """Sign a hand-built transaction, adding the pin every PQ holder paid an asset needs."""
    signed = ctx.node.call("signrawtransaction", ctx.node.call("createrawtransaction", inputs, T.with_pins(outputs)))
    if not signed.get("complete"):
        raise Expectation(f"signing failed: {signed.get('errors')}")
    return signed["hex"]


def raw_move_from_holder(ctx, name, form, anchor_address, destination, amount):
    """A hand-built move: the asset coin and its anchor go in, the amount goes out, the anchor comes back."""
    coin = coin_at(ctx, name, form)
    anchor = anchor_of(ctx, anchor_address)
    if abs(coin["amount"] - amount) > 1e-8:
        raise Expectation(f"coin of {coin['amount']} doesn't match the move of {amount}")
    return signed_tx(ctx, [ref(coin), ref(anchor)],
                     {destination: {"transfer": {name: amount}},
                      anchor_address: round(float(anchor["amount"]) - FEE, 8)})


def indexed_balance(ctx, address, name):
    """Chain state: assets the index records at an address, whatever the wallet thinks."""
    return float(ctx.node.call("listassetbalancesbyaddress", address).get(name, 0))


def require_indexed(ctx, address, name, want):
    got = indexed_balance(ctx, address, name)
    if abs(got - want) > 1e-8:
        raise Expectation(f"{name} at {address} is {got} in the index, expected {want}")


def new_qualifier(ctx, suffix):
    name = "#" + ctx.name(suffix)
    desc = ctx.desc()
    ctx.wtx("issuequalifierasset", name, 10, desc)
    ctx.confirm()
    return {"name": name, "desc": desc}


def tag(ctx, qualifier, target):
    fund_anchors(ctx, ctx.pq_half(qualifier["desc"]))
    txid = ctx.wtx("addtagtoaddress", qualifier["name"], target)[0]
    ctx.confirm()
    return txid


def new_restricted(ctx, suffix, verifier, quantity=100):
    """$ROOT at the root's own key, verified by this string. Tag the key first if the verifier needs it."""
    root, key = issue_root(ctx, suffix, 1)
    return issue_restricted_under(ctx, root, key, verifier, quantity)


def issue_restricted_under(ctx, root, key, verifier, quantity):
    fund_anchors(ctx, ctx.pq_half(key))
    ctx.wtx("issuerestrictedasset", "$" + root, quantity, verifier, key, "", 0, True)
    ctx.confirm()
    return {"root": root, "name": "$" + root, "key": key}


def send_restricted(ctx, fx, amount, destination):
    """Transfer from the root's key to a destination that should accept it."""
    fund_anchors(ctx, ctx.pq_half(fx["key"]))
    txid = ctx.expect_ok(lambda: ctx.wtx("transfer", fx["name"], amount, destination), f"transfer to {destination}")[0]
    ctx.confirm()
    return txid


def set_freeze(ctx, fx, target, frozen):
    fund_anchors(ctx, ctx.pq_half(fx["key"]))
    txid = ctx.wtx("freezeaddress" if frozen else "unfreezeaddress", fx["name"], target)[0]
    ctx.confirm()
    return txid


def require_tag(ctx, address, qualifier, want):
    got = ctx.node.call("checkaddresstag", address, qualifier)
    if got is not want:
        raise Expectation(f"checkaddresstag {address} {qualifier} is {got}, expected {want}")


def require_frozen(ctx, address, name, want):
    got = ctx.node.call("checkaddressrestriction", address, name)
    if got is not want:
        raise Expectation(f"checkaddressrestriction {address} {name} is {got}, expected {want}")


def forget(ctx, *txids):
    """Take reverted or probing transactions out of the mempool and the wallet's view of what's spent."""
    ctx.node.call("clearmempool")
    for txid in txids:
        ctx.node.call("abandontransaction", txid)


def in_mempool(ctx, txid):
    return txid in ctx.node.call("getrawmempool")


# ---------------- authority at a script-held owner token ----------------

# PRODUCT BUG: CreateAssetTransaction returns the token with BuildPQOnlyAssetScript at the default version 2.
@case("script_owner_subasset", "holders", cost=600)
def script_owner_subasset(ctx):
    """A script-held owner token issues a sub-asset and stays at the script."""
    name, script = script_root(ctx, "HSA")
    fund_anchors(ctx, script["address"])
    txid = ctx.wtx("issue", name + "/SUB", 10, ctx.desc(), "", 0, True)[0]
    ctx.confirm()
    if not ctx.node.call("getassetdata", name + "/SUB"):
        raise Expectation("sub-asset missing")
    require_stayed_at_script(ctx, txid, name + "!", script)
    owner_still_moves(ctx, name + "!", script)
    return "sub-asset issued; owner at the script and still moves"


# PRODUCT BUG: CreateAssetTransaction returns the token with BuildPQOnlyAssetScript at the default version 2.
@case("script_owner_unique", "holders", cost=510)
def script_owner_unique(ctx):
    """A script-held owner token issues a unique asset and stays at the script."""
    name, script = script_root(ctx, "HSU")
    fund_anchors(ctx, script["address"])
    txid = ctx.wtx("issueunique", name, ["ONE"])[0]
    ctx.confirm()
    if not ctx.node.call("getassetdata", name + "#ONE"):
        raise Expectation("unique asset missing")
    require_stayed_at_script(ctx, txid, name + "!", script)
    owner_still_moves(ctx, name + "!", script)
    return "unique asset issued; owner at the script and still moves"


# PRODUCT BUG: CreateAssetTransaction returns the token with BuildPQOnlyAssetScript at the default version 2.
@case("script_owner_channel", "holders", cost=600)
def script_owner_channel(ctx):
    """A script-held owner token issues a message channel and stays at the script."""
    name, script = script_root(ctx, "HSC")
    fund_anchors(ctx, script["address"])
    txid = ctx.wtx("issue", name + "~NEWS", 1, ctx.desc(), "", 0, False)[0]
    ctx.confirm()
    if not ctx.node.call("getassetdata", name + "~NEWS"):
        raise Expectation("channel missing")
    require_stayed_at_script(ctx, txid, name + "!", script)
    owner_still_moves(ctx, name + "!", script)
    return "channel issued; owner at the script and still moves"


# PRODUCT BUG: sendmessage rebuilds the destination with EncodePQAssetDestination, which is the key form.
@case("script_channel_sendmessage", "holders", cost=600)
def script_channel_sendmessage(ctx):
    """sendmessage on a channel token at a script keeps the token at the script."""
    script = owned_script(ctx)
    name, key = issue_root(ctx, "HSM")
    fund_anchors(ctx, ctx.pq_half(key))
    channel = name + "~NEWS"
    ctx.wtx("issue", channel, 1, script["asset_destination"], "", 0, False)
    ctx.confirm()
    require_balance(ctx, channel, 1)
    fund_anchors(ctx, script["address"])
    txid = ctx.expect_ok(lambda: ctx.wtx("sendmessage", channel, IPFS), "sendmessage on a script-held channel")[0]
    ctx.confirm()
    require_stayed_at_script(ctx, txid, channel, script)
    owner_still_moves(ctx, channel, script)
    return "message sent; channel token at the script and still moves"


# PRODUCT BUG: as above.
@case("script_owner_sendmessage", "holders", cost=500)
def script_owner_sendmessage(ctx):
    """sendmessage on a script-held owner token keeps the token at the script."""
    name, script = script_root(ctx, "HSO")
    fund_anchors(ctx, script["address"])
    txid = ctx.expect_ok(lambda: ctx.wtx("sendmessage", name + "!", IPFS), "sendmessage on a script-held owner")[0]
    ctx.confirm()
    require_stayed_at_script(ctx, txid, name + "!", script)
    owner_still_moves(ctx, name + "!", script)
    return "message sent; owner at the script and still moves"


# PRODUCT BUG: CreateAssetTransaction returns the token with BuildPQOnlyAssetScript at the default version 2.
@case("script_owner_restricted", "holders", cost=2000)
def script_owner_restricted(ctx):
    """A script-held owner token issues a restricted asset and stays at the script."""
    name, script = script_root(ctx, "HSR")
    fund_anchors(ctx, script["address"])
    txid = ctx.wtx("issuerestrictedasset", "$" + name, 100, "true", ctx.desc(), "", 0, True)[0]
    ctx.confirm()
    if not ctx.node.call("getassetdata", "$" + name):
        raise Expectation("restricted asset missing")
    require_stayed_at_script(ctx, txid, name + "!", script)
    owner_still_moves(ctx, name + "!", script)
    return "restricted asset issued; owner at the script and still moves"


# PRODUCT BUG: as above for the returned qualifier unit; the qualifier change does stay at the script.
@case("script_qualifier_subqualifier", "holders", cost=1100)
def script_qualifier_subqualifier(ctx):
    """A script-held qualifier issues a sub-qualifier and stays at the script."""
    script = owned_script(ctx)
    name = "#" + ctx.name("HSQ")
    ctx.wtx("issuequalifierasset", name, 3, script["asset_destination"])
    ctx.confirm()
    fund_anchors(ctx, script["address"])
    sub = name + "/#SUB"
    txid = ctx.wtx("issuequalifierasset", sub, 1, ctx.desc())[0]
    ctx.confirm()
    if not ctx.node.call("getassetdata", sub):
        raise Expectation("sub-qualifier missing")
    require_stayed_at_script(ctx, txid, name, script)
    require_balance(ctx, name, 3)
    fund_anchors(ctx, script["address"])
    moved = ctx.wtx("transferqualifier", name, 1, script["asset_destination"])[0]
    ctx.confirm()
    require_stayed_at_script(ctx, moved, name, script)
    return "sub-qualifier issued; qualifier at the script and still moves"


@case("script_qualifier_tag_untag", "holders", cost=1000)
def script_qualifier_tag_untag(ctx):
    """A script-held qualifier tags and untags, and every unit stays at the script."""
    script = owned_script(ctx)
    name = "#" + ctx.name("HST")
    ctx.wtx("issuequalifierasset", name, 5, script["asset_destination"])
    ctx.confirm()
    target = ctx.asset_id(ctx.desc())
    fund_anchors(ctx, script["address"])
    added = ctx.wtx("addtagtoaddress", name, target)[0]
    ctx.confirm()
    require_tag(ctx, target, name, True)
    require_stayed_at_script(ctx, added, name, script)
    fund_anchors(ctx, script["address"])
    removed = ctx.wtx("removetagfromaddress", name, target)[0]
    ctx.confirm()
    require_tag(ctx, target, name, False)
    require_stayed_at_script(ctx, removed, name, script)
    require_balance(ctx, name, 5)
    return "tagged and untagged; 5 units at the script"


def restricted_with_owner_at_script(ctx, suffix):
    """$ROOT issued while its owner was at a key, then the owner token moved to a script."""
    fx = new_restricted(ctx, suffix, "true")
    script = owned_script(ctx)
    fund_anchors(ctx, ctx.pq_half(fx["key"]))
    moved = ctx.wtx("transfer", fx["root"] + "!", 1, script["asset_destination"])[0]
    ctx.confirm()
    require_form(ctx, moved, fx["root"] + "!", HELD_AT_SCRIPT)
    return fx, script


@case("script_owner_freeze_unfreeze", "holders", cost=2000)
def script_owner_freeze_unfreeze(ctx):
    """A script-held owner token freezes and unfreezes an address, and stays at the script."""
    fx, script = restricted_with_owner_at_script(ctx, "HSF")
    target = ctx.asset_id(fx["key"])
    fund_anchors(ctx, script["address"])
    frozen = ctx.wtx("freezeaddress", fx["name"], target)[0]
    ctx.confirm()
    require_frozen(ctx, target, fx["name"], True)
    require_stayed_at_script(ctx, frozen, fx["root"] + "!", script)
    fund_anchors(ctx, script["address"])
    thawed = ctx.wtx("unfreezeaddress", fx["name"], target)[0]
    ctx.confirm()
    require_frozen(ctx, target, fx["name"], False)
    require_stayed_at_script(ctx, thawed, fx["root"] + "!", script)
    owner_still_moves(ctx, fx["root"] + "!", script)
    return "froze and unfroze; owner at the script and still moves"


@case("script_owner_global_freeze", "holders", cost=2000)
def script_owner_global_freeze(ctx):
    """A script-held owner token freezes and unfreezes a restricted asset globally, and stays at the script."""
    fx, script = restricted_with_owner_at_script(ctx, "HSG")
    fund_anchors(ctx, script["address"])
    frozen = ctx.wtx("freezerestrictedasset", fx["name"])[0]
    ctx.confirm()
    if ctx.node.call("checkglobalrestriction", fx["name"]) is not True:
        raise Expectation("checkglobalrestriction isn't true")
    require_stayed_at_script(ctx, frozen, fx["root"] + "!", script)
    fund_anchors(ctx, ctx.pq_half(fx["key"]))
    ctx.expect_reject(lambda: ctx.wtx("transfer", fx["name"], 1, ctx.desc()), r"globally frozen")
    fund_anchors(ctx, script["address"])
    thawed = ctx.wtx("unfreezerestrictedasset", fx["name"])[0]
    ctx.confirm()
    if ctx.node.call("checkglobalrestriction", fx["name"]) is not False:
        raise Expectation("still globally frozen")
    require_stayed_at_script(ctx, thawed, fx["root"] + "!", script)
    owner_still_moves(ctx, fx["root"] + "!", script)
    return "froze and unfroze globally; owner at the script and still moves"


@case("script_owner_reissue_restricted", "holders", cost=2100)
def script_owner_reissue_restricted(ctx):
    """A script-held owner token reissues a restricted asset, changes its verifier and stays at the script."""
    fx, script = restricted_with_owner_at_script(ctx, "HSV")
    fund_anchors(ctx, script["address"])
    txid = ctx.wtx("reissuerestrictedasset", fx["name"], 5, fx["key"], True, "true")[0]
    ctx.confirm()
    require_stayed_at_script(ctx, txid, fx["root"] + "!", script)
    require_indexed(ctx, ctx.asset_id(fx["key"]), fx["name"], 105)
    owner_still_moves(ctx, fx["root"] + "!", script)
    return "reissued; owner at the script and still moves"


@case("script_transferfromaddress", "holders", cost=500)
def script_transferfromaddress(ctx):
    """transferfromaddress moves an asset from a script named by its destination, with change at the script."""
    name, script = script_root(ctx, "HSD", 30)
    fund_anchors(ctx, script["address"])
    txid = ctx.expect_ok(lambda: ctx.wtx("transferfromaddress", name, script["asset_destination"], 4, ctx.desc()), "transferfromaddress")[0]
    ctx.confirm()
    amounts = sorted((a, s[:4]) for n, a, s in asset_outputs(ctx, txid) if n == name)
    if amounts != [(4.0, HELD_AT_KEY), (26.0, HELD_AT_SCRIPT)]:
        raise Expectation(f"outputs: {amounts}")
    return "4 out, 26 stayed at the script"


# ---------------- authority at a P2AH-held owner token ----------------

def owner_at_vault(ctx, suffix):
    """A vault holding the owner token of a second root, whose restricted asset already exists."""
    box = vault(ctx, suffix)
    fx = new_restricted(ctx, suffix + "T", "true")
    fund_anchors(ctx, ctx.pq_half(fx["key"]))
    moved = ctx.wtx("transfer", fx["root"] + "!", 1, box["address"])[0]
    ctx.confirm()
    require_form(ctx, moved, fx["root"] + "!", HELD_BY_P2AH)
    return box, fx


@case("p2ah_owner_wallet_issues_refused", "holders", cost=2500)
def p2ah_owner_wallet_issues_refused(ctx):
    """Wallet issue RPCs can't use a P2AH-held owner token: each refuses clearly and the token doesn't move."""
    box, fx = owner_at_vault(ctx, "HPI")
    root = fx["root"]
    coin = vault_coin(ctx, box["address"], root + "!")
    dest = ctx.desc()
    no_token = r"Wallet doesn't have asset: " + root + "!"
    attempts = [
        ("sub-asset", lambda: ctx.wtx("issue", root + "/SUB", 1, dest, "", 0, True), NO_AUTHORITY),
        ("unique", lambda: ctx.wtx("issueunique", root, ["ONE"]), NO_AUTHORITY),
        ("channel", lambda: ctx.wtx("issue", root + "~NEWS", 1, dest, "", 0, False), NO_AUTHORITY),
        ("reissue", lambda: ctx.wtx("reissue", root, 1, dest), no_token),
        ("restricted reissue", lambda: ctx.wtx("reissuerestrictedasset", fx["name"], 1, dest), no_token),
    ]
    for what, call, reason in attempts:
        ctx.expect_reject(call, reason, what)
    if ctx.node.call("getrawmempool"):
        raise Expectation(f"a refused call left a transaction: {ctx.node.call('getrawmempool')}")
    after = vault_coin(ctx, box["address"], root + "!")
    if ref(after) != ref(coin):
        raise Expectation(f"the owner token moved: {ref(coin)} -> {ref(after)}")
    return f"{len(attempts)} refusals; {root}! didn't move"


@case("p2ah_owner_new_restricted_refused", "holders", cost=1000)
def p2ah_owner_new_restricted_refused(ctx):
    """issuerestrictedasset can't use a P2AH-held owner token, and the token doesn't move."""
    box = vault(ctx, "HPR")
    root, key = issue_root(ctx, "HPN")
    fund_anchors(ctx, ctx.pq_half(key))
    ctx.wtx("transfer", root + "!", 1, box["address"])
    ctx.confirm()
    coin = vault_coin(ctx, box["address"], root + "!")
    refused = ctx.expect_reject(lambda: ctx.wtx("issuerestrictedasset", "$" + root, 1, "true", ctx.desc(), "", 0, True), NO_AUTHORITY)
    if ref(vault_coin(ctx, box["address"], root + "!")) != ref(coin):
        raise Expectation("the owner token moved")
    return refused


@case("p2ah_owner_admin_refused", "holders", cost=2500)
def p2ah_owner_admin_refused(ctx):
    """Freeze RPCs and transfer can't use a P2AH-held owner token; each refuses clearly and it doesn't move."""
    box, fx = owner_at_vault(ctx, "HPA")
    root = fx["root"]
    coin = vault_coin(ctx, box["address"], root + "!")
    target = ctx.asset_id(fx["key"])
    ctx.expect_reject(lambda: ctx.wtx("freezeaddress", fx["name"], target), NO_AUTHORITY, "freezeaddress")
    ctx.expect_reject(lambda: ctx.wtx("unfreezeaddress", fx["name"], target), NO_AUTHORITY, "unfreezeaddress")
    ctx.expect_reject(lambda: ctx.wtx("freezerestrictedasset", fx["name"]), NO_AUTHORITY, "freezerestrictedasset")
    ctx.expect_reject(lambda: ctx.wtx("unfreezerestrictedasset", fx["name"]), NO_AUTHORITY, "unfreezerestrictedasset")
    ctx.expect_reject(lambda: ctx.wtx("transfer", root + "!", 1, ctx.desc()), r"Wallet doesn't have asset", "transfer")
    ctx.expect_reject(lambda: ctx.wtx("sendmessage", root + "!", IPFS), r"Wallet doesn't own the asset_name", "sendmessage")
    require_frozen(ctx, target, fx["name"], False)
    if ref(vault_coin(ctx, box["address"], root + "!")) != ref(coin):
        raise Expectation("the owner token moved")
    return f"6 refusals; {root}! didn't move"


@case("p2ah_qualifier_wallet_refused", "holders", cost=1500)
def p2ah_qualifier_wallet_refused(ctx):
    """A P2AH-held qualifier can't tag or issue through wallet RPCs, and it moves out through spendassetauth."""
    box = vault(ctx, "HPQ")
    qualifier = new_qualifier(ctx, "HPZ")
    fund_anchors(ctx, ctx.pq_half(qualifier["desc"]))
    ctx.wtx("transferqualifier", qualifier["name"], 10, box["address"])
    ctx.confirm()
    coin = vault_coin(ctx, box["address"], qualifier["name"])
    target = ctx.asset_id(ctx.desc())
    ctx.expect_reject(lambda: ctx.wtx("addtagtoaddress", qualifier["name"], target), NO_AUTHORITY, "addtagtoaddress")
    ctx.expect_reject(lambda: ctx.wtx("issuequalifierasset", qualifier["name"] + "/#SUB", 1, ctx.desc()), NO_AUTHORITY, "sub-qualifier")
    require_tag(ctx, target, qualifier["name"], False)
    if ref(vault_coin(ctx, box["address"], qualifier["name"])) != ref(coin):
        raise Expectation("the qualifier moved")
    dest = ctx.desc()
    vault_spend(ctx, box, {dest: {"transfer": {qualifier["name"]: 10}}}, "moving the qualifier out")
    require_balance(ctx, qualifier["name"], 10)
    fund_anchors(ctx, ctx.pq_half(dest))
    ctx.wtx("addtagtoaddress", qualifier["name"], target)
    ctx.confirm()
    require_tag(ctx, target, qualifier["name"], True)
    return "2 refusals; moved out, then tagged"


@case("p2ah_owner_moves_out", "holders", cost=1000)
def p2ah_owner_moves_out(ctx):
    """A P2AH-held owner token moves out through spendassetauth and then authorizes wallet operations."""
    box = vault(ctx, "HPM")
    root, key = issue_root(ctx, "HPO")
    fund_anchors(ctx, ctx.pq_half(key))
    ctx.wtx("transfer", root + "!", 1, box["address"])
    ctx.confirm()
    ctx.expect_reject(lambda: ctx.wtx("issue", root + "/SUB", 1, ctx.desc(), "", 0, True), NO_AUTHORITY)
    dest = owned_script(ctx)
    out = vault_spend(ctx, box, {dest["asset_destination"]: {"transfer": {root + "!": 1}}}, "moving the owner out")
    require_form(ctx, out["txid"], root + "!", HELD_AT_SCRIPT)
    if root + "!" in [u.get("asset", {}).get("name") for u in auth_utxos(ctx, box["address"])]:
        raise Expectation("the token is still listed at the P2AH")
    require_balance(ctx, root + "!", 1)
    fund_anchors(ctx, dest["address"])
    moved = ctx.wtx("transfer", root + "!", 1, ctx.desc())[0]
    ctx.confirm()
    require_form(ctx, moved, root + "!", HELD_AT_KEY)
    return f"{root}! left the P2AH, moved through a script and on to a key"


@case("p2ah_owner_raw_issue", "holders", cost=1100)
def p2ah_owner_raw_issue(ctx):
    """Consensus accepts a hand-built sub-asset issue whose parent owner is P2AH-held and authorized by its root."""
    box = vault(ctx, "HPW")
    root, key = issue_root(ctx, "HPX")
    fund_anchors(ctx, ctx.pq_half(key))
    ctx.wtx("transfer", root + "!", 1, box["address"])
    ctx.confirm()
    vault_ready(ctx, box, rvn=120)
    held = vault_coin(ctx, box["address"], root + "!")
    authority = coin_at(ctx, box["root"] + "!", HELD_AT_KEY)
    anchor = anchor_of(ctx, ctx.pq_half(box["key"]))
    pay = [u for u in auth_utxos(ctx, box["address"]) if "asset" not in u][0]
    sub = root + "/RAW"
    dest = ctx.desc()
    raw = ctx.node.call("createrawtransaction", [ref(held), ref(authority), ref(anchor), ref(pay)], T.with_pins({
        ctx.node.call("getnewaddress"): round(float(pay["amount"]) - 100 - FEE, 8),
        ctx.pq_half(box["key"]): float(anchor["amount"]),
        box["key"]: {"transfer": {box["root"] + "!": 1}},
        box["address"]: {"transfer": {root + "!": 1}},
        SUB_BURN: 100,
        dest: {"issue": {"asset_name": sub, "asset_quantity": 5, "units": 0, "reissuable": 1, "has_ipfs": 0}},
    }))
    signed = ctx.node.call("signrawtransaction", raw)
    if not signed.get("complete"):
        raise Expectation(f"signing failed: {signed.get('errors')}")
    txid = ctx.send_raw(signed["hex"])
    ctx.confirm()
    if not ctx.node.call("getassetdata", sub):
        raise Expectation("sub-asset missing")
    require_form(ctx, txid, root + "!", HELD_BY_P2AH)
    return "sub-asset issued; the owner token stayed at the P2AH"


# ---------------- restricted assets at each holder ----------------

@case("restricted_script_needs_tag", "holders", cost=3000)
def restricted_script_needs_tag(ctx):
    """A script holder needs the verifier's tag at its holder ID: refused without it, allowed with it."""
    qualifier = new_qualifier(ctx, "HRQ")
    root, key = issue_root(ctx, "HRS", 1)
    tag(ctx, qualifier, ctx.asset_id(key))
    fx = issue_restricted_under(ctx, root, key, qualifier["name"], 100)
    script = owned_script(ctx)
    fund_anchors(ctx, ctx.pq_half(key))
    refused = ctx.expect_reject(lambda: ctx.wtx("transfer", fx["name"], 10, script["asset_destination"]), FAILED_VERIFICATION)
    fund_anchors(ctx, ctx.pq_half(qualifier["desc"]))
    ctx.expect_reject(lambda: ctx.wtx("addtagtoaddress", qualifier["name"], script["address"]), r"do not support RIP-25")
    tag(ctx, qualifier, tag_id(script))
    txid = send_restricted(ctx, fx, 10, script["asset_destination"])
    forms = sorted(s[:4] for n, _, s in asset_outputs(ctx, txid) if n == fx["name"])
    if HELD_AT_SCRIPT not in forms:
        raise Expectation(f"outputs: {forms}")
    require_indexed(ctx, tag_id(script), fx["name"], 10)
    return refused


@case("restricted_p2ah_needs_tag", "holders", cost=3500)
def restricted_p2ah_needs_tag(ctx):
    """A P2AH needs the verifier's tag at its own address: refused without it, allowed with it."""
    qualifier = new_qualifier(ctx, "HRP")
    root, key = issue_root(ctx, "HRH", 1)
    tag(ctx, qualifier, ctx.asset_id(key))
    fx = issue_restricted_under(ctx, root, key, qualifier["name"], 100)
    box = vault(ctx, "HRV")
    fund_anchors(ctx, ctx.pq_half(key))
    refused = ctx.expect_reject(lambda: ctx.wtx("transfer", fx["name"], 10, box["address"]), FAILED_VERIFICATION)
    tag(ctx, qualifier, box["address"])
    require_tag(ctx, box["address"], qualifier["name"], True)
    if qualifier["name"] not in ctx.node.call("listtagsforaddress", box["address"]):
        raise Expectation(f"listtagsforaddress: {ctx.node.call('listtagsforaddress', box['address'])}")
    txid = send_restricted(ctx, fx, 10, box["address"])
    if not any(n == fx["name"] and s.startswith(HELD_BY_P2AH) for n, _, s in asset_outputs(ctx, txid)):
        raise Expectation("the asset isn't held by the P2AH")
    if float(vault_coin(ctx, box["address"], fx["name"])["asset"]["amount"]) != 10:
        raise Expectation(f"listassetauthutxos: {auth_utxos(ctx, box['address'])}")
    return refused


@case("restricted_holder_id_tag_not_p2ah", "holders", cost=3500)
def restricted_holder_id_tag_not_p2ah(ctx):
    """A tag at a P2AH's 20-byte holder ID doesn't qualify the P2AH, through the wallet or consensus."""
    qualifier = new_qualifier(ctx, "HRI")
    root, key = issue_root(ctx, "HRJ", 1)
    tag(ctx, qualifier, ctx.asset_id(key))
    fx = issue_restricted_under(ctx, root, key, qualifier["name"], 100)
    box = vault(ctx, "HRK")
    twin = holder_id(ctx, box["address"], box["root"] + "!")
    tag(ctx, qualifier, twin)
    require_tag(ctx, twin, qualifier["name"], True)
    require_tag(ctx, box["address"], qualifier["name"], False)
    fund_anchors(ctx, ctx.pq_half(key))
    ctx.expect_reject(lambda: ctx.wtx("transfer", fx["name"], 10, box["address"]), FAILED_VERIFICATION, "wallet")
    hexstr = spend_held(ctx, coin_at(ctx, fx["name"], HELD_AT_KEY), fx["name"], ctx.pq_half(key), box["address"])
    refused = ctx.expect_reject(lambda: ctx.send_raw(hexstr), r"bad-txns-null-verifier-address-failed-verification", "consensus")
    return refused


def key_coin(ctx, txid, name, holder):
    """The output of this transaction at this key holder (a key's change is in the same form)."""
    for out in ctx.node.call("getrawtransaction", txid, True)["vout"]:
        spk = out["scriptPubKey"]
        if spk.get("asset", {}).get("name") == name and ctx.holder(spk["addresses"][0]) == ctx.asset_id(holder):
            return {"txid": txid, "vout": out["n"], "amount": float(spk["asset"]["amount"])}
    raise Expectation(f"no {name} at {holder} in {txid}")


def held_output(ctx, txid, name, form):
    """A named output of a transaction, by hand: listmyassets leaves a frozen coin out."""
    for out in ctx.node.call("getrawtransaction", txid, True)["vout"]:
        spk = out["scriptPubKey"]
        if spk["hex"].startswith(form) and spk.get("asset", {}).get("name") == name:
            return {"txid": txid, "vout": out["n"], "amount": float(spk["asset"]["amount"])}
    raise Expectation(f"no {name} in form {form} in {txid}")


def spend_held(ctx, coin, name, anchor_address, destination=None):
    """Sign a move of one coin with its anchor, returning the anchor less the fee."""
    anchor = anchor_of(ctx, anchor_address)
    outputs = {destination or ctx.desc(): {"transfer": {name: coin["amount"]}},
               anchor_address: round(float(anchor["amount"]) - FEE, 8)}
    return signed_tx(ctx, [ref(coin), ref(anchor)], outputs)


def freeze_stops_moves(ctx, fx, target, coin, anchor_address):
    """Frozen: consensus refuses moving the coin. Unfrozen: the same move is accepted."""
    set_freeze(ctx, fx, target, True)
    require_frozen(ctx, target, fx["name"], True)
    fund_anchors(ctx, anchor_address)
    hexstr = spend_held(ctx, coin, fx["name"], anchor_address)
    refused = ctx.expect_reject(lambda: ctx.send_raw(hexstr), r"bad-txns-restricted-asset-transfer-from-frozen-address")
    set_freeze(ctx, fx, target, False)
    require_frozen(ctx, target, fx["name"], False)
    fund_anchors(ctx, anchor_address)
    ctx.send_raw(spend_held(ctx, coin, fx["name"], anchor_address))
    ctx.confirm()
    return refused


@case("restricted_freeze_key", "holders", cost=2000)
def restricted_freeze_key(ctx):
    """A freeze at a key holder's ID stops consensus accepting a move; unfreezing allows it."""
    fx = new_restricted(ctx, "HFK", "true")
    holder = ctx.desc()
    txid = send_restricted(ctx, fx, 10, holder)
    return freeze_stops_moves(ctx, fx, ctx.asset_id(holder), key_coin(ctx, txid, fx["name"], holder), ctx.pq_half(holder))


@case("restricted_freeze_script", "holders", cost=2000)
def restricted_freeze_script(ctx):
    """A freeze at a script holder's ID stops consensus accepting a move; unfreezing allows it."""
    fx = new_restricted(ctx, "HFS", "true")
    script = owned_script(ctx)
    txid = send_restricted(ctx, fx, 10, script["asset_destination"])
    return freeze_stops_moves(ctx, fx, tag_id(script), held_output(ctx, txid, fx["name"], HELD_AT_SCRIPT), script["address"])


@case("restricted_freeze_p2ah", "holders", cost=2500)
def restricted_freeze_p2ah(ctx):
    """A freeze at a P2AH's address stops moves, a freeze at its 20-byte ID doesn't, and unfreezing allows it."""
    fx = new_restricted(ctx, "HFP", "true")
    box = vault(ctx, "HFV")
    send_restricted(ctx, fx, 40, box["address"])
    recipient = ctx.desc()
    twin = holder_id(ctx, box["address"], box["root"] + "!")
    set_freeze(ctx, fx, twin, True)
    require_frozen(ctx, twin, fx["name"], True)
    require_frozen(ctx, box["address"], fx["name"], False)
    vault_spend(ctx, box, {recipient: {"transfer": {fx["name"]: 1}}}, "spend with only the 20-byte ID frozen")
    set_freeze(ctx, fx, box["address"], True)
    require_frozen(ctx, box["address"], fx["name"], True)
    vault_ready(ctx, box)
    refused = ctx.expect_reject(lambda: ctx.wtx("spendassetauth", box["address"], {recipient: {"transfer": {fx["name"]: 1}}}), r"frozen")
    set_freeze(ctx, fx, box["address"], False)
    vault_spend(ctx, box, {recipient: {"transfer": {fx["name"]: 1}}}, "spend after unfreezing")
    return refused


def negation_env(ctx, suffix):
    bad = new_qualifier(ctx, suffix + "B")
    fx = new_restricted(ctx, suffix, "!" + bad["name"])
    return bad, fx


def negated_holder_checks(ctx, fx, bad, destination, identity, coin, anchor_address):
    """The holder takes #BAD: it can't receive through the wallet or consensus, can't keep change, can empty itself."""
    tag(ctx, bad, identity)
    require_tag(ctx, identity, bad["name"], True)
    fund_anchors(ctx, ctx.pq_half(fx["key"]), anchor_address)
    refused = ctx.expect_reject(lambda: ctx.wtx("transfer", fx["name"], 1, destination), FAILED_VERIFICATION, "to the tagged holder")
    source = coin_at(ctx, fx["name"], HELD_AT_KEY, ctx.asset_id(fx["key"]))
    hexstr = spend_held(ctx, source, fx["name"], ctx.pq_half(fx["key"]), destination)
    ctx.expect_reject(lambda: ctx.send_raw(hexstr), r"bad-txns-null-verifier-address-failed-verification", "raw to the tagged holder")
    anchor = anchor_of(ctx, anchor_address)
    keep = signed_tx(ctx, [ref(coin), ref(anchor)],
                     {ctx.desc(): {"transfer": {fx["name"]: 4}}, destination: {"transfer": {fx["name"]: 6}},
                      anchor_address: round(float(anchor["amount"]) - FEE, 8)})
    ctx.expect_reject(lambda: ctx.send_raw(keep), r"bad-txns-null-verifier-address-failed-verification", "change at the tagged holder")
    ctx.send_raw(spend_held(ctx, coin, fx["name"], anchor_address))
    ctx.confirm()
    return refused


@case("negation_key_holder", "holders", cost=3000)
def negation_key_holder(ctx):
    """With verifier !#BAD a key holder receives until tagged; tagged, it can't receive or keep change, but can empty itself."""
    bad, fx = negation_env(ctx, "HNK")
    holder = ctx.desc()
    txid = send_restricted(ctx, fx, 10, holder)
    coin = key_coin(ctx, txid, fx["name"], holder)
    return negated_holder_checks(ctx, fx, bad, holder, ctx.asset_id(holder), coin, ctx.pq_half(holder))


@case("negation_script_holder", "holders", cost=3000)
def negation_script_holder(ctx):
    """With verifier !#BAD a script holder receives until tagged at its ID; tagged, it can't receive or keep change, but can empty itself."""
    bad, fx = negation_env(ctx, "HNS")
    script = owned_script(ctx)
    txid = send_restricted(ctx, fx, 10, script["asset_destination"])
    coin = held_output(ctx, txid, fx["name"], HELD_AT_SCRIPT)
    return negated_holder_checks(ctx, fx, bad, script["asset_destination"], tag_id(script), coin, script["address"])


def require_form_any(ctx, txid, name, form):
    if not any(n == name and s.startswith(form) for n, _, s in asset_outputs(ctx, txid)):
        raise Expectation(f"no {name} output in form {form}: {[s[:4] for n, _, s in asset_outputs(ctx, txid) if n == name]}")


@case("negation_p2ah_holder", "holders", cost=3500)
def negation_p2ah_holder(ctx):
    """With verifier !#BAD a tag at a P2AH's 20-byte ID doesn't count; a tag at its address refuses it and its change."""
    bad, fx = negation_env(ctx, "HNP")
    box = vault(ctx, "HNV")
    twin = holder_id(ctx, box["address"], box["root"] + "!")
    tag(ctx, bad, twin)
    require_tag(ctx, box["address"], bad["name"], False)
    txid = send_restricted(ctx, fx, 10, box["address"])
    require_form_any(ctx, txid, fx["name"], HELD_BY_P2AH)
    tag(ctx, bad, box["address"])
    require_tag(ctx, box["address"], bad["name"], True)
    fund_anchors(ctx, ctx.pq_half(fx["key"]))
    refused = ctx.expect_reject(lambda: ctx.wtx("transfer", fx["name"], 1, box["address"]), FAILED_VERIFICATION, "to a tagged P2AH")
    source = coin_at(ctx, fx["name"], HELD_AT_KEY, ctx.asset_id(fx["key"]))
    hexstr = spend_held(ctx, source, fx["name"], ctx.pq_half(fx["key"]), box["address"])
    ctx.expect_reject(lambda: ctx.send_raw(hexstr), r"bad-txns-null-verifier-address-failed-verification", "raw to a tagged P2AH")
    recipient = ctx.desc()
    vault_ready(ctx, box)
    ctx.expect_reject(lambda: ctx.wtx("spendassetauth", box["address"], {recipient: {"transfer": {fx["name"]: 4}}}),
                      r"bad-txns-null-verifier-address-failed-verification", "change at a tagged P2AH")
    ctx.expect_ok(lambda: ctx.wtx("spendassetauth", box["address"], {recipient: {"transfer": {fx["name"]: 10}}}), "emptying a tagged P2AH")
    ctx.confirm()
    require_balance(ctx, fx["name"], 100)
    return refused


# ---------------- the mineable fund, at the P2AH of the owner token (private chain) ----------------

NTH = 2
COINBASE_MATURITY = 100


def fund_schedule_tx(ctx, root, key, prefix):
    """A schedule for &ROOT with this prefix, paying 3 of every 10 units to the fund. Signed hex."""
    fund_anchors(ctx, ctx.pq_half(key))
    burn = float(ctx.node.call("issuemineabletestrun", root, 100, 10, NTH)["cost"])
    owner = coin_at(ctx, root + "!", HELD_AT_KEY)
    anchor = anchor_of(ctx, ctx.pq_half(key))
    pay = [u for u in ctx.node.call("listunspent", 1) if u.get("spendable") and float(u["amount"]) >= burn + FEE
           and u["address"] != ctx.pq_half(key)][0]
    raw = T.RawTx(ctx.node.call("createrawtransaction", [ref(owner), ref(anchor), ref(pay)], T.with_pins({
        ISSUE_BURN: burn,
        key: {"transfer": {root + "!": 1}},
        ctx.pq_half(key): float(anchor["amount"]),
        ctx.change: round(float(pay["amount"]) - burn - FEE, 8)})))
    raw.add_output(0, T.schedule_script(prefix, b"M", T.rvnm_payload(root, 100 * T.COIN, 10 * T.COIN, NTH, fund=3 * T.COIN)))
    signed = ctx.node.call("signrawtransaction", raw.hex())
    if not signed.get("complete"):
        raise Expectation(f"signing failed: {signed.get('errors')}")
    return signed["hex"]


def fund_schedule(ctx, suffix):
    """A schedule whose fund is the P2AH of its own owner token. Returns its name and that P2AH."""
    box = vault(ctx, suffix)
    root, key = box["root"], box["key"]
    ctx.send_raw(fund_schedule_tx(ctx, root, key, held_spk(ctx, box["address"], root + "!")[:25]))
    ctx.confirm()
    name = "&" + root
    ctx.fx["schedule " + name] = ctx.tip()[0]
    return name, box


def accrued(ctx, name):
    """Mine to a height with a matured period, where the next block doesn't mature another. Returns the exact accrual."""
    start = ctx.fx["schedule " + name]
    for _ in range(2 * NTH + 2):
        acc = ctx.node.call("getmineableaccrual", name)
        if float(acc["accrued_miner"]) > 0 and (ctx.tip()[0] + 1 - start) % NTH:
            return acc
        ctx.mine(1)
    raise Expectation(f"nothing accrued for {name}: {acc}")


def held_spk_amount(ctx, destination, name, amount):
    return asset_output_for(ctx, destination, name, amount)[1]


def claim_outputs(ctx, destination, name, amount):
    """Coinbase outputs claiming an amount at a destination: a 0 sat pin first when it is a PQ holder (not a P2AH)."""
    pin = [(0, spk_of(ctx, ctx.pq_half(destination)))] if "|" in destination else []
    return pin + [(0, held_spk_amount(ctx, destination, name, amount))]


def submit_claim(ctx, name, build_outputs):
    """Submit a coinbase claim for the exact accrual. Returns (result, block hash, accrual)."""
    acc = accrued(ctx, name)
    result, bhash = T.mine_coinbase(ctx.node, spk_of(ctx, ctx.change), build_outputs(acc))
    return result, bhash, acc


def two_claims(ctx, name, miner_destination, fund_destination):
    return lambda acc: (claim_outputs(ctx, miner_destination, name, float(acc["accrued_miner"])) +
                        claim_outputs(ctx, fund_destination, name, float(acc["accrued_fund"])))


def require_claimed(ctx, name, result, bhash, acc):
    if result is not None or not bhash:
        raise Expectation(f"the claim block was refused: {result} (accrual {acc})")
    now = ctx.node.call("getmineableaccrual", name)
    if int(now["claimed_periods"]) <= int(acc["claimed_periods"]):
        raise Expectation(f"claim not recorded: {now}")


def coinbase_coin(ctx, bhash, name, form):
    """The coinbase output of a claim block holding this asset in this form."""
    return held_output(ctx, ctx.node.call("getblock", bhash)["tx"][0], name, form)


def refused_claim(ctx, name, build_outputs):
    """ConnectBlock reports every claim error as bad-mineable-coinbase, so a case proves the cause with a control block."""
    result, _, acc = submit_claim(ctx, name, build_outputs)
    if result != "bad-mineable-coinbase":
        raise Expectation(f"expected bad-mineable-coinbase, got {result}: accrual {acc}")
    return result


@case("mineable_fund_elsewhere_refused", "holders", private=True, cost=500)
def mineable_fund_elsewhere_refused(ctx):
    """A schedule with a fund share can only name the P2AH of its own owner token."""
    box = vault(ctx, "HMS")
    root, key = box["root"], box["key"]
    script = owned_script(ctx)
    other = vault(ctx, "HMU")
    fund_spk = held_spk(ctx, box["address"], root + "!")
    for label, prefix in (("a script", held_spk(ctx, script["asset_destination"], root + "!")[:25]),
                          ("its owner key", held_spk(ctx, key, root + "!")[:25]),
                          ("another root's P2AH", held_spk(ctx, other["address"], root + "!")[:25]),
                          ("the fund's ID in key form", bytes([0x51, 0x51]) + fund_spk[2:25]),
                          ("the fund's ID in script form", bytes([0x51, 0x53]) + fund_spk[2:25])):
        hexstr = fund_schedule_tx(ctx, root, key, prefix)
        ctx.expect_reject(lambda: ctx.send_raw(hexstr), r"mineable-fund-destination", label)
    # Control: the same transaction with the fund's own prefix
    ctx.send_raw(fund_schedule_tx(ctx, root, key, fund_spk[:25]))
    ctx.confirm()
    ctx.expect_ok(lambda: ctx.node.call("getmineableaccrual", "&" + root), "schedule at its own fund")
    return "5 other destinations refused, the fund's own accepted"


@case("mineable_fund_p2ah_claim_and_move", "holders", private=True, cost=500)
def mineable_fund_p2ah_claim_and_move(ctx):
    """A schedule's fund share is claimed in a coinbase, and only its owner token can then move it."""
    name, box = fund_schedule(ctx, "HMP")
    result, bhash, acc = submit_claim(ctx, name, two_claims(ctx, name, ctx.desc(), box["address"]))
    require_claimed(ctx, name, result, bhash, acc)
    coin = coinbase_coin(ctx, bhash, name, HELD_BY_P2AH)
    if abs(coin["amount"] - float(acc["accrued_fund"])) > 1e-8:
        raise Expectation(f"fund output {coin['amount']}, accrued {acc['accrued_fund']}")
    ctx.mine(COINBASE_MATURITY + 1)
    listed = vault_coin(ctx, box["address"], name)
    dest = ctx.desc()
    out = vault_spend(ctx, box, {dest: {"transfer": {name: coin["amount"]}}}, "moving the fund share")
    require_form_any(ctx, out["txid"], name, HELD_AT_KEY)
    return f"claimed {listed['asset']['amount']} {name} at the P2AH and moved it"


@case("mineable_fund_other_holder_refused", "holders", private=True, cost=500)
def mineable_fund_other_holder_refused(ctx):
    """A coinbase can't pay the fund share to another holder, or skip it."""
    name, box = fund_schedule(ctx, "HMZ")
    other = vault(ctx, "HMW")
    refused_claim(ctx, name, two_claims(ctx, name, ctx.desc(), ctx.desc()))  # the fund share at another holder
    refused_claim(ctx, name, two_claims(ctx, name, ctx.desc(), other["address"]))  # at the P2AH of another root
    refused_claim(ctx, name, lambda acc: claim_outputs(ctx, ctx.desc(), name, float(acc["accrued_miner"])))  # no fund share
    refused_claim(ctx, name, lambda acc: claim_outputs(ctx, ctx.desc(), name, float(acc["accrued_amount"])))  # the miner takes it all
    # Control: the correct claim at the same height is accepted, so those refusals came from where the fund share went.
    result, bhash, acc = submit_claim(ctx, name, two_claims(ctx, name, ctx.desc(), box["address"]))
    require_claimed(ctx, name, result, bhash, acc)
    return f"4 refusals and an accepted control for {name}"


def refused_after_control(ctx, name, result, fund_holder):
    if result != "bad-mineable-coinbase":
        raise Expectation(f"expected bad-mineable-coinbase, got {result}")
    good, bhash, acc = submit_claim(ctx, name, two_claims(ctx, name, ctx.desc(), fund_holder))
    require_claimed(ctx, name, good, bhash, acc)
    return f"refused: {result}; the same claim in the right form is accepted"


def wrong_form_claim(ctx, name, fund_destination, wrong_byte):
    """The fund claim for this holder rewritten to another protected form: same holder ID, same program."""
    def build(acc):
        fund = bytearray(held_spk_amount(ctx, fund_destination, name, float(acc["accrued_fund"])))
        fund[1] = wrong_byte
        return claim_outputs(ctx, ctx.desc(), name, float(acc["accrued_miner"])) + [(0, bytes(fund))]
    return build


@case("mineable_fund_wrong_form_script", "holders", private=True, cost=500)
def mineable_fund_wrong_form_script(ctx):
    """A coinbase can't pay the fund share in script form: same holder ID, but no script hashes to the P2AH's program."""
    name, box = fund_schedule(ctx, "HMA")
    result, bhash, acc = submit_claim(ctx, name, wrong_form_claim(ctx, name, box["address"], 0x53))
    if result is None:
        raise Expectation(f"PRODUCT BUG: a miner put the fund share ({acc['accrued_fund']}) of {name} in 5153 form in block {bhash}, "
                          "where it's unspendable")
    return refused_after_control(ctx, name, result, box["address"])


@case("mineable_fund_wrong_form_key", "holders", private=True, cost=500)
def mineable_fund_wrong_form_key(ctx):
    """A coinbase can't pay the fund share in key form: same holder ID, but no key hashes to the P2AH's program."""
    name, box = fund_schedule(ctx, "HMC")
    result, bhash, acc = submit_claim(ctx, name, wrong_form_claim(ctx, name, box["address"], 0x51))
    if result is None:
        raise Expectation(f"PRODUCT BUG: a miner put the fund share ({acc['accrued_fund']}) of {name} in 5151 form in block {bhash}, "
                          "where it's unspendable")
    return refused_after_control(ctx, name, result, box["address"])


# ---------------- rewards at a script and at a P2AH (private chain) ----------------

REWARD = 50


def snapshot_all_at(ctx, suffix, destination):
    """An asset entirely at this destination, with a snapshot behind the tip that the rewards can use."""
    name, key = issue_root(ctx, suffix, 100)
    fund_anchors(ctx, ctx.pq_half(key))
    ctx.wtx("transfer", name, 100, destination)
    ctx.confirm()
    snap = ctx.tip()[0] + 2
    ctx.node.call("requestsnapshot", name, snap)
    ctx.mine(8)
    return name, snap


def outputs_in_blocks(ctx, start):
    """Every non-coinbase output mined from this height on, as (value, script hex, asset)."""
    found = []
    for height in range(start, ctx.tip()[0] + 1):
        for txid in ctx.node.call("getblock", ctx.node.call("getblockhash", height))["tx"][1:]:
            for out in ctx.node.call("getrawtransaction", txid, True)["vout"]:
                found.append((float(out["value"]), out["scriptPubKey"]["hex"], out["scriptPubKey"].get("asset")))
    return found


def distribute(ctx, name, snap, asset, amount):
    start = ctx.tip()[0] + 1
    ctx.expect_ok(lambda: ctx.node.call("distributereward", name, snap, asset, amount), "distributereward")
    for _ in range(5):
        ctx.mine(1)
    return start, ctx.node.call("getdistributestatus", name, snap, asset, amount)


def rvn_landing_report(ctx, start):
    """Where a missing RVN reward went, and whether this wallet can sign for it."""
    report = []
    for height in range(start, ctx.tip()[0] + 1):
        for txid in ctx.node.call("getblock", ctx.node.call("getblockhash", height))["tx"][1:]:
            for out in ctx.node.call("getrawtransaction", txid, True)["vout"]:
                if not out["scriptPubKey"].get("asset") and 0.9 * REWARD <= float(out["value"]) <= REWARD:
                    raw = ctx.node.call("createrawtransaction", [{"txid": txid, "vout": out["n"]}], {ctx.change: 1})
                    report.append(f"{out['value']} at {out['scriptPubKey']['hex'][:12]}.. signable="
                                  f"{ctx.node.call('signrawtransaction', raw).get('complete')}")
    return report


def asset_reward_landings(ctx, start, asset):
    return sorted({(float(a["amount"]), h[:4]) for _, h, a in outputs_in_blocks(ctx, start) if a and a["name"] == asset})


# PRODUCT BUG: rewards.cpp pays any program from CollectPQHolderPrograms as WitnessV2PQDestination.
@case("reward_rvn_to_script_holder", "holders", private=True, cost=500)
def reward_rvn_to_script_holder(ctx):
    """An RVN reward for a script holder lands at the script (witness v3), where the script can spend it."""
    script = owned_script(ctx)
    name, snap = snapshot_all_at(ctx, "HWS", script["asset_destination"])
    start, status = distribute(ctx, name, snap, "RVN", REWARD)
    coins = ctx.ordinary_for(script["address"])  # the reward, not the pin of the transfer to the script
    paid = sum(float(c["amount"]) for c in coins)
    if paid < 0.9 * REWARD:
        raise Expectation(f"PRODUCT BUG: {paid} RVN reached the script; {rvn_landing_report(ctx, start)}; 5220 is witness v2 with the "
                          f"script's program, which no key matches; wanted 5320 (status {status['Status']})")
    outpoint = max(coins, key=lambda c: float(c["amount"]))
    signed = signed_tx(ctx, [ref(outpoint)], {ctx.change: round(float(outpoint["amount"]) - FEE, 8)})
    ctx.send_raw(signed)
    ctx.confirm()
    return f"{paid} RVN at the script, then spent"


# PRODUCT BUG: as above.
@case("reward_rvn_to_p2ah_holder", "holders", private=True, cost=1000)
def reward_rvn_to_p2ah_holder(ctx):
    """An RVN reward for a P2AH holder lands at the P2AH (witness v4), where spendassetauth can spend it."""
    box = vault(ctx, "HWV")
    name, snap = snapshot_all_at(ctx, "HWP", box["address"])
    start, status = distribute(ctx, name, snap, "RVN", REWARD)
    paid = sum(float(u["amount"]) for u in auth_utxos(ctx, box["address"]) if "asset" not in u)
    if paid < 0.9 * REWARD:
        raise Expectation(f"PRODUCT BUG: {paid} RVN reached the P2AH; {rvn_landing_report(ctx, start)}; 5220 is witness v2 with the "
                          f"P2AH's program, which no key matches; wanted 5420 (status {status['Status']})")
    fund_anchors(ctx, ctx.pq_half(box["key"]))
    ctx.expect_ok(lambda: ctx.wtx("spendassetauth", box["address"], {ctx.change: round(0.8 * paid, 8)}), "spending the reward")
    ctx.confirm()
    return f"{paid} RVN at the P2AH, then spent"


def distribution_asset(ctx, suffix):
    name, key = issue_root(ctx, suffix, 1000)
    return name, key


@case("reward_asset_to_key_holder", "holders", private=True, cost=1000)
def reward_asset_to_key_holder(ctx):
    """An asset reward for a key holder lands in key form and the holder can move it."""
    holder = ctx.desc()
    name, snap = snapshot_all_at(ctx, "HWK", holder)
    asset, key = distribution_asset(ctx, "HWD")
    fund_anchors(ctx, ctx.pq_half(key))
    start, status = distribute(ctx, name, snap, asset, REWARD)
    landed = asset_reward_landings(ctx, start, asset)
    if (float(REWARD), HELD_AT_KEY) not in landed or indexed_balance(ctx, ctx.asset_id(holder), asset) != REWARD:
        raise Expectation(f"asset reward landed at {landed}; status {status}")
    return f"{landed}"


# PRODUCT BUG: rewards.cpp encodes any program with EncodePQAssetDestination, the key form.
@case("reward_asset_to_script_holder", "holders", private=True, cost=1000)
def reward_asset_to_script_holder(ctx):
    """An asset reward for a script holder lands in script form (5153) and the script can move it."""
    script = owned_script(ctx)
    name, snap = snapshot_all_at(ctx, "HWT", script["asset_destination"])
    asset, key = distribution_asset(ctx, "HWE")
    fund_anchors(ctx, ctx.pq_half(key))
    start, status = distribute(ctx, name, snap, asset, REWARD)
    landed = asset_reward_landings(ctx, start, asset)
    if (float(REWARD), HELD_AT_SCRIPT) not in landed:
        raise Expectation(f"PRODUCT BUG: the asset reward landed at {landed}, not in form {HELD_AT_SCRIPT}; wallet holds "
                          f"{balance(ctx, asset)} of 1000 issued; status {status['Status']}")
    fund_anchors(ctx, script["address"])
    txid = ctx.send_raw(raw_move_from_holder(ctx, asset, HELD_AT_SCRIPT, script["address"], ctx.desc(), REWARD))
    ctx.confirm()
    require_form_any(ctx, txid, asset, HELD_AT_KEY)
    return f"{landed}, then moved"


# PRODUCT BUG: as above.
@case("reward_asset_to_p2ah_holder", "holders", private=True, cost=1500)
def reward_asset_to_p2ah_holder(ctx):
    """An asset reward for a P2AH holder lands in P2AH form (5154) and spendassetauth can move it."""
    box = vault(ctx, "HWU")
    name, snap = snapshot_all_at(ctx, "HWQ", box["address"])
    asset, key = distribution_asset(ctx, "HWF")
    fund_anchors(ctx, ctx.pq_half(key))
    start, status = distribute(ctx, name, snap, asset, REWARD)
    landed = asset_reward_landings(ctx, start, asset)
    if (float(REWARD), HELD_BY_P2AH) not in landed:
        raise Expectation(f"PRODUCT BUG: the asset reward landed at {landed}, not in form {HELD_BY_P2AH}; wallet holds "
                          f"{balance(ctx, asset)} of 1000 issued; status {status['Status']}")
    dest = ctx.desc()
    out = vault_spend(ctx, box, {dest: {"transfer": {asset: REWARD}}}, "moving the asset reward")
    require_form_any(ctx, out["txid"], asset, HELD_AT_KEY)
    return f"{landed}, then moved"


# PRODUCT BUG (minor): the snapshot lists a P2AH under its 20-byte ID, so its own address doesn't match an exception.
@case("reward_exception_p2ah_address", "holders", cls="suggested", private=True, cost=1000)
def reward_exception_p2ah_address(ctx):
    """distributereward's exception list excludes a P2AH named by its own address, as it does by its 20-byte ID."""
    box = vault(ctx, "HWX")
    name, key = issue_root(ctx, "HWY", 100)
    fund_anchors(ctx, ctx.pq_half(key))
    txid = ctx.wtx("transfer", name, 50, box["address"])[0]
    ctx.confirm()
    twin = holder_id(ctx, box["address"], name)
    require_form_any(ctx, txid, name, HELD_BY_P2AH)
    snap = ctx.tip()[0] + 2
    ctx.node.call("requestsnapshot", name, snap)
    ctx.mine(8)
    key_spk = spk_of(ctx, ctx.pq_half(key)).hex()

    def paid_to_key(amount, exception):
        start = ctx.tip()[0] + 1
        ctx.expect_ok(lambda: ctx.node.call("distributereward", name, snap, "RVN", amount, exception), "distributereward")
        ctx.mine(5)
        return (sum(v for v, h, a in outputs_in_blocks(ctx, start) if not a and h == key_spk),
                sorted(v for v, h, a in outputs_in_blocks(ctx, start) if not a and v <= amount))

    control, _ = paid_to_key(40, twin)
    if abs(control - 40) > 1e-8:
        raise Expectation(f"control: with the 20-byte ID excepted the key holder received {control} of 40")
    got, outputs = paid_to_key(REWARD, box["address"])
    if abs(got - REWARD) > 1e-8:
        raise Expectation(f"PRODUCT BUG: with the P2AH's address excepted the key holder received {got} of {REWARD}, "
                          f"though the 20-byte ID excludes it; outputs {outputs}")
    return f"excluded by either spelling; the key holder received all {REWARD} RVN"


# ---------------- reorgs (private chain) ----------------

class Reverted:
    """Invalidate a block for the body; reconsider it afterwards even if the body raises, so later cases see the tip."""

    def __init__(self, ctx, bhash):
        self.ctx, self.bhash, self.done = ctx, bhash, False

    def __enter__(self):
        self.ctx.node.call("invalidateblock", self.bhash)
        return self

    def restore(self):
        if not self.done:
            self.ctx.node.call("reconsiderblock", self.bhash)
            self.done = True

    def __exit__(self, *_exc):
        self.restore()
        return False


@case("reorg_issue_at_script", "holders", private=True, cost=500)
def reorg_issue_at_script(ctx):
    """An asset issued to a script goes away with its block and comes back in script form, spendable."""
    script = owned_script(ctx)
    name = ctx.name("HGI")
    txid = ctx.wtx("issue", name, 20, script["asset_destination"], "", 0, True)[0]
    bhash = ctx.confirm()
    with Reverted(ctx, bhash) as r:
        if ctx.node.call("getassetdata", name):
            raise Expectation("the asset survived its block")
        require_indexed(ctx, tag_id(script), name, 0)
        forget(ctx, txid)
        if balance(ctx, name) != 0:
            raise Expectation(f"the wallet still shows {balance(ctx, name)} {name}")
        r.restore()
    if not ctx.node.call("getassetdata", name):
        raise Expectation("the asset wasn't restored")
    require_indexed(ctx, tag_id(script), name, 20)
    require_stayed_at_script(ctx, txid, name, script)
    require_balance(ctx, name, 20)
    fund_anchors(ctx, script["address"])
    ctx.expect_ok(lambda: ctx.wtx("transfer", name, 20, ctx.desc()), "spending after reconsider")
    ctx.confirm()
    return "gone, restored, spent"


@case("reorg_transfer_to_script", "holders", private=True, cost=500)
def reorg_transfer_to_script(ctx):
    """A transfer to a script reverts with its block (old holder can spend) and returns on reconsider (script can spend)."""
    script = owned_script(ctx)
    name, key = issue_root(ctx, "HGS", 100)
    fund_anchors(ctx, ctx.pq_half(key))
    txid = ctx.wtx("transfer", name, 40, script["asset_destination"])[0]
    bhash = ctx.confirm()
    require_indexed(ctx, tag_id(script), name, 40)
    with Reverted(ctx, bhash) as r:
        require_indexed(ctx, tag_id(script), name, 0)
        require_indexed(ctx, ctx.asset_id(key), name, 100)
        forget(ctx, txid)
        require_balance(ctx, name, 100)
        probe = ctx.expect_ok(lambda: ctx.wtx("transfer", name, 1, ctx.desc()), "spending at the old holder")[0]
        forget(ctx, probe)
        r.restore()
    require_indexed(ctx, tag_id(script), name, 40)
    require_indexed(ctx, ctx.asset_id(key), name, 60)
    require_balance(ctx, name, 100)
    fund_anchors(ctx, script["address"])
    moved = ctx.send_raw(raw_move_from_holder(ctx, name, HELD_AT_SCRIPT, script["address"], ctx.desc(), 40))
    ctx.confirm()
    require_form_any(ctx, moved, name, HELD_AT_KEY)
    return "reverted to the key and spent; restored to the script and spent"


@case("reorg_spend_from_script", "holders", private=True, cost=500)
def reorg_spend_from_script(ctx):
    """A spend from a script reverts with its block, and the same coin and anchor spend again."""
    name, script = script_root(ctx, "HGR", 30)
    fund_anchors(ctx, script["address"])
    dest = ctx.desc()
    hexstr = raw_move_from_holder(ctx, name, HELD_AT_SCRIPT, script["address"], dest, 30)
    txid = ctx.send_raw(hexstr)
    bhash = ctx.confirm()
    require_indexed(ctx, ctx.asset_id(dest), name, 30)
    with Reverted(ctx, bhash) as r:
        require_indexed(ctx, ctx.asset_id(dest), name, 0)
        require_indexed(ctx, tag_id(script), name, 30)
        forget(ctx, txid)
        other = ctx.send_raw(raw_move_from_holder(ctx, name, HELD_AT_SCRIPT, script["address"], ctx.desc(), 30))
        forget(ctx, other)
        r.restore()
    require_indexed(ctx, ctx.asset_id(dest), name, 30)
    require_indexed(ctx, tag_id(script), name, 0)
    return "reverted, spent elsewhere in the mempool, restored"


@case("reorg_transfer_to_p2ah", "holders", private=True, cost=1000)
def reorg_transfer_to_p2ah(ctx):
    """A transfer to a P2AH reverts with its block (old holder can spend) and returns on reconsider (P2AH can spend)."""
    box = vault(ctx, "HGV")
    name, key = issue_root(ctx, "HGP", 100)
    fund_anchors(ctx, ctx.pq_half(key))
    txid = ctx.wtx("transfer", name, 40, box["address"])[0]
    bhash = ctx.confirm()
    require_indexed(ctx, box["address"], name, 40)
    with Reverted(ctx, bhash) as r:
        require_indexed(ctx, box["address"], name, 0)
        forget(ctx, txid)
        if any(u.get("asset", {}).get("name") == name for u in auth_utxos(ctx, box["address"])):
            raise Expectation(f"listassetauthutxos still shows {name}: {auth_utxos(ctx, box['address'])}")
        require_balance(ctx, name, 100)
        probe = ctx.expect_ok(lambda: ctx.wtx("transfer", name, 1, ctx.desc()), "spending at the old holder")[0]
        forget(ctx, probe)
        r.restore()
    require_indexed(ctx, box["address"], name, 40)
    vault_coin(ctx, box["address"], name)
    dest = ctx.desc()
    vault_spend(ctx, box, {dest: {"transfer": {name: 40}}}, "P2AH spend after reconsider")
    require_indexed(ctx, ctx.asset_id(dest), name, 40)
    return "reverted to the key and spent; restored to the P2AH and spent"


@case("reorg_freeze_p2ah", "holders", private=True, cost=2500)
def reorg_freeze_p2ah(ctx):
    """A freeze on a P2AH goes with its block, so the P2AH can spend; on reconsider it's frozen again."""
    fx = new_restricted(ctx, "HGF", "true")
    box = vault(ctx, "HGB")
    send_restricted(ctx, fx, 40, box["address"])
    recipient = ctx.desc()
    ctx.wtx("sendmany", "", {box["address"]: 5, ctx.pq_half(box["key"]): 2, ctx.pq_half(fx["key"]): 2})
    ctx.confirm()
    txid = ctx.wtx("freezeaddress", fx["name"], box["address"])[0]
    bhash = ctx.confirm()
    require_frozen(ctx, box["address"], fx["name"], True)
    with Reverted(ctx, bhash) as r:
        require_frozen(ctx, box["address"], fx["name"], False)
        forget(ctx, txid)
        probe = ctx.expect_ok(lambda: ctx.wtx("spendassetauth", box["address"], {recipient: {"transfer": {fx["name"]: 1}}}),
                              "spending with the freeze reverted")["txid"]
        forget(ctx, probe)
        r.restore()
    require_frozen(ctx, box["address"], fx["name"], True)
    vault_ready(ctx, box)
    refused = ctx.expect_reject(lambda: ctx.wtx("spendassetauth", box["address"], {recipient: {"transfer": {fx["name"]: 1}}}), r"frozen")
    set_freeze(ctx, fx, box["address"], False)
    vault_spend(ctx, box, {recipient: {"transfer": {fx["name"]: 1}}}, "spending after unfreezing")
    return refused


@case("reorg_tag_p2ah", "holders", private=True, cost=3000)
def reorg_tag_p2ah(ctx):
    """A tag on a P2AH goes with its block, so the P2AH can't receive; on reconsider it can, and can spend it."""
    qualifier = new_qualifier(ctx, "HGQ")
    root, key = issue_root(ctx, "HGT", 1)
    tag(ctx, qualifier, ctx.asset_id(key))
    fx = issue_restricted_under(ctx, root, key, qualifier["name"], 100)
    box = vault(ctx, "HGU")
    fund_anchors(ctx, ctx.pq_half(qualifier["desc"]), ctx.pq_half(fx["key"]))
    txid = ctx.wtx("addtagtoaddress", qualifier["name"], box["address"])[0]
    bhash = ctx.confirm()
    require_tag(ctx, box["address"], qualifier["name"], True)
    if box["address"] not in ctx.node.call("listaddressesfortag", qualifier["name"]):
        raise Expectation("listaddressesfortag misses the P2AH")
    with Reverted(ctx, bhash) as r:
        require_tag(ctx, box["address"], qualifier["name"], False)
        if box["address"] in ctx.node.call("listaddressesfortag", qualifier["name"]):
            raise Expectation("listaddressesfortag still has the P2AH after invalidate")
        forget(ctx, txid)
        anchor_of(ctx, ctx.pq_half(fx["key"]))
        ctx.expect_reject(lambda: ctx.wtx("transfer", fx["name"], 10, box["address"]), FAILED_VERIFICATION, "with the tag reverted")
        r.restore()
    require_tag(ctx, box["address"], qualifier["name"], True)
    send_restricted(ctx, fx, 10, box["address"])
    recipient = ctx.desc()
    tag(ctx, qualifier, ctx.asset_id(recipient))
    vault_spend(ctx, box, {recipient: {"transfer": {fx["name"]: 10}}}, "spending after reconsider")
    return "reverted, refused, restored, received, spent"


@case("reorg_p2ah_spend_repeats", "holders", private=True, cost=1000)
def reorg_p2ah_spend_repeats(ctx):
    """After invalidating a P2AH spend, listassetauthutxos shows the original coins and the spend can be repeated."""
    box = vault(ctx, "HGA")
    name, key = issue_root(ctx, "HGC", 100)
    fund_anchors(ctx, ctx.pq_half(key))
    ctx.wtx("transfer", name, 100, box["address"])
    ctx.confirm()
    vault_ready(ctx, box)
    original = auth_outpoints(ctx, box["address"])
    if len(original) != 2:
        raise Expectation(f"expected an asset and an RVN coin: {original}")
    dest = ctx.desc()
    out = ctx.expect_ok(lambda: ctx.wtx("spendassetauth", box["address"], {dest: {"transfer": {name: 30}}}), "first spend")
    bhash = ctx.confirm()
    spent = auth_outpoints(ctx, box["address"])
    if set(spent) & set(original):
        raise Expectation(f"original coins still listed after the spend: {spent}")
    with Reverted(ctx, bhash) as r:
        require_indexed(ctx, ctx.asset_id(dest), name, 0)
        require_indexed(ctx, box["address"], name, 100)
        if not in_mempool(ctx, out["txid"]):
            raise Expectation("the reverted spend isn't back in the mempool")
        forget(ctx, out["txid"])
        back = auth_outpoints(ctx, box["address"])
        if back != original:
            raise Expectation(f"listassetauthutxos after invalidate: {back}, expected {original}")
        again = ctx.expect_ok(lambda: ctx.wtx("spendassetauth", box["address"], {dest: {"transfer": {name: 30}}}), "repeated spend")
        forget(ctx, again["txid"])
        if auth_outpoints(ctx, box["address"]) != original:
            raise Expectation("abandoning the repeat didn't return the coins")
        r.restore()
    if auth_outpoints(ctx, box["address"]) != spent:
        raise Expectation(f"after reconsider: {auth_outpoints(ctx, box['address'])}, expected {spent}")
    require_indexed(ctx, ctx.asset_id(dest), name, 30)
    return f"{len(original)} coins back and spent again in the mempool; first spend restored by reconsider"


@case("reorg_mineable_fund_claim", "holders", private=True, cost=1000)
def reorg_mineable_fund_claim(ctx):
    """Invalidating a coinbase claim puts the accrual back and drops the fund coin; reconsider restores both."""
    name, box = fund_schedule(ctx, "HGE")
    result, bhash, acc = submit_claim(ctx, name, two_claims(ctx, name, ctx.desc(), box["address"]))
    require_claimed(ctx, name, result, bhash, acc)
    claimed = ctx.node.call("getmineableaccrual", name)
    require_indexed(ctx, box["address"], name, float(acc["accrued_fund"]))
    with Reverted(ctx, bhash) as r:
        back = ctx.node.call("getmineableaccrual", name)
        if int(back["claimed_periods"]) != int(acc["claimed_periods"]):
            raise Expectation(f"claim survived invalidate: {back}")
        require_indexed(ctx, box["address"], name, 0)
        r.restore()
    if ctx.node.call("getmineableaccrual", name) != claimed:
        raise Expectation(f"accrual after reconsider: {ctx.node.call('getmineableaccrual', name)}, expected {claimed}")
    require_indexed(ctx, box["address"], name, float(acc["accrued_fund"]))
    return "claim reverted and restored"


# ---------------- several holders in one transaction ----------------

def three_holders(ctx, suffix):
    """Assets at a key, a script and a P2AH, each with what a move needs funded, in one transaction."""
    key_asset, key_desc = issue_root(ctx, suffix + "K", 100)
    script_asset, script = script_root(ctx, suffix + "S", 100)
    box = vault(ctx, suffix + "V")
    held_asset, held_key = issue_root(ctx, suffix + "P", 100)
    fund_anchors(ctx, ctx.pq_half(held_key))
    ctx.wtx("transfer", held_asset, 100, box["address"])
    ctx.confirm()
    ctx.wtx("sendmany", "", {ctx.pq_half(key_desc): 2, script["address"]: 2, ctx.pq_half(box["key"]): 2})
    ctx.confirm()
    return {"key": (key_asset, key_desc), "script": (script_asset, script), "box": box, "held": held_asset}


def three_holder_parts(ctx, fx):
    """Inputs and outputs by part, so a case can leave one out."""
    key_asset, key_desc = fx["key"]
    script_asset, script = fx["script"]
    box, held = fx["box"], fx["held"]
    key_anchor = anchor_of(ctx, ctx.pq_half(key_desc))
    script_anchor = anchor_of(ctx, script["address"])
    root_anchor = anchor_of(ctx, ctx.pq_half(box["key"]))
    root_coin = coin_at(ctx, box["root"] + "!", HELD_AT_KEY)
    recipient = ctx.desc()
    return {
        "recipient": recipient,
        "key_asset": ([ref(coin_at(ctx, key_asset, HELD_AT_KEY))], {key_desc: {"transfer": {key_asset: 90}}}),
        "key_anchor": ([ref(key_anchor)], {ctx.pq_half(key_desc): round(float(key_anchor["amount"]) - 0.2, 8)}),
        "script_asset": ([ref(coin_at(ctx, script_asset, HELD_AT_SCRIPT))], {script["asset_destination"]: {"transfer": {script_asset: 80}}}),
        "script_anchor": ([ref(script_anchor)], {script["address"]: round(float(script_anchor["amount"]) - 0.2, 8)}),
        "p2ah_asset": ([ref(vault_coin(ctx, box["address"], held))], {box["address"]: {"transfer": {held: 70}}}),
        "root": ([ref(root_coin)], {box["key"]: {"transfer": {box["root"] + "!": 1}}}),
        "root_anchor": ([ref(root_anchor)], {ctx.pq_half(box["key"]): round(float(root_anchor["amount"]) - 0.2, 8)}),
        "pay": ({recipient: {"transfer": {key_asset: 10, script_asset: 20, held: 30}}}),
    }


def assemble(ctx, parts, leave_out=()):
    inputs, outputs = [], dict(parts["pay"])
    for part, (part_in, part_out) in ((k, v) for k, v in parts.items() if k not in ("pay", "recipient")):
        if part not in leave_out:
            inputs += part_in
            outputs.update(part_out)
    return ctx.node.call("createrawtransaction", inputs, T.with_pins(outputs))


@case("multi_three_holders_one_tx", "holders", cost=2000)
def multi_three_holders_one_tx(ctx):
    """One transaction moves assets from a key, a script and a P2AH with their anchors and owner movement."""
    fx = three_holders(ctx, "HXA")
    key_asset, key_desc = fx["key"]
    script_asset, script = fx["script"]
    box, held = fx["box"], fx["held"]
    parts = three_holder_parts(ctx, fx)
    signed = ctx.node.call("signrawtransaction", assemble(ctx, parts))
    if not signed.get("complete"):
        raise Expectation(f"signing failed: {signed.get('errors')}")
    verdict = ctx.node.call("verifyassetauth", signed["hex"])
    if not verdict.get("valid"):
        raise Expectation(f"verifyassetauth: {verdict}")
    txid = ctx.send_raw(signed["hex"])
    ctx.confirm()
    amounts = sorted((n, a, s[:4]) for n, a, s in asset_outputs(ctx, txid))
    want = sorted([(key_asset, 10.0, HELD_AT_KEY), (key_asset, 90.0, HELD_AT_KEY),
                   (script_asset, 20.0, HELD_AT_KEY), (script_asset, 80.0, HELD_AT_SCRIPT),
                   (held, 30.0, HELD_AT_KEY), (held, 70.0, HELD_BY_P2AH), (box["root"] + "!", 1.0, HELD_AT_KEY)])
    if amounts != want:
        raise Expectation(f"outputs: {amounts}")
    require_indexed(ctx, ctx.asset_id(parts["recipient"]), held, 30)
    if float(vault_coin(ctx, box["address"], held)["asset"]["amount"]) != 70:
        raise Expectation("change isn't at the P2AH")
    require_balance(ctx, script_asset, 100)
    return "3 holders moved together; change and owner returned in place"


@case("multi_three_holders_each_part_required", "holders", cost=2000)
def multi_three_holders_each_part_required(ctx):
    """That transaction is refused without any one anchor, without the owner movement, or with a narrow script signature."""
    fx = three_holders(ctx, "HXB")
    parts = three_holder_parts(ctx, fx)
    reasons = []
    for leave_out, pattern in ((("key_anchor",), r"bad-pq-asset-anchor"),
                               (("script_anchor",), r"bad-pq-asset-anchor"),
                               (("root", "root_anchor"), r"insufficient-owner-movement")):
        signed = ctx.node.call("signrawtransaction", assemble(ctx, parts, leave_out))
        reasons.append(ctx.expect_reject(lambda: ctx.send_raw(signed["hex"]), pattern, ",".join(leave_out)))
    reasons.append(ctx.expect_reject(
        lambda: ctx.node.call("signrawtransaction", assemble(ctx, parts), None, None, "SINGLE|ANYONECANPAY"), r"require SIGHASH_ALL"))
    return f"{len(reasons)} refusals"


@case("multi_script_anchor_covers_root_and_assets", "holders", cost=1000)
def multi_script_anchor_covers_root_and_assets(ctx):
    """One script anchor authorizes the script's own asset and owner token, and through that token a P2AH's asset."""
    script = owned_script(ctx)
    root = ctx.name("HXC")
    ctx.wtx("issue", root, 50, script["asset_destination"], "", 0, True)
    ctx.confirm()
    info = ctx.node.call("addassetauthaddress", 1, [root + "!"])
    held, held_key = issue_root(ctx, "HXD", 100)
    fund_anchors(ctx, ctx.pq_half(held_key))
    ctx.wtx("transfer", held, 100, info["address"])
    ctx.confirm()
    fund_anchors(ctx, script["address"])
    anchor = anchor_of(ctx, script["address"])
    dest = ctx.desc()
    hexstr = signed_tx(ctx,
                       [ref(coin_at(ctx, root, HELD_AT_SCRIPT)), ref(coin_at(ctx, root + "!", HELD_AT_SCRIPT)), ref(anchor),
                        ref(vault_coin(ctx, info["address"], held))],
                       {dest: {"transfer": {root: 5, held: 100}},
                        script["asset_destination"]: {"transfer": {root: 45, root + "!": 1}},
                        script["address"]: round(float(anchor["amount"]) - FEE, 8)})
    txid = ctx.send_raw(hexstr)
    ctx.confirm()
    require_form_any(ctx, txid, root + "!", HELD_AT_SCRIPT)
    require_indexed(ctx, ctx.asset_id(dest), held, 100)
    return "one anchor, three coins"

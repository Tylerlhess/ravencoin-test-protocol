"""Post-quantum scripts, assets under scripts and P2AH chains, and attacks that must fail."""

import hashlib

from .core import case, Expectation
from .cases_assets import outpoints
from . import tx as T

OP_DROP = 0x75
OP_CHECKSIG = 0xac
OP_CLTV = 0xb1
OP_CSV = 0xb2
HELD_AT_KEY = "5151"
HELD_AT_SCRIPT = "5153"
HELD_BY_P2AH = "5154"
FEE = 0.5


# ---------------- helpers ----------------

def owned_script(ctx, keys=1):
    """An m-of-m script whose keys are all in this wallet, so ordinary wallet RPCs can spend it."""
    pq = [ctx.node.call("getnewpqaddress") for _ in range(keys)]
    return ctx.node.call("addpqmultisigaddress", keys, pq)


def new_pubkey(ctx):
    return ctx.node.call("getpqpubkey", ctx.node.call("getnewpqaddress"))


def script_number(value):
    if 1 <= value <= 16:
        return bytes([0x50 + value])
    data = bytearray()
    while value:
        data.append(value & 0xff)
        value >>= 8
    if data[-1] & 0x80:
        data.append(0)
    return T.push(bytes(data))


def timelocked(lock, opcode, pubkey_hex):
    return (script_number(lock) + bytes([opcode, OP_DROP]) + T.push(bytes.fromhex(pubkey_hex)) +
            bytes([OP_CHECKSIG])).hex()


def fund(ctx, address, amount):
    """Pay an address and confirm. Returns the outpoint and amount."""
    txid = ctx.wtx("sendtoaddress", address, amount)
    ctx.confirm()
    for out in ctx.node.call("getrawtransaction", txid, True)["vout"]:
        if address in out["scriptPubKey"].get("addresses", []):
            return {"txid": txid, "vout": out["n"]}, float(out["value"])
    raise Expectation(f"no output to {address} in {txid}")


def fund_anchors(ctx, *addresses):
    """Fund anchors in one transaction, so that funding one can't spend another."""
    ctx.wtx("sendmany", "", {a: 2 for a in addresses})
    ctx.confirm()


def asset_outputs(ctx, txid):
    """(name, amount, script hex) of a transaction's asset outputs."""
    tx = ctx.node.call("getrawtransaction", txid, True)
    return [(o["scriptPubKey"]["asset"]["name"], float(o["scriptPubKey"]["asset"].get("amount", 0)),
             o["scriptPubKey"]["hex"]) for o in tx["vout"] if "asset" in o["scriptPubKey"]]


def require_form(ctx, txid, name, form):
    scripts = [s for n, _, s in asset_outputs(ctx, txid) if n == name]
    if not scripts or not all(s.startswith(form) for s in scripts):
        raise Expectation(f"{name} outputs should start {form}: {[s[:8] for s in scripts]}")


def balance(ctx, name):
    return float(ctx.node.call("listmyassets", name).get(name, 0))


def require_balance(ctx, name, want):
    got = balance(ctx, name)
    if abs(got - want) > 1e-8:
        raise Expectation(f"{name} balance is {got}, expected {want}")


def asset_output_for(ctx, destination, name, amount):
    """The output the node builds to pay this asset to a destination."""
    coin = ctx.node.call("listunspent")[0]
    raw = ctx.node.call("createrawtransaction", [{"txid": coin["txid"], "vout": coin["vout"]}],
                        {destination: {"transfer": {name: amount}}})
    return T.RawTx(raw).vout[0]


# ---------------- post-quantum scripts ----------------

@case("pqscript_rpc_rules", "pqscript")
def pqscript_rpc_rules(ctx):
    """The script RPCs refuse bad thresholds, ECDSA keys, unknown keys and oversized scripts."""
    key = new_pubkey(ctx)
    if len(key) != 2 * 1312:
        raise Expectation(f"getpqpubkey returned {len(key) // 2} bytes")
    node = ctx.node
    ctx.expect_reject(lambda: node.call("getpqpubkey", node.call("getnewaddress")), r"Not a post-quantum")
    ctx.expect_reject(lambda: node.call("addpqmultisigaddress", 0, [key]), r"nrequired")
    ctx.expect_reject(lambda: node.call("addpqmultisigaddress", 2, [key]), r"nrequired")
    ctx.expect_reject(lambda: node.call("addpqmultisigaddress", 1, [key] * 17), r"nrequired")
    ecdsa = node.call("validateaddress", node.call("getnewaddress"))["pubkey"]
    ctx.expect_reject(lambda: node.call("addpqmultisigaddress", 1, [ecdsa]), r"1312-byte")
    ctx.expect_reject(lambda: node.call("createpqscriptaddress", "zz"), r"witness_script")
    ctx.expect_reject(lambda: node.call("importpqscript", "ab" * 25601), r"witness_script")
    return "7 refusals"


@case("pqscript_owned_multisig", "pqscript")
def pqscript_owned_multisig(ctx):
    """A 2-of-2 script with both keys in the wallet is spendable and spends through raw transactions."""
    script = owned_script(ctx, 2)
    if script["ismine"] is not True or script["sigsrequired"] != 2:
        raise Expectation(f"addpqmultisigaddress: ismine {script['ismine']}, m {script['sigsrequired']}")
    if not script["address"]:
        raise Expectation("no address")
    if ctx.node.call("createpqscriptaddress", script["witness_script"])["address"] != script["address"]:
        raise Expectation("createpqscriptaddress disagrees with addpqmultisigaddress")
    outpoint, value = fund(ctx, script["address"], 3)
    raw = ctx.node.call("createrawtransaction", [outpoint], {ctx.change: round(value - FEE, 8)})
    signed = ctx.node.call("signrawtransaction", raw)
    if not signed.get("complete"):
        raise Expectation(f"signing failed: {signed.get('errors')}")
    ctx.send_raw(signed["hex"])
    ctx.confirm()
    return script["address"]


@case("pqscript_missing_signature_refused", "pqscript")
def pqscript_missing_signature_refused(ctx):
    """A 2-of-2 with one key held stays watch-only, and one signature doesn't spend it."""
    foreign = (b"\x07" * 1312).hex()
    script = ctx.node.call("addpqmultisigaddress", 2, [new_pubkey(ctx), foreign])
    if script["ismine"] is not False:
        raise Expectation("a partly owned script reports ismine")
    outpoint, value = fund(ctx, script["address"], 2)
    unspent = ctx.unspent_for(script["address"])
    if not unspent or unspent[0]["spendable"]:
        raise Expectation(f"expected a watch-only coin: {unspent}")
    raw = ctx.node.call("createrawtransaction", [outpoint], {ctx.change: round(value - FEE, 8)})
    signed = ctx.node.call("signrawtransaction", raw)
    if signed.get("complete"):
        raise Expectation("one signature completed a 2-of-2")
    return ctx.expect_reject(lambda: ctx.send_raw(signed["hex"]), r"script|signature|verify")


@case("pqscript_cltv", "pqscript")
def pqscript_cltv(ctx):
    """A CLTV script is watch-only, doesn't block ordinary sends, and spends once the lock passes."""
    lock = ctx.tip()[0] + 5
    script = ctx.node.call("importpqscript", timelocked(lock, OP_CLTV, new_pubkey(ctx)))
    if script["ismine"] is not False:
        raise Expectation("coin selection would pick a timelocked coin")
    outpoint, value = fund(ctx, script["address"], 3)
    ctx.wtx("sendtoaddress", ctx.node.call("getnewaddress"), 1)
    ctx.confirm()
    early = ctx.node.call("createrawtransaction", [dict(outpoint, sequence=0xfffffffe)],
                          {ctx.change: round(value - FEE, 8)}, lock - 1)
    if ctx.node.call("signrawtransaction", early).get("complete"):
        raise Expectation("a too-early locktime satisfied the script")
    raw = ctx.node.call("createrawtransaction", [dict(outpoint, sequence=0xfffffffe)],
                        {ctx.change: round(value - FEE, 8)}, lock)
    signed = ctx.node.call("signrawtransaction", raw)
    if not signed.get("complete"):
        raise Expectation(f"signing failed: {signed.get('errors')}")
    ctx.expect_reject(lambda: ctx.send_raw(signed["hex"]), r"non-final")
    ctx.mine(max(1, lock - ctx.tip()[0]))
    ctx.send_raw(signed["hex"])
    ctx.confirm()
    return f"locked to height {lock}"


@case("pqscript_csv", "pqscript")
def pqscript_csv(ctx):
    """A CSV script can't be spent until its coin has the required age."""
    script = ctx.node.call("importpqscript", timelocked(3, OP_CSV, new_pubkey(ctx)))
    outpoint, value = fund(ctx, script["address"], 3)
    short = ctx.node.call("createrawtransaction", [dict(outpoint, sequence=2)], {ctx.change: round(value - FEE, 8)})
    if ctx.node.call("signrawtransaction", short).get("complete"):
        raise Expectation("a short sequence satisfied the script")
    raw = ctx.node.call("createrawtransaction", [dict(outpoint, sequence=3)], {ctx.change: round(value - FEE, 8)})
    signed = ctx.node.call("signrawtransaction", raw)
    if not signed.get("complete"):
        raise Expectation(f"signing failed: {signed.get('errors')}")
    ctx.expect_reject(lambda: ctx.send_raw(signed["hex"]), r"non-BIP68-final")
    ctx.mine(3)
    ctx.send_raw(signed["hex"])
    ctx.confirm()
    return "3-block relative lock"


# ---------------- assets under scripts ----------------

@case("script_assets_issue", "scriptassets", cost=500)
def script_assets_issue(ctx):
    """An asset and its owner token issued to a script are held in the script form."""
    script = owned_script(ctx)
    name = ctx.name("SCR")
    txid = ctx.wtx("issue", name, 1000, script["asset_destination"], "", 0, True)[0]
    ctx.confirm()
    require_form(ctx, txid, name, HELD_AT_SCRIPT)
    require_form(ctx, txid, name + "!", HELD_AT_SCRIPT)
    require_balance(ctx, name, 1000)
    ctx.fx["scr"] = {"name": name, "script": script}
    return name


@case("script_assets_transfer_change", "scriptassets", after=("script_assets_issue",))
def script_assets_transfer_change(ctx):
    """A transfer from a script keeps the change at the script and refreshes its anchor."""
    fx = ctx.fx["scr"]
    fund_anchors(ctx, fx["script"]["address"])
    txid = ctx.wtx("transfer", fx["name"], 100, ctx.desc())[0]
    ctx.confirm()
    forms = sorted(s[:4] for n, _, s in asset_outputs(ctx, txid) if n == fx["name"])
    if forms != sorted([HELD_AT_KEY, HELD_AT_SCRIPT]):
        raise Expectation(f"outputs: {forms}")
    if not ctx.unspent_for(fx["script"]["address"]):
        raise Expectation("the anchor was not refreshed at the script")
    return "change at the script, anchor refreshed"


@case("script_assets_reissue", "scriptassets", cost=100, after=("script_assets_issue",))
def script_assets_reissue(ctx):
    """A script-held owner token authorizes a reissue and stays at the script."""
    fx = ctx.fx["scr"]
    fund_anchors(ctx, fx["script"]["address"])
    txid = ctx.wtx("reissue", fx["name"], 25, fx["script"]["asset_destination"])[0]
    ctx.confirm()
    require_form(ctx, txid, fx["name"] + "!", HELD_AT_SCRIPT)
    return "owner stayed at the script"


@case("script_assets_pin_signs", "scriptassets", cost=500)
def script_assets_pin_signs(ctx):
    """With only its pin at the script, a holding moves: the pin signs with its whole batch, and the change is pinned again."""
    script = owned_script(ctx)
    name = ctx.name("SNA")
    issued = ctx.wtx("issue", name, 10, script["asset_destination"], "", 0, True)[0]
    ctx.confirm()
    coins = ctx.unspent_for(script["address"])
    if len(coins) != 1 or float(coins[0]["amount"]) != T.PIN:
        raise Expectation(f"RVN at the script after the issue: {[c['amount'] for c in coins]}, expected one 1 sat pin")
    pin = (coins[0]["txid"], coins[0]["vout"])
    if pin[0] != issued:
        raise Expectation("the pin isn't from the issue")
    txid = ctx.wtx("transfer", name, 1, ctx.desc())[0]
    ctx.confirm()
    tx = ctx.node.call("getrawtransaction", txid, True)
    if pin not in [(i["txid"], i["vout"]) for i in tx["vin"]]:
        raise Expectation("the transfer didn't spend the pin")
    back = sorted((n, a, s[:4]) for n, a, s in asset_outputs(ctx, txid))
    if (name, 9.0, HELD_AT_SCRIPT) not in back or (name + "!", 1.0, HELD_AT_SCRIPT) not in back:
        raise Expectation(f"the batch didn't come back to the script: {back}")
    repinned = [o for o in tx["vout"] if "asset" not in o["scriptPubKey"]
                and script["address"] in o["scriptPubKey"].get("addresses", [])]
    if not repinned:
        raise Expectation("no new pin at the script")
    require_balance(ctx, name, 10)
    return "the pin signed with its batch; 9 and the owner token back at the script, re-pinned"


@case("script_assets_shared_custody", "scriptassets", cost=500)
def script_assets_shared_custody(ctx):
    """Assets at a partly owned script aren't spendable by the wallet, but the wallet tracks the anchor."""
    foreign = (b"\x07" * 1312).hex()
    script = ctx.node.call("addpqmultisigaddress", 2, [new_pubkey(ctx), foreign])
    holder = ctx.desc()
    name = ctx.name("SHR")
    ctx.wtx("issue", name, 100, holder, "", 0, True)
    ctx.confirm()
    fund_anchors(ctx, ctx.pq_half(holder), script["address"])
    ctx.wtx("transfer", name, 40, script["asset_destination"])
    ctx.confirm()
    require_balance(ctx, name, 60)
    if not ctx.unspent_for(script["address"]):
        raise Expectation("the watched anchor isn't listed")
    ctx.expect_reject(lambda: ctx.wtx("transfer", name, 61, ctx.desc()), r"Insufficient asset funds")
    return "40 in custody, 60 spendable"


# ---------------- P2AH chains ----------------

def issue_root(ctx, suffix, quantity=10):
    desc = ctx.desc()
    name = ctx.name(suffix)
    ctx.wtx("issue", name, quantity, desc, "", 0, True)
    ctx.confirm()
    return name, desc


@case("p2ah_address_form", "p2ahchain", cost=500)
def p2ah_address_form(ctx):
    """A P2AH address commits to a 256-bit hash: witness version 4 with a 32-byte program."""
    name, _desc = issue_root(ctx, "PAF")
    info = ctx.node.call("createassetauthaddress", 1, [name + "!"])
    if len(info["hash"]) != 64:
        raise Expectation(f"hash is {len(info['hash']) // 2} bytes")
    spk = ctx.node.call("validateaddress", info["address"])["scriptPubKey"]
    want = "5420" + hashlib.sha256(bytes.fromhex(info["preimage"])).hexdigest()
    if spk != want:
        raise Expectation(f"scriptPubKey {spk}, expected {want}")
    return info["address"]


@case("p2ah_chain_three_levels", "p2ahchain", cost=1500)
def p2ah_chain_three_levels(ctx):
    """P2AH(C!) with C! at P2AH(B!) and B! at P2AH(A!), rooted at a key holding A!, spends and can spend again."""
    a, root_holder = issue_root(ctx, "CHA")
    holder = ctx.desc()
    b, c = ctx.name("CHB"), ctx.name("CHC")
    ctx.wtx("issue", b, 10, holder, "", 0, True)
    ctx.wtx("issue", c, 10, holder, "", 0, True)
    ctx.confirm()
    p2ah_a = ctx.node.call("addassetauthaddress", 1, [a + "!"])["address"]
    p2ah_b = ctx.node.call("addassetauthaddress", 1, [b + "!"])["address"]
    p2ah_c = ctx.node.call("addassetauthaddress", 1, [c + "!"])["address"]
    fund_anchors(ctx, ctx.pq_half(holder))
    ctx.wtx("transfer", b + "!", 1, p2ah_a)
    ctx.confirm()
    fund_anchors(ctx, ctx.pq_half(holder))
    ctx.wtx("transfer", c + "!", 1, p2ah_b)
    ctx.confirm()
    for _ in range(2):
        ctx.wtx("sendmany", "", {p2ah_c: 5, ctx.pq_half(root_holder): 2})
        ctx.confirm()
        out = ctx.expect_ok(lambda: ctx.wtx("spendassetauth", p2ah_c, {ctx.change: 1}), "chained spend")
        ctx.confirm()
        moved = sorted(out.get("owner_assets_moved", []))
        if moved != sorted([a + "!", b + "!", c + "!"]):
            raise Expectation(f"moved {moved}")
    require_form(ctx, out["txid"], b + "!", HELD_BY_P2AH)
    require_form(ctx, out["txid"], c + "!", HELD_BY_P2AH)
    require_form(ctx, out["txid"], a + "!", HELD_AT_KEY)
    return "spent twice through three levels"


@case("p2ah_script_root", "p2ahchain", cost=500)
def p2ah_script_root(ctx):
    """An owner token held at a PQ script is a valid root and returns to the script."""
    script = owned_script(ctx)
    name = ctx.name("SRT")
    ctx.wtx("issue", name, 10, script["asset_destination"], "", 0, True)
    ctx.confirm()
    p2ah = ctx.node.call("addassetauthaddress", 1, [name + "!"])["address"]
    ctx.wtx("sendmany", "", {p2ah: 5, script["address"]: 2})
    ctx.confirm()
    out = ctx.expect_ok(lambda: ctx.wtx("spendassetauth", p2ah, {ctx.change: 1}), "script root spend")
    ctx.confirm()
    require_form(ctx, out["txid"], name + "!", HELD_AT_SCRIPT)
    return name


@case("p2ah_holds_assets", "p2ahchain", cost=1000)
def p2ah_holds_assets(ctx):
    """A P2AH holds assets: they move with its owner token, change stays, and classical recipients are refused."""
    key_name, key_desc = issue_root(ctx, "VKY")
    p2ah = ctx.node.call("addassetauthaddress", 1, [key_name + "!"])["address"]
    name, holder = issue_root(ctx, "VLT", 500)
    fund_anchors(ctx, ctx.pq_half(holder))
    txid = ctx.wtx("transfer", name, 200, p2ah)[0]
    ctx.confirm()
    if not any(n == name and s.startswith(HELD_BY_P2AH) for n, _, s in asset_outputs(ctx, txid)):
        raise Expectation("the asset isn't in held form")
    require_balance(ctx, name, 300)
    ctx.wtx("sendmany", "", {p2ah: 5, ctx.pq_half(key_desc): 2})
    ctx.confirm()
    recipient = ctx.desc()
    out = ctx.expect_ok(lambda: ctx.wtx("spendassetauth", p2ah, {recipient: {"transfer": {name: 80}}}), "held spend")
    ctx.confirm()
    amounts = sorted((a, s[:4]) for n, a, s in asset_outputs(ctx, out["txid"]) if n == name)
    if amounts != [(80.0, HELD_AT_KEY), (120.0, HELD_BY_P2AH)]:
        raise Expectation(f"outputs: {amounts}")
    ctx.wtx("sendmany", "", {p2ah: 5, ctx.pq_half(key_desc): 2})
    ctx.confirm()
    ctx.expect_reject(lambda: ctx.wtx("spendassetauth", p2ah, {ctx.node.call("getnewaddress"): {"transfer": {name: 1}}}),
                      r"protected asset destination")
    return "80 moved, 120 stayed"


# ---------------- attacks that must fail ----------------

@case("attack_narrow_anchor_sweep", "attacks", cost=500)
def attack_narrow_anchor_sweep(ctx):
    """An anchor signed SINGLE or NONE with ANYONECANPAY can't be reused to take assets at its script."""
    script = owned_script(ctx)
    name = ctx.name("SWP")
    ctx.wtx("issue", name, 100, script["asset_destination"], "", 0, True)
    ctx.confirm()
    refused = []
    for sighash in ("SINGLE|ANYONECANPAY", "NONE|ANYONECANPAY"):
        outpoint, value = fund(ctx, script["address"], 3)
        offer = ctx.node.call("createrawtransaction", [outpoint], {ctx.change: round(value - FEE, 8)})
        signed = ctx.node.call("signrawtransaction", offer, None, None, sighash)
        if not signed.get("complete"):
            raise Expectation(f"signing failed: {signed.get('errors')}")
        tx = T.WitnessTx(signed["hex"])
        for coin in outpoints(ctx, name):
            tx.add_input(coin["txid"], coin["vout"])
        dest = ctx.desc()
        tx.add_output(1, bytes.fromhex(ctx.node.call("validateaddress", ctx.pq_half(dest))["scriptPubKey"]))  # its pin
        value_out, spk = asset_output_for(ctx, dest, name, 100)
        tx.add_output(value_out, spk)
        refused.append(ctx.expect_reject(lambda: ctx.send_raw(tx.hex()), r"hash type"))
    require_balance(ctx, name, 100)
    return refused[0]


@case("attack_narrow_anchor_rpc", "attacks", cost=500)
def attack_narrow_anchor_rpc(ctx):
    """signrawtransaction won't make a narrow signature for an anchor spending assets at its script."""
    script = owned_script(ctx)
    name = ctx.name("NRW")
    ctx.wtx("issue", name, 100, script["asset_destination"], "", 0, True)
    ctx.confirm()
    outpoint, value = fund(ctx, script["address"], 3)
    coin = outpoints(ctx, name)[0]
    raw = ctx.node.call("createrawtransaction", [outpoint, {"txid": coin["txid"], "vout": coin["vout"]}],
                        T.with_pins({ctx.desc(): {"transfer": {name: 100}}, ctx.change: round(value - FEE, 8)}))
    return ctx.expect_reject(lambda: ctx.node.call("signrawtransaction", raw, None, None, "SINGLE|ANYONECANPAY"),
                             r"require SIGHASH_ALL")


@case("attack_no_anchor_raw", "attacks", cost=500)
def attack_no_anchor_raw(ctx):
    """Consensus refuses moving a protected asset with no anchor input, whatever the wallet would do."""
    name, _desc = issue_root(ctx, "NAR")
    coin = outpoints(ctx, name)[0]
    # A pin for the recipient, so the anchor rule is what refuses it; the pin is paid from the
    # inputs, which are the asset alone, so a second input pays it without coming from the holder.
    fee = [u for u in ctx.node.call("listunspent", 1) if u.get("spendable") and float(u["amount"]) > 1
           and not ctx.node.call("validateaddress", u["address"]).get("ispqaddress")][0]
    raw = ctx.node.call("createrawtransaction", [{"txid": coin["txid"], "vout": coin["vout"]}, {"txid": fee["txid"], "vout": fee["vout"]}],
                        T.with_pins({ctx.desc(): {"transfer": {name: 10}}, ctx.change: round(float(fee["amount"]) - FEE, 8)}))
    raw = ctx.node.call("signrawtransaction", raw)["hex"]
    return ctx.expect_reject(lambda: ctx.send_raw(raw), r"bad-pq-asset-anchor")


@case("attack_preimage_alone", "attacks", cost=500)
def attack_preimage_alone(ctx):
    """Knowing a P2AH's public preimage doesn't spend it: its owner token has to move."""
    name, _desc = issue_root(ctx, "PIA")
    p2ah = ctx.node.call("addassetauthaddress", 1, [name + "!"])["address"]
    outpoint, value = fund(ctx, p2ah, 3)
    raw = ctx.node.call("createrawtransaction", [outpoint], {ctx.change: round(value - FEE, 8)})
    signed = ctx.node.call("signrawtransaction", raw)
    if not signed.get("complete"):
        raise Expectation(f"signrawtransaction should supply the preimage: {signed.get('errors')}")
    return ctx.expect_reject(lambda: ctx.send_raw(signed["hex"]), r"insufficient-owner-movement")


@case("attack_wrapped_p2ah", "attacks", cost=500)
def attack_wrapped_p2ah(ctx):
    """A P2AH wrapped in P2SH can't bypass owner movement."""
    name, _desc = issue_root(ctx, "WRP")
    info = ctx.node.call("createassetauthaddress", 1, [name + "!"])
    preimage = bytes.fromhex(info["preimage"])
    redeem = bytes([0x54, 0x20]) + hashlib.sha256(preimage).digest()
    # decodescript no longer offers a P2SH spelling for a P2AH script; build it (regtest P2SH version 196)
    p2sh = T.b58check(bytes([196]) + T.hash160(redeem))
    outpoint, value = fund(ctx, p2sh, 3)
    tx = T.WitnessTx()
    tx.add_input(outpoint["txid"], outpoint["vout"], T.push(redeem), [preimage])
    spk = bytes.fromhex(ctx.node.call("validateaddress", ctx.change)["scriptPubKey"])
    tx.add_output(T.amount_sat(value - FEE), spk)
    return ctx.expect_reject(lambda: ctx.send_raw(tx.hex()), r"mismatch")


@case("attack_frozen_p2ah_holder", "attacks", cost=500 + 1500)
def attack_frozen_p2ah_holder(ctx):
    """A freeze on a P2AH stops its restricted asset moving, and unfreezing allows it again."""
    name, key = issue_root(ctx, "FRZ")
    restricted = "$" + name
    fund_anchors(ctx, ctx.pq_half(key))
    ctx.wtx("issuerestrictedasset", restricted, 100, "true", key)
    ctx.confirm()
    vault = ctx.node.call("addassetauthaddress", 1, [name + "!"])["address"]
    fund_anchors(ctx, ctx.pq_half(key))
    ctx.wtx("transfer", restricted, 40, vault)
    ctx.confirm()
    fund_anchors(ctx, ctx.pq_half(key))
    ctx.wtx("freezeaddress", restricted, vault)
    ctx.confirm()
    if ctx.node.call("checkaddressrestriction", vault, restricted) is not True:
        raise Expectation("checkaddressrestriction doesn't report the freeze")
    ctx.wtx("sendmany", "", {vault: 3, ctx.pq_half(key): 2})
    ctx.confirm()
    recipient = ctx.desc()
    refused = ctx.expect_reject(lambda: ctx.wtx("spendassetauth", vault, {recipient: {"transfer": {restricted: 1}}}), r"frozen")
    fund_anchors(ctx, ctx.pq_half(key))
    ctx.wtx("unfreezeaddress", restricted, vault)
    ctx.confirm()
    ctx.wtx("sendmany", "", {vault: 3, ctx.pq_half(key): 2})
    ctx.confirm()
    ctx.expect_ok(lambda: ctx.wtx("spendassetauth", vault, {recipient: {"transfer": {restricted: 1}}}), "spend after unfreeze")
    ctx.confirm()
    return refused

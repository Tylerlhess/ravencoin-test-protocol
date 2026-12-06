"""Transaction helpers for the one feature that has no wallet RPC: mineable
asset issuance and extension. createrawtransaction builds the inputs and the
ordinary outputs; this module appends the schedule data output the same way
CIssueMineable::ConstructTransaction does; signrawtransaction signs.
Also builds blocks from getblocktemplate for the private chain, so mineable
claims can be mined the way a pool would include them.
"""

import hashlib
import struct

COIN = 100_000_000
OP_RVN_ASSET = 0xc0
OP_DROP = 0x75


def sha256d(b):
    return hashlib.sha256(hashlib.sha256(b).digest()).digest()


def compact_size(n):
    if n < 0xfd:
        return bytes([n])
    if n <= 0xffff:
        return b"\xfd" + struct.pack("<H", n)
    if n <= 0xffffffff:
        return b"\xfe" + struct.pack("<I", n)
    return b"\xff" + struct.pack("<Q", n)


def read_compact(b, i):
    first = b[i]
    if first < 0xfd:
        return first, i + 1
    if first == 0xfd:
        return struct.unpack_from("<H", b, i + 1)[0], i + 3
    if first == 0xfe:
        return struct.unpack_from("<I", b, i + 1)[0], i + 5
    return struct.unpack_from("<Q", b, i + 1)[0], i + 9


def ser_string(s):
    raw = s.encode()
    return compact_size(len(raw)) + raw


def push(data):
    if len(data) < 0x4c:
        return bytes([len(data)]) + data
    if len(data) <= 0xff:
        return b"\x4c" + bytes([len(data)]) + data
    return b"\x4d" + struct.pack("<H", len(data)) + data


def amount_sat(value):
    return int(round(float(value) * COIN))


# ---------- mineable schedule data (mineable.h serialization) ----------

def rvnm_payload(root, total, per_block, nth, fund=0, units=0, allow_ext=False, max_total=0):
    """CIssueMineable: root, &root, total, per_block, nth, fund, units, has_ipfs=0, allow_ext, max_total."""
    return (ser_string(root) + ser_string("&" + root)
            + struct.pack("<q", total) + struct.pack("<q", per_block) + struct.pack("<i", nth)
            + struct.pack("<q", fund) + struct.pack("<b", units) + struct.pack("<b", 0)
            + struct.pack("<?", allow_ext) + struct.pack("<q", max_total))


def rvne_payload(root, add_qty, new_nth=0):
    """CReissueMineableSchedule: &root, add qty, new nth (0 keeps the current one)."""
    return ser_string("&" + root) + struct.pack("<q", add_qty) + struct.pack("<i", new_nth)


def schedule_script(prefix25, marker, payload):
    """<25-byte destination prefix> OP_RVN_ASSET <'rvn' + marker + payload> OP_DROP."""
    if len(prefix25) != 25:
        raise ValueError("mineable data prefix must be 25 bytes")
    return prefix25 + bytes([OP_RVN_ASSET]) + push(b"rvn" + marker + payload) + bytes([OP_DROP])


# ---------- unsigned transaction editing ----------

class RawTx:
    """An unsigned, non-witness transaction as produced by createrawtransaction."""

    def __init__(self, hexstr):
        b = bytes.fromhex(hexstr)
        self.version = struct.unpack_from("<i", b, 0)[0]
        i = 4
        n, i = read_compact(b, i)
        self.vin = []
        for _ in range(n):
            prev = b[i:i + 36]
            i += 36
            slen, i = read_compact(b, i)
            script = b[i:i + slen]
            i += slen
            seq = b[i:i + 4]
            i += 4
            self.vin.append((prev, script, seq))
        n, i = read_compact(b, i)
        self.vout = []
        for _ in range(n):
            value = struct.unpack_from("<q", b, i)[0]
            i += 8
            slen, i = read_compact(b, i)
            self.vout.append((value, b[i:i + slen]))
            i += slen
        self.locktime = b[i:i + 4]
        if i + 4 != len(b):
            raise ValueError("unexpected trailing data (witness serialization is not supported here)")

    def add_output(self, value_sat, script):
        self.vout.append((value_sat, script))

    def hex(self):
        out = struct.pack("<i", self.version) + compact_size(len(self.vin))
        for prev, script, seq in self.vin:
            out += prev + compact_size(len(script)) + script + seq
        out += compact_size(len(self.vout))
        for value, script in self.vout:
            out += struct.pack("<q", value) + compact_size(len(script)) + script
        return (out + self.locktime).hex()


class WitnessTx:
    """A transaction with witnesses, for building what a wallet never would. Empty when given no hex."""

    def __init__(self, hexstr=None):
        self.version, self.vin, self.vout, self.locktime = 2, [], [], b"\0\0\0\0"
        if hexstr is None:
            return
        b = bytes.fromhex(hexstr)
        self.version = struct.unpack_from("<i", b, 0)[0]
        i = 4
        segwit = b[4] == 0 and b[5] == 1
        if segwit:
            i = 6
        n, i = read_compact(b, i)
        for _ in range(n):
            prev = b[i:i + 36]
            i += 36
            slen, i = read_compact(b, i)
            script = b[i:i + slen]
            i += slen
            self.vin.append([prev, script, b[i:i + 4], []])
            i += 4
        n, i = read_compact(b, i)
        for _ in range(n):
            value = struct.unpack_from("<q", b, i)[0]
            i += 8
            slen, i = read_compact(b, i)
            self.vout.append((value, b[i:i + slen]))
            i += slen
        if segwit:
            for vin in self.vin:
                items, i = read_compact(b, i)
                for _ in range(items):
                    size, i = read_compact(b, i)
                    vin[3].append(b[i:i + size])
                    i += size
        self.locktime = b[i:i + 4]
        if i + 4 != len(b):
            raise ValueError("trailing data after the transaction")

    def add_input(self, txid, vout, script_sig=b"", witness=None, sequence=0xffffffff):
        prev = bytes.fromhex(txid)[::-1] + struct.pack("<I", vout)
        self.vin.append([prev, script_sig, struct.pack("<I", sequence), witness or []])

    def add_output(self, value_sat, script):
        self.vout.append((value_sat, script))

    def hex(self):
        out = struct.pack("<i", self.version)
        segwit = any(vin[3] for vin in self.vin)
        if segwit:
            out += b"\x00\x01"
        out += compact_size(len(self.vin))
        for prev, script, seq, _ in self.vin:
            out += prev + compact_size(len(script)) + script + seq
        out += compact_size(len(self.vout))
        for value, script in self.vout:
            out += struct.pack("<q", value) + compact_size(len(script)) + script
        if segwit:
            for vin in self.vin:
                out += compact_size(len(vin[3]))
                for item in vin[3]:
                    out += compact_size(len(item)) + item
        return (out + self.locktime).hex()


# ---------- blocks (private chain only: X16R headers before the KAWPOW date) ----------

def _merkle_root(hashes):
    layer = list(hashes)
    if not layer:
        return b"\x00" * 32
    while len(layer) > 1:
        if len(layer) % 2:
            layer.append(layer[-1])
        layer = [sha256d(layer[k] + layer[k + 1]) for k in range(0, len(layer), 2)]
    return layer[0]


def _script_num(n):
    if n == 0:
        return b""
    out = bytearray()
    while n:
        out.append(n & 0xff)
        n >>= 8
    if out[-1] & 0x80:
        out.append(0)
    return bytes(out)


def build_coinbase(height, value_sat, payout_script, extra_outputs, witness_commitment_hex):
    """Coinbase paying value to payout_script, plus extra outputs (e.g. mineable claims)."""
    script_sig = push(_script_num(height)) + b"\x00"
    outs = [(value_sat, payout_script)] + list(extra_outputs)
    if witness_commitment_hex:
        outs.append((0, bytes.fromhex(witness_commitment_hex)))
    base = struct.pack("<i", 2) + compact_size(1) + b"\x00" * 32 + b"\xff\xff\xff\xff"
    base += compact_size(len(script_sig)) + script_sig + b"\xff\xff\xff\xff"
    body = compact_size(len(outs)) + b"".join(struct.pack("<q", v) + compact_size(len(s)) + s for v, s in outs)
    lock = b"\x00\x00\x00\x00"
    nonwit = base + body + lock
    # witness serialization: marker/flag, one 32-byte zero witness reserved value
    wit = struct.pack("<i", 2) + b"\x00\x01" + base[4:] + body + b"\x01\x20" + b"\x00" * 32 + lock
    return nonwit, wit if witness_commitment_hex else nonwit


def mine_template(node, payout_script, extra_outputs, max_tries=64):
    """Build a block from getblocktemplate with extra coinbase outputs and submit it,
    stepping the nonce until the trivial regtest target is met. Returns (result, blockhash)."""
    tpl = node.call("getblocktemplate", {"rules": ["segwit"]})
    height = tpl["height"]
    coinbase_nonwit, coinbase_full = build_coinbase(
        height, tpl["coinbasevalue"], payout_script, extra_outputs, tpl.get("default_witness_commitment"))
    txids = [sha256d(coinbase_nonwit)] + [bytes.fromhex(t["txid"])[::-1] for t in tpl["transactions"]]
    merkle = _merkle_root(txids)
    prev = bytes.fromhex(tpl["previousblockhash"])[::-1]
    bits = bytes.fromhex(tpl["bits"])[::-1]
    ntime = max(tpl["curtime"], tpl["mintime"])
    txs = coinbase_full + b"".join(bytes.fromhex(t["data"]) for t in tpl["transactions"])
    last = None
    for nonce in range(max_tries):
        header = struct.pack("<i", tpl["version"]) + prev + merkle + struct.pack("<I", ntime) + bits + struct.pack("<I", nonce)
        block = header + compact_size(1 + len(tpl["transactions"])) + txs
        last = node.call("submitblock", block.hex())
        if last is None:
            return None, node.call("getbestblockhash")
        if last != "high-hash":
            return last, None
    return last, None


def mine_coinbase(node, payout_script, extra_outputs, max_tries=64):
    """A block holding only a coinbase (payout 0 plus extra outputs) on top of the tip.
    Needs no peers (getblocktemplate refuses without connections). Returns (result, blockhash)."""
    best = node.call("getbestblockhash")
    tip = node.call("getblockheader", best)
    height = tip["height"] + 1
    coinbase, _ = build_coinbase(height, 0, payout_script, extra_outputs, None)
    merkle = sha256d(coinbase)
    prev = bytes.fromhex(best)[::-1]
    bits = bytes.fromhex(tip["bits"])[::-1]
    ntime = max(tip["time"], tip["mediantime"]) + 1
    last = None
    for nonce in range(max_tries):
        header = struct.pack("<i", tip["version"]) + prev + merkle + struct.pack("<I", ntime) + bits + struct.pack("<I", nonce)
        last = node.call("submitblock", (header + compact_size(1) + coinbase).hex())
        if last is None:
            return None, node.call("getbestblockhash")
        if last not in ("high-hash",):
            return last, None
    return last, None

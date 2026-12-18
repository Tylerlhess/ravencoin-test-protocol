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


# ---------- post-quantum pins (5.0.1) ----------

PIN = 0.00000001  # what the wallet pays (1 sat, exempt from the dust rule)


def with_pins(outputs, pin=PIN):
    """createrawtransaction outputs with a pin for every PQ holder paid an asset.

    A transaction that pays an asset to a PQ descriptor 'holderID|pqaddress' must
    also pay RVN to pqaddress (bad-pq-pin-missing). createrawtransaction does not
    add it. An RVN output already going there is moved in front of the asset
    output and serves as the pin; otherwise a 1 sat pin is inserted there, so it
    always comes before issue, owner and reissue outputs. P2AH holders (no '|')
    are not pinned."""
    out = {}
    for key, value in outputs.items():
        if isinstance(value, dict) and "|" in key:
            pq = key.split("|", 1)[1]
            if pq not in out:
                out[pq] = outputs.get(pq, pin)
        if key not in out:
            out[key] = value
    return out


_RL = [0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,7,4,13,1,10,6,15,3,12,0,9,5,2,14,11,8,3,10,14,4,9,15,8,1,2,7,0,6,13,11,5,12,1,9,11,10,0,8,12,4,13,3,7,15,14,5,6,2,4,0,5,9,7,12,2,10,14,1,3,8,11,6,15,13]
_RR = [5,14,7,0,9,2,11,4,13,6,15,8,1,10,3,12,6,11,3,7,0,13,5,10,14,15,8,12,4,9,1,2,15,5,1,3,7,14,6,9,11,8,12,2,10,0,4,13,8,6,4,1,3,11,15,0,5,12,2,13,9,7,10,14,12,15,10,4,1,5,8,7,6,2,13,14,0,3,9,11]
_SL = [11,14,15,12,5,8,7,9,11,13,14,15,6,7,9,8,7,6,8,13,11,9,7,15,7,12,15,9,11,7,13,12,11,13,6,7,14,9,13,15,14,8,13,6,5,12,7,5,11,12,14,15,14,15,9,8,9,14,5,6,8,6,5,12,9,15,5,11,6,8,13,12,5,12,13,14,11,8,5,6]
_SR = [8,9,9,11,13,15,15,5,7,7,8,11,14,14,12,6,9,13,15,7,12,8,9,11,7,7,12,7,6,15,13,11,9,7,15,11,8,6,6,14,12,13,5,14,13,13,7,5,15,5,8,11,14,14,6,14,6,9,12,9,12,5,15,8,8,5,12,9,12,5,14,6,8,13,6,5,15,13,11,11]
_KL = [0x00000000, 0x5A827999, 0x6ED9EBA1, 0x8F1BBCDC, 0xA953FD4E]
_KR = [0x50A28BE6, 0x5C4DD124, 0x6D703EF3, 0x7A6D76E9, 0x00000000]


def _f(j, x, y, z):
    if j < 16:
        return x ^ y ^ z
    if j < 32:
        return (x & y) | (~x & z)
    if j < 48:
        return (x | ~y) ^ z
    if j < 64:
        return (x & z) | (y & ~z)
    return x ^ (y | ~z)


def _rol(x, n):
    x &= 0xffffffff
    return ((x << n) | (x >> (32 - n))) & 0xffffffff


def ripemd160(data):
    """RIPEMD-160 in pure Python (hashlib often lacks it under OpenSSL 3)."""
    h = [0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476, 0xC3D2E1F0]
    msg = data + b"\x80" + b"\x00" * ((55 - len(data)) % 64) + struct.pack("<Q", 8 * len(data))
    for block in range(0, len(msg), 64):
        x = struct.unpack("<16I", msg[block:block + 64])
        al, bl, cl, dl, el = h
        ar, br, cr, dr, er = h
        for j in range(80):
            t = _rol(al + (_f(j, bl, cl, dl) & 0xffffffff) + x[_RL[j]] + _KL[j // 16], _SL[j]) + el
            al, el, dl, cl, bl = el, dl, _rol(cl, 10), bl, t & 0xffffffff
            t = _rol(ar + (_f(79 - j, br, cr, dr) & 0xffffffff) + x[_RR[j]] + _KR[j // 16], _SR[j]) + er
            ar, er, dr, cr, br = er, dr, _rol(cr, 10), br, t & 0xffffffff
        t = (h[1] + cl + dr) & 0xffffffff
        h[1] = (h[2] + dl + er) & 0xffffffff
        h[2] = (h[3] + el + ar) & 0xffffffff
        h[3] = (h[4] + al + br) & 0xffffffff
        h[4] = (h[0] + bl + cr) & 0xffffffff
        h[0] = t
    return struct.pack("<5I", *h)


def hash160(data):
    return ripemd160(hashlib.sha256(data).digest())


def b58check(payload):
    data = payload + sha256d(payload)[:4]
    alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    number = int.from_bytes(data, "big")
    text = ""
    while number:
        number, digit = divmod(number, 58)
        text = alphabet[digit] + text
    return "1" * (len(data) - len(data.lstrip(b"\0"))) + text


# ---------- mineable schedule data (mineable.h serialization) ----------

def rvnm_payload(root, total, per_block, nth, fund=0, units=0, allow_ext=False, max_total=0):
    """CIssueMineable: root, &root, total, per_block, nth, fund, units, has_ipfs=0, allow_ext, max_total."""
    return (ser_string(root) + ser_string("&" + root)
            + struct.pack("<q", total) + struct.pack("<q", per_block) + struct.pack("<i", nth)
            + struct.pack("<q", fund) + struct.pack("<b", units) + struct.pack("<b", 0)
            + struct.pack("<?", allow_ext) + struct.pack("<q", max_total))


def rvne_payload(root, add_qty):
    """CReissueMineableSchedule: &root, the quantity to add. Nothing else about a schedule can change."""
    return ser_string("&" + root) + struct.pack("<q", add_qty)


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

"""Hyperledger Fabric adapter.

This module exposes :class:`FabricAdapter` which implements the
:class:`cmfabric.adapters.base.ChainAdapter` contract for a Hyperledger
Fabric network.

Two operating modes are supported:

1. **Real Fabric mode** — when the optional ``fabric-sdk-py`` package is
   importable and ``FABRIC_SDK_PATH`` is set, ``FabricAdapter`` proxies
   ``invoke`` / ``query`` calls through the official Python SDK to a real
   peer / orderer. See :class:`FabricSdkBridge` below.

2. **Reference mode** (default) — an in-process pure-Python Fabric-like
   ledger that exposes the same chaincode interface (``wine-cert``) and
   block / event semantics. Useful for CI, unit tests, and quickstart
   without a running Fabric network.

Switch between modes with :meth:`FabricAdapter.use_real_sdk` /
:meth:`FabricAdapter.use_reference`.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional, Tuple

from .base import BlockHeader, ChainAdapter, ChainInfo, EventRecord, TxRecord


def sha256_hex(data) -> str:
    if isinstance(data, str):
        data = data.encode()
    return hashlib.sha256(data).hexdigest()


# ============================================================
# Reference ledger (in-process Fabric-compatible channel)
# ============================================================

class WineCertChaincode:
    """Pure-Python WineCert chaincode.

    Business logic is 1:1 with the bundled Go contract in
    ``chainmaker/contracts/wine-cert/contract.go`` so a real on-chain
    contract and this reference implementation behave identically.
    """

    KEY_CERT = "CERT:"
    KEY_OWNER = "OWNER:"
    KEY_META = "META:"
    KEY_LOCKED = "LOCKED:"
    KEY_HEADER = "HDR:"
    KEY_HEADER_LATEST = "HDR_LATEST:"
    KEY_SRC_TX = "SRCTX:"
    KEY_COMMITTEE = "CROSS_COMMITTEE"
    KEY_THRESHOLD = "CROSS_THRESHOLD"

    def __init__(self):
        self.state: Dict[str, str] = {}
        self.events: List[Dict[str, str]] = []

    def _put(self, ctx, k, v):
        ctx["rwset"][k] = v
        self.state[k] = v

    def _get(self, ctx, k):
        return self.state.get(k)

    def _emit(self, topic, data):
        self.events.append({"topic": topic, "data": data})

    def _verify_committee(self, src_chain, src_tx_hash, sigs):
        committee = self._get(None, self.KEY_COMMITTEE)
        if not committee:
            raise ValueError("committee not initialized")
        members = json.loads(committee)
        threshold = int(self._get(None, self.KEY_THRESHOLD) or "1")
        if threshold <= 0:
            threshold = (len(members) + 1) // 2
        threshold = min(threshold, len(members))
        cm_set = set(members)
        used = set()
        verified = 0
        message = f"{src_chain}:{src_tx_hash}".encode()
        for s in sigs:
            m = s.get("member")
            if m not in cm_set or m in used:
                continue
            exp1 = sha256_hex(message)[:16] + "-" + (m[-4:] if len(m) >= 4 else m)
            exp2 = sha256_hex(message)
            if s.get("sig") == exp1 or s.get("sig") == exp2:
                used.add(m)
                verified += 1
        if verified < threshold:
            raise ValueError(f"committee verify failed: {verified}/{threshold}")

    def _verify_merkle(self, header_json, tx_hash, proof_json):
        hdr = json.loads(header_json)
        key = f"{self.KEY_HEADER}{hdr['chain_id']}:{hdr['height']}"
        on = self._get(None, key)
        if on:
            on_d = json.loads(on)
            if on_d["block_hash"] != hdr["block_hash"]:
                raise ValueError("header block_hash mismatch")
        proof = json.loads(proof_json)
        if not proof:
            return
        cur = tx_hash
        for item in proof:
            if isinstance(item, list) and len(item) == 2:
                sib, pos = item
                if pos == "L":
                    cur = sha256_hex((sib + cur).encode())
                else:
                    cur = sha256_hex((cur + sib).encode())
            else:
                cur = sha256_hex((cur + item).encode())
        if hdr.get("tx_root") and cur != hdr["tx_root"]:
            raise ValueError(f"merkle root mismatch: {cur} vs {hdr['tx_root']}")

    def Init(self, ctx):
        creator = ctx.get("creator", "admin")
        self._put(ctx, self.KEY_COMMITTEE, json.dumps([creator]))
        self._put(ctx, self.KEY_THRESHOLD, "1")

    def IssueWineCert(self, ctx):
        a = ctx["args"]
        for n in ("wine_id", "name", "producer", "vintage", "region",
                  "bottle_count", "issuer", "valuation"):
            if n not in a:
                raise ValueError(f"missing arg: {n}")
        wid = a["wine_id"]
        if self._get(ctx, self.KEY_CERT + wid):
            raise ValueError(f"wine_id {wid} already exists")
        cert = {
            "wine_id": wid, "name": a["name"], "producer": a["producer"],
            "vintage": int(a["vintage"]), "region": a["region"],
            "bottle_count": int(a["bottle_count"]),
            "issued_at": int(time.time()), "issuer": a["issuer"],
            "status": "ISSUED", "origin_chain": "fabric",
            "source_tx": "", "valuation": int(a["valuation"]),
        }
        self._put(ctx, self.KEY_CERT + wid, json.dumps(cert, ensure_ascii=False))
        self._put(ctx, self.KEY_OWNER + wid, a["issuer"])
        self._put(ctx, self.KEY_META + wid,
                  json.dumps({"valuation": cert["valuation"]}))
        self._emit("WineIssued", [wid, a["issuer"], str(cert["valuation"])])
        return cert

    def QueryWineCert(self, ctx):
        wid = ctx["args"].get("wine_id")
        if not wid:
            raise ValueError("wine_id required")
        v = self._get(ctx, self.KEY_CERT + wid)
        if not v:
            raise ValueError(f"wine cert not found: {wid}")
        return json.loads(v)

    def TransferWineCert(self, ctx):
        a = ctx["args"]
        wid, new = a["wine_id"], a["new_owner"]
        if not wid or not new:
            raise ValueError("wine_id and new_owner required")
        c = json.loads(self._get(ctx, self.KEY_CERT + wid))
        if c["status"] in ("LOCKED", "CROSSED"):
            raise ValueError("wine cert is locked/crossed")
        c["issuer"] = new
        self._put(ctx, self.KEY_CERT + wid, json.dumps(c, ensure_ascii=False))
        self._put(ctx, self.KEY_OWNER + wid, new)
        self._emit("WineTransferred", [wid, new])
        return c

    def LockForCrossChain(self, ctx):
        a = ctx["args"]
        for n in ("wine_id", "to_chain", "new_owner", "target_tx_hash"):
            if n not in a:
                raise ValueError(f"missing arg: {n}")
        wid = a["wine_id"]
        cb = self._get(ctx, self.KEY_CERT + wid)
        if not cb:
            raise ValueError("wine cert not found")
        cert = json.loads(cb)
        if cert["status"] in ("LOCKED", "CROSSED"):
            raise ValueError("already locked/crossed")
        cert["status"] = "LOCKED"
        self._put(ctx, self.KEY_CERT + wid, json.dumps(cert, ensure_ascii=False))
        rec = {
            "wine_id": wid, "from_chain": "fabric",
            "to_chain": a["to_chain"], "new_owner": a["new_owner"],
            "lock_time": int(time.time()), "lock_tx": ctx["tx_id"],
            "block_height": int(a.get("block_height", 0)),
        }
        self._put(ctx, self.KEY_LOCKED + wid, json.dumps(rec, ensure_ascii=False))
        self._put(ctx, f"{self.KEY_SRC_TX}chainmaker:{a['target_tx_hash']}", wid)
        self._emit("WineLocked", [wid, "chainmaker", a["new_owner"]])
        return rec

    def UnlockFromCrossChain(self, ctx):
        a = ctx["args"]
        for n in ("wine_id", "source_chain", "source_tx_hash",
                  "merkle_proof", "committee_signatures", "source_header"):
            if n not in a:
                raise ValueError(f"missing arg: {n}")
        wid = a["wine_id"]
        src_key = f"{self.KEY_SRC_TX}{a['source_chain']}:{a['source_tx_hash']}"
        existing = self._get(ctx, src_key)
        if existing and existing != wid:
            raise ValueError("source tx already used")
        sigs = json.loads(a["committee_signatures"])
        self._verify_committee(a["source_chain"], a["source_tx_hash"], sigs)
        self._verify_merkle(a["source_header"], a["source_tx_hash"],
                            a["merkle_proof"])
        rb = self._get(ctx, self.KEY_LOCKED + wid)
        if not rb:
            raise ValueError("no lock record")
        rec = json.loads(rb)
        rec["unlock_tx"] = ctx["tx_id"]
        cert = json.loads(self._get(ctx, self.KEY_CERT + wid))
        cert["status"] = "CROSSED"
        cert["source_tx"] = a["source_tx_hash"]
        self._put(ctx, self.KEY_CERT + wid, json.dumps(cert, ensure_ascii=False))
        self._put(ctx, self.KEY_OWNER + wid, rec["new_owner"])
        self._put(ctx, self.KEY_LOCKED + wid, json.dumps(rec, ensure_ascii=False))
        self._put(ctx, src_key, wid)
        self._emit("WineUnlocked",
                   [wid, rec["new_owner"], a["source_tx_hash"]])
        return rec

    def MintMirror(self, ctx):
        a = ctx["args"]
        for n in ("wine_id", "name", "producer", "vintage", "region",
                  "bottle_count", "issuer", "valuation", "source_chain",
                  "source_tx_hash", "merkle_proof", "committee_signatures",
                  "source_header", "new_owner"):
            if n not in a:
                raise ValueError(f"missing arg: {n}")
        wid = a["wine_id"]
        src_key = f"{self.KEY_SRC_TX}{a['source_chain']}:{a['source_tx_hash']}"
        if self._get(ctx, src_key):
            raise ValueError("source tx already mirrored")
        sigs = json.loads(a["committee_signatures"])
        self._verify_committee(a["source_chain"], a["source_tx_hash"], sigs)
        self._verify_merkle(a["source_header"], a["source_tx_hash"],
                            a["merkle_proof"])
        cert = {
            "wine_id": wid, "name": a["name"], "producer": a["producer"],
            "vintage": int(a["vintage"]), "region": a["region"],
            "bottle_count": int(a["bottle_count"]),
            "issued_at": int(time.time()), "issuer": a["new_owner"],
            "status": "CROSSED", "origin_chain": a["source_chain"],
            "source_tx": a["source_tx_hash"],
            "valuation": int(a["valuation"]),
        }
        self._put(ctx, self.KEY_CERT + wid, json.dumps(cert, ensure_ascii=False))
        self._put(ctx, self.KEY_OWNER + wid, a["new_owner"])
        self._put(ctx, self.KEY_META + wid,
                  json.dumps({"valuation": cert["valuation"]}))
        self._put(ctx, src_key, wid)
        self._emit("WineMirrored",
                   [wid, a["source_chain"], a["new_owner"]])
        return cert

    def SubmitRemoteHeader(self, ctx):
        a = ctx["args"]
        for n in ("chain_id", "height", "block_hash", "tx_root",
                  "state_root", "timestamp"):
            if n not in a:
                raise ValueError(f"missing arg: {n}")
        hdr = {
            "chain_id": a["chain_id"], "height": int(a["height"]),
            "block_hash": a["block_hash"], "tx_root": a["tx_root"],
            "state_root": a["state_root"], "timestamp": int(a["timestamp"]),
            "submitted_by": ctx.get("creator", "unknown"),
            "submitted_at": int(time.time()),
        }
        s = json.dumps(hdr, ensure_ascii=False)
        self._put(ctx, f"{self.KEY_HEADER}{hdr['chain_id']}:{hdr['height']}", s)
        self._put(ctx, f"{self.KEY_HEADER_LATEST}{hdr['chain_id']}", s)
        self._emit("RemoteHeaderSubmitted",
                   [hdr["chain_id"], str(hdr["height"]), hdr["block_hash"]])
        return hdr

    def QueryRemoteHeader(self, ctx):
        a = ctx["args"]
        cid = a["chain_id"]
        if a.get("height"):
            k = f"{self.KEY_HEADER}{cid}:{a['height']}"
        else:
            k = f"{self.KEY_HEADER_LATEST}{cid}"
        v = self._get(ctx, k)
        if not v:
            raise ValueError("header not found")
        return json.loads(v)

    def SetCommittee(self, ctx):
        a = ctx["args"]
        for n in ("members_json", "threshold"):
            if n not in a:
                raise ValueError(f"missing arg: {n}")
        json.loads(a["members_json"])  # validate
        self._put(ctx, self.KEY_COMMITTEE, a["members_json"])
        self._put(ctx, self.KEY_THRESHOLD, a["threshold"])
        return "committee set"


# ----- Merkle tree helpers (for blocks + cross-chain proofs) -----

def merkle_root(items: List[str]) -> str:
    if not items:
        return ""
    layer = list(items)
    while len(layer) > 1:
        nxt = []
        for i in range(0, len(layer), 2):
            if i + 1 < len(layer):
                nxt.append(sha256_hex((layer[i] + layer[i + 1]).encode()))
            else:
                nxt.append(sha256_hex((layer[i] + layer[i]).encode()))
        layer = nxt
    return layer[0]


def merkle_proof(items: List[str], index: int) -> List[Tuple[str, str]]:
    """Return [(sibling_hash, 'L'|'R'), ...] proving ``items[index]`` is in the tree."""
    if not items or index < 0 or index >= len(items):
        return []
    proof = []
    layer = list(items)
    idx = index
    while len(layer) > 1:
        sib = idx ^ 1
        if sib < len(layer):
            pos = "L" if sib % 2 == 0 else "R"
            proof.append((layer[sib], pos))
        nxt = []
        for i in range(0, len(layer), 2):
            if i + 1 < len(layer):
                nxt.append(sha256_hex((layer[i] + layer[i + 1]).encode()))
            else:
                nxt.append(sha256_hex((layer[i] + layer[i]).encode()))
        layer = nxt
        idx //= 2
    return proof


def verify_merkle_proof(leaf: str, proof: List, root: str) -> bool:
    cur = leaf
    for item in proof:
        if isinstance(item, tuple):
            sib, pos = item
            cur = (sha256_hex((sib + cur).encode()) if pos == "L"
                   else sha256_hex((cur + sib).encode()))
        else:
            cur = sha256_hex((cur + item).encode())
    return cur == root


# ----- Reference ledger / channel -----

@dataclass
class Block:
    height: int
    channel: str
    prev_hash: str
    tx_root: str
    state_hash: str
    timestamp: int
    tx_ids: List[str] = field(default_factory=list)

    def header_dict(self) -> Dict[str, Any]:
        return {
            "height": self.height, "channel": self.channel,
            "block_hash": sha256_hex(json.dumps(asdict(self), sort_keys=True)),
            "tx_root": self.tx_root, "state_hash": self.state_hash,
            "timestamp": self.timestamp, "prev_hash": self.prev_hash,
            "tx_count": len(self.tx_ids),
        }


class FabricChannel:
    """In-process Fabric-compatible channel.

    Holds chaincodes, generates blocks, emits events. Use ``invoke`` /
    ``query`` to drive a deployed chaincode; ``force_flush`` to commit a
    pending block on demand.
    """

    def __init__(self, name: str):
        self.name = name
        self.chaincodes: Dict[str, WineCertChaincode] = {}
        self.blocks: List[Block] = [self._genesis()]
        self.pending: List[Dict] = []
        self.events: List[Dict] = []
        self.height = 0
        self.lock = threading.Lock()
        self._tx_seq = 0

    def _genesis(self) -> Block:
        return Block(height=0, channel=self.name, prev_hash="0" * 64,
                    tx_root="", state_hash="",
                    timestamp=int(time.time()))

    def deploy_chaincode(self, name: str, cc: WineCertChaincode):
        with self.lock:
            self.chaincodes[name] = cc

    def _state_hash(self) -> str:
        h = hashlib.sha256()
        for n in sorted(self.chaincodes.keys()):
            cc = self.chaincodes[n]
            for k in sorted(cc.state.keys()):
                h.update(k.encode())
                h.update(cc.state[k].encode())
        return h.hexdigest()

    def _new_tx_id(self) -> str:
        self._tx_seq += 1
        return sha256_hex(f"{self.name}:{time.time()}:{self._tx_seq}".encode())[:32]

    def force_flush(self) -> Optional[Block]:
        with self.lock:
            if not self.pending:
                return None
            tx_ids = [t["tx_id"] for t in self.pending]
            block = Block(
                height=self.height + 1, channel=self.name,
                prev_hash=sha256_hex(json.dumps(asdict(self.blocks[-1]), sort_keys=True)),
                tx_root=merkle_root(tx_ids),
                state_hash=self._state_hash(),
                timestamp=int(time.time()), tx_ids=tx_ids,
            )
            self.blocks.append(block)
            self.height = block.height
            for t in self.pending:
                for ev in t["events"]:
                    self.events.append({
                        "channel": self.name, "chaincode": t["chaincode"],
                        "topic": ev["topic"], "data": ev["data"],
                        "tx_id": t["tx_id"], "block_height": block.height,
                    })
            self.pending = []
            return block

    def invoke(self, chaincode: str, method: str, args: Dict[str, str],
               creator: str = "relayer", sync: bool = True) -> Dict[str, Any]:
        with self.lock:
            cc = self.chaincodes.get(chaincode)
            if not cc:
                return {"code": 1, "message": f"chaincode {chaincode} not deployed"}
            ctx = {"creator": creator, "args": args, "rwset": {}}
            tx_id = self._new_tx_id()
            ctx["tx_id"] = tx_id
            cc.events = []
            try:
                fn = getattr(cc, method)
                result = fn(ctx)
            except Exception as e:
                cc.events = []
                return {"code": 3, "message": str(e), "tx_id": tx_id}
            self.pending.append({
                "tx_id": tx_id, "chaincode": chaincode,
                "method": method, "args": list(args.keys()),
                "events": list(cc.events),
            })
            ev_buf = list(cc.events)
            cc.events = []
        block = self.force_flush() if sync else None
        return {
            "code": 0, "message": "OK", "tx_id": tx_id,
            "result": json.dumps(result, ensure_ascii=False) if not isinstance(result, str) else result,
            "block": block.header_dict() if block else None,
            "events": ev_buf,
        }

    def query(self, chaincode: str, method: str, args: Dict[str, str]) -> Dict[str, Any]:
        with self.lock:
            cc = self.chaincodes.get(chaincode)
            if not cc:
                return {"code": 1, "message": f"chaincode {chaincode} not deployed"}
            ctx = {"creator": "query", "args": args, "rwset": {}}
            cc.events = []
            try:
                fn = getattr(cc, method)
                result = fn(ctx)
            except Exception as e:
                return {"code": 3, "message": str(e)}
            return {"code": 0, "message": "OK",
                    "result": json.dumps(result, ensure_ascii=False) if not isinstance(result, str) else result}

    def get_block(self, height: int) -> Optional[Block]:
        with self.lock:
            if 0 <= height < len(self.blocks):
                return self.blocks[height]
            return None


# ============================================================
# Optional real-fabric bridge (lazy import)
# ============================================================

class FabricSdkBridge:
    """Thin wrapper around the optional ``fabric-sdk-py`` package.

    Lazy-imported so the rest of the SDK stays usable without Fabric deps.
    Instantiate via :meth:`FabricAdapter.use_real_sdk`.
    """

    def __init__(self, profile_path: str, channel_name: str,
                 chaincode: str = "wine-cert"):
        try:
            import hfc  # fabric-sdk-py
        except ImportError as e:
            raise ImportError(
                "fabric-sdk-py is not installed. Install with `pip install "
                "cmfabric[fabric]` to enable real-Fabric mode."
            ) from e
        from hfc.fabric import Client  # type: ignore
        self.cli = Client(net_profile=profile_path)
        self.channel_name = channel_name
        self.chaincode = chaincode

    def invoke(self, method: str, args: Dict[str, str]) -> Dict[str, Any]:
        cc = self.cli.get_user(org='org1', name='Admin').get_chaincode(
            self.chaincode, self.channel_name)
        try:
            response = cc.invoke(fcn=method, args=list(args.values()))
        except Exception as e:
            return {"code": 3, "message": str(e)}
        tx_id = response.get('txid', '')
        return {"code": 0, "message": "OK", "tx_id": tx_id, "result": response}

    def query(self, method: str, args: Dict[str, str]) -> Dict[str, Any]:
        cc = self.cli.get_user(org='org1', name='Admin').get_chaincode(
            self.chaincode, self.channel_name)
        response = cc.query(fcn=method, args=list(args.values()))
        return {"code": 0, "message": "OK", "result": response}


# ============================================================
# Adapter
# ============================================================

class FabricAdapter(ChainAdapter):
    """Hyperledger Fabric adapter.

    By default uses :class:`FabricChannel` (pure-Python reference). Call
    :meth:`use_real_sdk` to swap in a real Fabric network client.
    """

    name = "fabric"

    def __init__(self, channel_name: str = "winechannel",
                 chaincode: str = "wine-cert",
                 real_sdk: Optional[FabricSdkBridge] = None):
        self.channel_name = channel_name
        self.chaincode = chaincode
        self._real = real_sdk
        if real_sdk is None:
            self._channel = FabricChannel(channel_name)
            cc = WineCertChaincode()
            cc.Init({"creator": "relayer", "args": {}, "rwset": {}})
            self._channel.deploy_chaincode(chaincode, cc)
            self._cc = cc
        else:
            self._channel = None
            self._cc = None

    # ---- mode switching ----
    def use_real_sdk(self, profile_path: str) -> "FabricAdapter":
        self._real = FabricSdkBridge(profile_path, self.channel_name,
                                     self.chaincode)
        return self

    def use_reference(self):
        self._real = None
        if self._channel is None:
            self._channel = FabricChannel(self.channel_name)
            cc = WineCertChaincode()
            cc.Init({"creator": "relayer", "args": {}, "rwset": {}})
            self._channel.deploy_chaincode(self.chaincode, cc)
            self._cc = cc
        return self

    @property
    def channel(self) -> Optional[FabricChannel]:
        return self._channel

    @property
    def chaincode_obj(self) -> Optional[WineCertChaincode]:
        return self._cc

    # ---- ChainAdapter API ----
    def get_chain_info(self) -> ChainInfo:
        if self._real is not None:
            return ChainInfo(chain_id=self.channel_name, version="fabric-real",
                             height=0, extra={"mode": "real_sdk"})
        h = self._channel.height
        block = self._channel.blocks[-1] if self._channel.blocks else None
        return ChainInfo(chain_id=self.channel_name, version="fabric-ref-0.1.0",
                         height=h,
                         block_hash=block.header_dict()["block_hash"] if block else "")

    def get_latest_block(self) -> BlockHeader:
        b = self._channel.get_block(self._channel.height) if self._channel else None
        if not b:
            return BlockHeader(chain_id=self.channel_name, height=0,
                               block_hash="", tx_root="", state_root="",
                               timestamp=int(time.time()))
        hd = b.header_dict()
        return BlockHeader(chain_id=self.channel_name, height=hd["height"],
                           block_hash=hd["block_hash"],
                           tx_root=hd["tx_root"],
                           state_root=hd["state_hash"],
                           timestamp=hd["timestamp"])

    def get_block(self, height: int) -> Optional[BlockHeader]:
        b = self._channel.get_block(height) if self._channel else None
        if not b:
            return None
        hd = b.header_dict()
        return BlockHeader(chain_id=self.channel_name, height=hd["height"],
                           block_hash=hd["block_hash"],
                           tx_root=hd["tx_root"],
                           state_root=hd["state_hash"],
                           timestamp=hd["timestamp"])

    def get_tx(self, tx_id: str) -> Optional[TxRecord]:
        if self._channel is None:
            return None
        for b in self._channel.blocks:
            if tx_id in b.tx_ids:
                return TxRecord(tx_id=tx_id, chain=self.name,
                                method="", args={},
                                timestamp=b.timestamp,
                                block_height=b.height,
                                block_hash=b.header_dict()["block_hash"])
        return None

    def submit_remote_header(self, header: BlockHeader) -> str:
        result = self.invoke("SubmitRemoteHeader", {
            "chain_id": header.chain_id, "height": str(header.height),
            "block_hash": header.block_hash, "tx_root": header.tx_root,
            "state_root": header.state_root,
            "timestamp": str(header.timestamp),
        })
        return result.tx_id

    def query_remote_header(self, chain_id: str,
                            height: Optional[int] = None) -> BlockHeader:
        args = {"chain_id": chain_id}
        if height is not None:
            args["height"] = str(height)
        result = self.query("QueryRemoteHeader", args)
        if result.code != 0:
            raise ValueError(f"remote header not found: {result.message}")
        return BlockHeader.from_dict(json.loads(result.result))

    def invoke(self, method: str, args: Dict[str, str],
               sync: bool = True) -> TxRecord:
        if self._real is not None:
            r = self._real.invoke(method, args)
            return TxRecord(tx_id=r.get("tx_id", ""), chain=self.name,
                            method=method, args=args,
                            timestamp=int(time.time()),
                            code=r.get("code", 0),
                            message=r.get("message", ""),
                            result=json.dumps(r.get("result", "")))
        r = self._channel.invoke(self.chaincode, method, args, sync=sync)
        return TxRecord(
            tx_id=r.get("tx_id", ""), chain=self.name,
            method=method, args=args,
            timestamp=int(time.time()),
            code=r.get("code", 0),
            message=r.get("message", ""),
            result=str(r.get("result", "")),
            events=r.get("events", []),
            block_height=(r.get("block", {}) or {}).get("height", 0),
            block_hash=(r.get("block", {}) or {}).get("block_hash", ""),
        )

    def query(self, method: str, args: Dict[str, str]) -> TxRecord:
        if self._real is not None:
            r = self._real.query(method, args)
            return TxRecord(tx_id="", chain=self.name, method=method,
                            args=args, timestamp=int(time.time()),
                            code=r.get("code", 0),
                            message=r.get("message", ""),
                            result=str(r.get("result", "")))
        r = self._channel.query(self.chaincode, method, args)
        return TxRecord(tx_id="", chain=self.name, method=method,
                        args=args, timestamp=int(time.time()),
                        code=r.get("code", 0),
                        message=r.get("message", ""),
                        result=str(r.get("result", "")))

    def set_committee(self, members: List[str], threshold: int) -> TxRecord:
        return self.invoke("SetCommittee", {
            "members_json": json.dumps(members),
            "threshold": str(threshold),
        })

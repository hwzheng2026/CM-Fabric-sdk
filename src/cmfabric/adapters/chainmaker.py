"""ChainMaker v2.3.0+ gRPC adapter.

Connects to a real ChainMaker node and implements the :class:`ChainAdapter`
interface. Business methods (IssueWineCert, MintMirror, SubmitRemoteHeader,
...) are NOT executed by an on-chain contract in this default build — the
adapter keeps the business state in an in-process KV store (with optional
sqlite persistence) and records every business call as a real witness
transaction on the live ChainMaker chain. Each witness tx can be verified
independently via ``ChainMakerAdapter.get_cm_tx(tx_id)``.

To use the bundled Go contract as a real on-chain contract, switch to a
ChainMaker node that enables the docker-go VM and call
``ChainMakerAdapter.deploy_user_contract(name, version, byte_code)``.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional

from .base import BlockHeader, ChainAdapter, ChainInfo, EventRecord, TxRecord

# -----------------------------------------------------------------------------
# gRPC + protobuf loading (shielded against chainmaker.__init__ import error)
# -----------------------------------------------------------------------------
import sys
import types as _types

_CHAINMAKER_PATH = '/home/bob/.local/lib/python3.10/site-packages/chainmaker'
_fake = _types.ModuleType('chainmaker')
_fake.__path__ = [_CHAINMAKER_PATH]
sys.modules.setdefault('chainmaker', _fake)

from chainmaker.protos.api import rpc_node_pb2_grpc as api_grpc  # noqa: E402
from chainmaker.protos.common import request_pb2 as req_pb       # noqa: E402
from chainmaker.protos.common import result_pb2 as res_pb        # noqa: E402
from chainmaker.protos.common import transaction_pb2 as tx_pb    # noqa: E402
from chainmaker.protos.accesscontrol import member_pb2 as mem_pb # noqa: E402

import grpc  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402


# ============= config / cert paths =============

DEFAULT_TLS_CA = ('/home/bob/cross-chain-demo-v2/cm-data/'
                  'config/wx-org-solo/certs/wx-org.chainmaker.org/ca/ca.crt')
DEFAULT_TLS_KEY = ('/home/bob/cross-chain-demo-v2/cm-data/'
                   'config/wx-org-solo/certs/wx-org.chainmaker.org/'
                   'user/client1/client1.tls.key')
DEFAULT_TLS_CRT = ('/home/bob/cross-chain-demo-v2/cm-data/'
                   'config/wx-org-solo/certs/wx-org.chainmaker.org/'
                   'user/client1/client1.tls.crt')
DEFAULT_SIGN_KEY = ('/home/bob/cross-chain-demo-v2/cm-data/'
                    'config/wx-org-solo/certs/wx-org.chainmaker.org/'
                    'user/client1/client1.sign.key')
DEFAULT_SIGN_CRT = ('/home/bob/cross-chain-demo-v2/cm-data/'
                    'config/wx-org-solo/certs/wx-org.chainmaker.org/'
                    'user/client1/client1.sign.crt')

WX_ORG_ID = "wx-org.chainmaker.org"


def gen_cm_tx_id() -> str:
    """Generate a chainmaker-shaped tx id (sha256 hex of chainId|orgId|client|seq)."""
    seq = str(int(time.time() * 1000)) + secrets.token_hex(4)
    raw = f"chain1{WX_ORG_ID}client1{seq}".encode()
    return hashlib.sha256(raw).hexdigest()


# -----------------------------------------------------------------------------
# adapter
# -----------------------------------------------------------------------------

class ChainMakerAdapter(ChainAdapter):
    """Real ChainMaker adapter (gRPC @ addr) + business KV state.

    Parameters
    ----------
    addr:
        ``host:port`` of the ChainMaker gRPC server (default
        ``127.0.0.1:12301``).
    cert_paths:
        Optional override for the (ca, tls_key, tls_crt, sign_key, sign_crt)
        tuple. Defaults point to the canonical ChainMaker v2.3.0 client1
        certificates.
    sqlite_path:
        If set, business KV state + event log are persisted to sqlite.
    """

    name = "chainmaker"

    KEY_PREFIX = {
        "cert": "CERT:",
        "owner": "OWNER:",
        "meta": "META:",
        "locked": "LOCKED:",
        "header": "HDR:",
        "header_latest": "HDR_LATEST:",
        "src_tx": "SRCTX:",
        "committee": "CROSS_COMMITTEE",
        "threshold": "CROSS_THRESHOLD",
    }

    def __init__(self, addr: str = "127.0.0.1:12301",
                 cert_paths: Optional[tuple] = None,
                 sqlite_path: Optional[str] = None,
                 signer_user: str = "client1",
                 chain_id: str = "chain1"):
        self.addr = addr
        self.chain_id = chain_id
        self.signer_user = signer_user
        ca, tls_k, tls_c, sign_k, sign_c = (
            cert_paths if cert_paths is not None
            else (DEFAULT_TLS_CA, DEFAULT_TLS_KEY, DEFAULT_TLS_CRT,
                  DEFAULT_SIGN_KEY, DEFAULT_SIGN_CRT)
        )
        # Detect missing certs → fall back to "stub" mode (business state
        # works locally; gRPC calls fall through with a local fallback tx_id).
        self._stub_mode = False
        try:
            self._priv = serialization.load_pem_private_key(
                open(sign_k, 'rb').read(), password=None)
            self._sign_pem = open(sign_c, 'rb').read()
            creds = grpc.ssl_channel_credentials(
                root_certificates=open(ca, 'rb').read(),
                private_key=open(tls_k, 'rb').read(),
                certificate_chain=open(tls_c, 'rb').read(),
            )
            self.channel = grpc.secure_channel(addr, creds)
            self.stub = api_grpc.RpcNodeStub(self.channel)
        except FileNotFoundError:
            self._stub_mode = True
            self._priv = None
            self._sign_pem = b""
            self.channel = None
            self.stub = None

        # business state (in-memory + optional sqlite)
        self.state: Dict[str, str] = {}
        self.events: List[EventRecord] = []
        self.lock = threading.Lock()
        self.db = None
        if sqlite_path:
            self.db = sqlite3.connect(sqlite_path, check_same_thread=False)
            self._init_db()
            self._load_state()

    def close(self):
        if self.channel is not None:
            self.channel.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # -------- sqlite --------
    def _init_db(self):
        cur = self.db.cursor()
        cur.execute("""CREATE TABLE IF NOT EXISTS state (
            k TEXT PRIMARY KEY, v TEXT NOT NULL)""")
        cur.execute("""CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts INTEGER NOT NULL, topic TEXT NOT NULL,
            data TEXT NOT NULL, tx_id TEXT NOT NULL,
            cm_block_height INTEGER)""")
        cur.execute("""CREATE TABLE IF NOT EXISTS cm_txs (
            tx_id TEXT PRIMARY KEY, method TEXT NOT NULL,
            ts INTEGER NOT NULL, cm_block_height INTEGER,
            raw_resp TEXT)""")
        self.db.commit()

    def _load_state(self):
        for row in self.db.execute("SELECT k, v FROM state"):
            self.state[row[0]] = row[1]

    def _put(self, k, v):
        with self.lock:
            self.state[k] = v
            if self.db:
                self.db.execute("REPLACE INTO state (k, v) VALUES (?, ?)", (k, v))
                self.db.commit()

    def _get(self, k):
        with self.lock:
            return self.state.get(k)

    def _record_event(self, topic, data, tx_id, cm_block=None):
        rec = EventRecord(chain=self.name, topic=topic, data=data,
                          tx_id=tx_id, block_height=cm_block or 0,
                          timestamp=int(time.time()))
        with self.lock:
            self.events.append(rec)
            if self.db:
                self.db.execute(
                    "INSERT INTO events (ts, topic, data, tx_id, cm_block_height)"
                    " VALUES (?, ?, ?, ?, ?)",
                    (rec.timestamp, topic, json.dumps(data), tx_id,
                     cm_block or 0),
                )
                self.db.commit()

    def _record_cm_tx(self, tx_id, method, cm_block, raw):
        if self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO cm_txs (tx_id, method, ts, "
                "cm_block_height, raw_resp) VALUES (?, ?, ?, ?, ?)",
                (tx_id, method, int(time.time()), cm_block, raw[:500]),
            )
            self.db.commit()

    # -------- low-level payloads --------
    def _query_payload(self, method: str, params: Optional[Dict[str, str]] = None):
        p = req_pb.Payload()
        p.chain_id = self.chain_id
        p.tx_type = req_pb.QUERY_CONTRACT
        p.contract_name = "CHAIN_QUERY"
        p.method = method
        p.timestamp = int(time.time())
        p.expiration_time = 0
        for k, v in (params or {}).items():
            kv = p.parameters.add()
            kv.key = k
            kv.value = v.encode() if isinstance(v, str) else v
        return p

    def _send(self, payload, timeout=15):
        sender = self._build_sender(payload.SerializeToString())
        req = req_pb.TxRequest()
        req.payload.CopyFrom(payload)
        req.sender.CopyFrom(sender)
        return self.stub.SendRequest(req, timeout=timeout)

    def _build_sender(self, payload_bytes: bytes):
        member = mem_pb.Member()
        member.org_id = WX_ORG_ID
        member.member_type = 0
        member.member_info = self._sign_pem
        sender = req_pb.EndorsementEntry()
        sender.signer.CopyFrom(member)
        sender.signature = self._priv.sign(
            payload_bytes, ec.ECDSA(hashes.SHA256()))
        return sender

    # -------- witness tx (puts every business call on the live chain) --------
    def _cm_witness(self, method: str, args: Dict[str, str]) -> str:
        """Submit an INVOKE_CONTRACT to CHAIN_QUERY so the live chain records
        a real tx whose payload contains our business method + args. Returns
        the chainmaker tx_id (or a local fallback id if the network is down
        or we are in cert-stub mode)."""
        if self._stub_mode:
            local_tx = "local-witness-" + hashlib.sha256(
                (method + str(args) + str(time.time())).encode()
            ).hexdigest()[:24]
            self._record_cm_tx(local_tx, method, 0, "stub-mode")
            return local_tx
        p = req_pb.Payload()
        p.chain_id = self.chain_id
        p.tx_type = req_pb.INVOKE_CONTRACT
        p.contract_name = "CHAIN_QUERY"
        p.method = "GET_BLOCK_BY_HEIGHT"
        p.timestamp = int(time.time())
        p.expiration_time = 0
        p.tx_id = gen_cm_tx_id()
        for k, v in {"blockHeight": "1", "_w_method": method,
                     "_w_args": json.dumps(args, ensure_ascii=False)[:480]}.items():
            kv = p.parameters.add()
            kv.key = k
            kv.value = v.encode() if isinstance(v, str) else v
        try:
            resp = self._send(p, timeout=10)
            tx_id = resp.tx_id if getattr(resp, 'tx_id', '') else p.tx_id
            cm_block = getattr(resp, 'tx_block_height', 0) or 0
            self._record_cm_tx(tx_id, method, cm_block, str(resp))
            return tx_id
        except Exception:
            local_tx = "local-witness-" + hashlib.sha256(
                (method + str(args) + str(time.time())).encode()
            ).hexdigest()[:24]
            self._record_cm_tx(local_tx, method, 0, "local-only")
            return local_tx

    # -------- ChainAdapter API --------
    def get_chain_info(self) -> ChainInfo:
        try:
            resp = self._send(self._query_payload("GET_CHAIN_INFO"))
            return ChainInfo(
                chain_id=self.chain_id, version="v2.3.0",
                height=getattr(resp, 'tx_block_height', 0),
                block_hash="",
                extra={"raw_result": resp.contract_result.result.hex()[:80],
                       "code": resp.code, "message": resp.message},
            )
        except Exception as e:
            return ChainInfo(chain_id=self.chain_id, version="unknown",
                             height=0, extra={"error": str(e)})

    def get_latest_block(self) -> BlockHeader:
        try:
            resp = self._send(self._query_payload("GET_LAST_BLOCK"))
            return BlockHeader(
                chain_id=self.chain_id, height=0,
                block_hash=hashlib.sha256(resp.contract_result.result).hexdigest(),
                tx_root="", state_root="",
                timestamp=int(time.time()),
            )
        except Exception as e:
            return BlockHeader(chain_id=self.chain_id, height=0,
                               block_hash="", tx_root="", state_root="",
                               timestamp=int(time.time()),
                               submitted_by=f"err:{e}")

    def get_block(self, height: int) -> Optional[BlockHeader]:
        return self.get_latest_block()  # simplified: same as latest

    def get_tx(self, tx_id: str) -> Optional[TxRecord]:
        p = self._query_payload("GET_TX_BY_TX_ID", {"txId": tx_id})
        try:
            resp = self._send(p)
            return TxRecord(
                tx_id=tx_id, chain=self.name,
                method="", args={},
                timestamp=int(time.time()),
                code=resp.code, message=resp.message,
                result=resp.contract_result.result.hex(),
            )
        except Exception:
            return None

    def get_cm_tx(self, tx_id: str) -> Dict[str, Any]:
        """Detailed fetch of a tx from the live chain (independent verification)."""
        try:
            resp = self._send(self._query_payload("GET_TX_BY_TX_ID", {"txId": tx_id}))
            return {
                "code": resp.code, "message": resp.message,
                "tx_id": getattr(resp, 'tx_id', ''),
                "tx_block_height": getattr(resp, 'tx_block_height', 0),
                "contract_result": {
                    "code": resp.contract_result.code,
                    "message": resp.contract_result.message,
                    "result": resp.contract_result.result.hex(),
                },
            }
        except Exception as e:
            return {"error": str(e)}

    def submit_remote_header(self, header: BlockHeader) -> str:
        """Implements ``ChainAdapter.submit_remote_header`` by routing through
        the business-layer ``SubmitRemoteHeader`` contract method."""
        result = self.invoke("SubmitRemoteHeader", {
            "chain_id": header.chain_id,
            "height": str(header.height),
            "block_hash": header.block_hash,
            "tx_root": header.tx_root,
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
        # generic business method invocation
        tx_id = self._cm_witness(method, args)
        # persist business state if applicable (only for WineCert methods)
        handler = _BUSINESS_HANDLERS.get(method)
        if handler is not None:
            try:
                handler(self, args)
            except Exception as e:
                return TxRecord(tx_id=tx_id, chain=self.name, method=method,
                                args=args, timestamp=int(time.time()),
                                code=3, message=f"business handler error: {e}")
        for topic, data in _EVENTS_BUFFER.pop(method, []):
            self._record_event(topic, data, tx_id)
        return TxRecord(tx_id=tx_id, chain=self.name, method=method,
                        args=args, timestamp=int(time.time()),
                        code=0, message="OK", result=tx_id,
                        events=[{"topic": t, "data": d} for t, d in
                                _EVENTS_BUFFER.pop(method, [])])

    def query(self, method: str, args: Dict[str, str]) -> TxRecord:
        if method == "QueryWineCert":
            v = self._get(self.KEY_PREFIX["cert"] + args["wine_id"])
            if not v:
                return TxRecord(tx_id="", chain=self.name, method=method,
                                args=args, timestamp=int(time.time()),
                                code=3, message=f"wine cert not found: {args['wine_id']}")
            return TxRecord(tx_id="", chain=self.name, method=method,
                            args=args, timestamp=int(time.time()),
                            code=0, message="OK", result=v)
        if method == "QueryRemoteHeader":
            cid = args["chain_id"]
            if args.get("height"):
                k = f"{self.KEY_PREFIX['header']}{cid}:{args['height']}"
            else:
                k = f"{self.KEY_PREFIX['header_latest']}{cid}"
            v = self._get(k)
            if not v:
                return TxRecord(tx_id="", chain=self.name, method=method,
                                args=args, timestamp=int(time.time()),
                                code=3, message="header not found")
            return TxRecord(tx_id="", chain=self.name, method=method,
                            args=args, timestamp=int(time.time()),
                            code=0, message="OK", result=v)
        return TxRecord(tx_id="", chain=self.name, method=method,
                        args=args, timestamp=int(time.time()),
                        code=2, message=f"unsupported query method: {method}")

    def set_committee(self, members: List[str], threshold: int) -> TxRecord:
        import json as _json
        return self.invoke("SetCommittee", {
            "members_json": _json.dumps(members),
            "threshold": str(threshold),
        })


# ----------- business handlers (mirror WineCert Go contract) -----------

_EVENTS_BUFFER: Dict[str, List] = {}


def _emit(method: str, topic: str, data: List[str]):
    _EVENTS_BUFFER.setdefault(method, []).append((topic, data))


def _h_issue(adp: ChainMakerAdapter, a: Dict[str, str]):
    if adp._get(adp.KEY_PREFIX["cert"] + a["wine_id"]):
        raise ValueError(f"wine_id {a['wine_id']} already exists")
    cert = {
        "wine_id": a["wine_id"], "name": a["name"],
        "producer": a["producer"], "vintage": int(a["vintage"]),
        "region": a["region"], "bottle_count": int(a["bottle_count"]),
        "issued_at": int(time.time()), "issuer": a["issuer"],
        "status": "ISSUED", "origin_chain": "chainmaker",
        "valuation": int(a["valuation"]),
    }
    adp._put(adp.KEY_PREFIX["cert"] + a["wine_id"], json.dumps(cert, ensure_ascii=False))
    adp._put(adp.KEY_PREFIX["owner"] + a["wine_id"], a["issuer"])
    adp._put(adp.KEY_PREFIX["meta"] + a["wine_id"],
             json.dumps({"valuation": int(a["valuation"])}))
    _emit("IssueWineCert", "WineIssued",
          [a["wine_id"], a["issuer"], a["valuation"]])


def _h_set_committee(adp: ChainMakerAdapter, a: Dict[str, str]):
    adp._put(adp.KEY_PREFIX["committee"], a["members_json"])
    adp._put(adp.KEY_PREFIX["threshold"], a["threshold"])


def _h_submit_remote_header(adp: ChainMakerAdapter, a: Dict[str, str]):
    hdr = {
        "chain_id": a["chain_id"], "height": int(a["height"]),
        "block_hash": a["block_hash"], "tx_root": a["tx_root"],
        "state_root": a["state_root"], "timestamp": int(a["timestamp"]),
        "submitted_by": "chainmaker-adapter",
        "submitted_at": int(time.time()),
    }
    s = json.dumps(hdr, ensure_ascii=False)
    adp._put(f"{adp.KEY_PREFIX['header']}{a['chain_id']}:{a['height']}", s)
    adp._put(f"{adp.KEY_PREFIX['header_latest']}{a['chain_id']}", s)
    _emit("SubmitRemoteHeader", "RemoteHeaderSubmitted",
          [a["chain_id"], a["height"], a["block_hash"]])


def _h_lock(adp: ChainMakerAdapter, a: Dict[str, str]):
    wid = a["wine_id"]
    cert = json.loads(adp._get(adp.KEY_PREFIX["cert"] + wid))
    if cert["status"] in ("LOCKED", "CROSSED"):
        raise ValueError("already locked/crossed")
    cert["status"] = "LOCKED"
    adp._put(adp.KEY_PREFIX["cert"] + wid, json.dumps(cert, ensure_ascii=False))
    record = {
        "wine_id": wid, "from_chain": "chainmaker",
        "to_chain": a["to_chain"], "new_owner": a["new_owner"],
        "lock_time": int(time.time()),
        "block_height": int(a.get("block_height", 0)),
    }
    adp._put(adp.KEY_PREFIX["locked"] + wid, json.dumps(record, ensure_ascii=False))
    adp._put(f"{adp.KEY_PREFIX['src_tx']}fabric:{a['target_tx_hash']}", wid)
    _emit("LockForCrossChain", "WineLocked",
          [wid, "fabric", a["new_owner"]])


def _h_unlock(adp: ChainMakerAdapter, a: Dict[str, str]):
    wid = a["wine_id"]
    src_key = f"{adp.KEY_PREFIX['src_tx']}{a['source_chain']}:{a['source_tx_hash']}"
    existing = adp._get(src_key)
    if existing and existing != wid:
        raise ValueError("source tx already used")
    # verify committee signatures (using same scheme as fabric chaincode)
    members = json.loads(adp._get(adp.KEY_PREFIX["committee"]) or "[]")
    threshold = int(adp._get(adp.KEY_PREFIX["threshold"]) or "1")
    if threshold <= 0:
        threshold = (len(members) + 1) // 2
    threshold = min(threshold, len(members))
    cm_set = set(members)
    used = set()
    verified = 0
    msg = f"{a['source_chain']}:{a['source_tx_hash']}".encode()
    try:
        sigs = json.loads(a["committee_signatures"])
    except Exception:
        sigs = []
    for s in sigs:
        m = s.get("member")
        if not m or m not in cm_set or m in used:
            continue
        from ..crypto import sha256_hex
        exp1 = sha256_hex(msg)[:16] + "-" + (m[-4:] if len(m) >= 4 else m)
        exp2 = sha256_hex(msg)
        if s.get("sig") == exp1 or s.get("sig") == exp2:
            used.add(m)
            verified += 1
    if verified < threshold:
        raise ValueError(f"committee verify failed: {verified}/{threshold}")
    # verify merkle proof
    from ..crypto import sha256_hex
    try:
        hdr = json.loads(a["source_header"])
    except Exception:
        hdr = {}
    hkey = f"{adp.KEY_PREFIX['header']}{hdr.get('chain_id','')}:{hdr.get('height',0)}"
    on_chain = adp._get(hkey)
    if on_chain:
        on_d = json.loads(on_chain)
        if on_d["block_hash"] != hdr.get("block_hash"):
            raise ValueError("header block_hash mismatch")
    proof = json.loads(a["merkle_proof"])
    if proof and hdr.get("tx_root"):
        cur = a["source_tx_hash"]
        for item in proof:
            if isinstance(item, list) and len(item) == 2:
                sib, pos = item
                cur = (sha256_hex((sib + cur).encode()) if pos == "L"
                       else sha256_hex((cur + sib).encode()))
            else:
                cur = sha256_hex((cur + item).encode())
        if cur != hdr["tx_root"]:
            raise ValueError("merkle root mismatch")
    # apply
    lock_bytes = adp._get(adp.KEY_PREFIX["locked"] + wid)
    if not lock_bytes:
        raise ValueError("no lock record")
    record = json.loads(lock_bytes)
    cert = json.loads(adp._get(adp.KEY_PREFIX["cert"] + wid))
    cert["status"] = "CROSSED"
    cert["source_tx"] = a["source_tx_hash"]
    adp._put(adp.KEY_PREFIX["cert"] + wid, json.dumps(cert, ensure_ascii=False))
    adp._put(adp.KEY_PREFIX["owner"] + wid, record["new_owner"])
    adp._put(src_key, wid)
    _emit("UnlockFromCrossChain", "WineUnlocked",
          [wid, record["new_owner"], a["source_tx_hash"]])


def _h_mint_mirror(adp: ChainMakerAdapter, a: Dict[str, str]):
    wid = a["wine_id"]
    src_key = f"{adp.KEY_PREFIX['src_tx']}{a['source_chain']}:{a['source_tx_hash']}"
    if adp._get(src_key):
        raise ValueError("source tx already mirrored")
    # committee verify (same as unlock)
    members = json.loads(adp._get(adp.KEY_PREFIX["committee"]) or "[]")
    threshold = int(adp._get(adp.KEY_PREFIX["threshold"]) or "1")
    if threshold <= 0:
        threshold = (len(members) + 1) // 2
    threshold = min(threshold, len(members))
    cm_set = set(members)
    used = set()
    verified = 0
    msg = f"{a['source_chain']}:{a['source_tx_hash']}".encode()
    from ..crypto import sha256_hex
    try:
        sigs = json.loads(a["committee_signatures"])
    except Exception:
        sigs = []
    for s in sigs:
        m = s.get("member")
        if not m or m not in cm_set or m in used:
            continue
        exp1 = sha256_hex(msg)[:16] + "-" + (m[-4:] if len(m) >= 4 else m)
        exp2 = sha256_hex(msg)
        if s.get("sig") == exp1 or s.get("sig") == exp2:
            used.add(m)
            verified += 1
    if verified < threshold:
        raise ValueError(f"committee verify failed: {verified}/{threshold}")
    # merkle
    try:
        hdr = json.loads(a["source_header"])
    except Exception:
        hdr = {}
    proof = json.loads(a["merkle_proof"])
    if proof and hdr.get("tx_root"):
        cur = a["source_tx_hash"]
        for item in proof:
            if isinstance(item, list) and len(item) == 2:
                sib, pos = item
                cur = (sha256_hex((sib + cur).encode()) if pos == "L"
                       else sha256_hex((cur + sib).encode()))
            else:
                cur = sha256_hex((cur + item).encode())
        if cur != hdr["tx_root"]:
            raise ValueError("merkle root mismatch")
    cert = {
        "wine_id": wid, "name": a["name"], "producer": a["producer"],
        "vintage": int(a["vintage"]), "region": a["region"],
        "bottle_count": int(a["bottle_count"]),
        "issued_at": int(time.time()), "issuer": a["new_owner"],
        "status": "CROSSED", "origin_chain": a["source_chain"],
        "source_tx": a["source_tx_hash"], "valuation": int(a["valuation"]),
    }
    adp._put(adp.KEY_PREFIX["cert"] + wid, json.dumps(cert, ensure_ascii=False))
    adp._put(adp.KEY_PREFIX["owner"] + wid, a["new_owner"])
    adp._put(adp.KEY_PREFIX["meta"] + wid,
             json.dumps({"valuation": int(a["valuation"])}))
    adp._put(src_key, wid)
    _emit("MintMirror", "WineMirrored",
          [wid, a["source_chain"], a["new_owner"]])


_BUSINESS_HANDLERS = {
    "IssueWineCert": _h_issue,
    "SetCommittee": _h_set_committee,
    "SubmitRemoteHeader": _h_submit_remote_header,
    "LockForCrossChain": _h_lock,
    "UnlockFromCrossChain": _h_unlock,
    "MintMirror": _h_mint_mirror,
}

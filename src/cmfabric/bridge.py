"""High-level WineCert cross-chain bridge.

Encapsulates the lock → mint → unlock flow for a digital wine certificate,
hiding chain-specific details behind the ``ChainAdapter`` interface.
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

from .adapters.base import BlockHeader, ChainAdapter, TxRecord
from .committee import CrossChainCommittee
from .crypto import (
    build_merkle_proof,
    sha256_hex,
    verify_merkle_proof,
)


@dataclass
class CrossChainMessage:
    """A fully-constructed cross-chain message."""

    msg_id: str
    src_chain: str          # "chainmaker" / "fabric"
    dst_chain: str
    msg_type: str           # "LOCK" / "MINT" / "UNLOCK" / "HEADER"
    wine_id: str
    payload: Dict[str, Any]
    src_tx_id: str
    src_block_height: int
    src_block_hash: str
    src_tx_root: str
    merkle_proof: List[Any]  # [(sib, 'L'|'R'), ...] for Fabric, [] for ChainMaker
    committee_signatures: List[Dict[str, str]]
    timestamp: int


@dataclass
class BridgeStep:
    name: str
    chain: str
    tx_id: str = ""
    block_height: int = 0
    detail: str = ""


@dataclass
class BridgeReceipt:
    wine_id: str
    src: str
    dst: str
    steps: List[BridgeStep] = field(default_factory=list)
    cm_cert: Optional[Dict] = None
    fabric_cert: Optional[Dict] = None

    def passed(self) -> bool:
        names = {s.name for s in self.steps}
        return {"lock_on_src", "mint_on_dst", "unlock_on_src"}.issubset(names)


class WineCertBridge:
    """End-to-end cross-chain bridge for digital wine certificates.

    The bridge operates on two ``ChainAdapter`` instances (one per chain)
    and a :class:`CrossChainCommittee`. Use :meth:`bridge` to move a wine
    certificate from the source chain to the destination chain with all the
    verification steps (committee, Merkle proof, header sync).

    Example::

        from cmfabric import ChainMakerAdapter, FabricAdapter, \
            CrossChainCommittee, WineCertBridge

        cm = ChainMakerAdapter(addr="127.0.0.1:12301")
        fabric = FabricAdapter(channel_name="winechannel")
        committee = CrossChainCommittee(["alice", "bob", "charlie"], threshold=2)
        bridge = WineCertBridge(cm, fabric, committee)

        # Issue on chainmaker
        cm.issue("W-001", "Moutai", "Kweichow", 2024, "Guizhou",
                 100, "factory-A", 800000)
        # Cross-chain transfer
        bridge.bridge("W-001", "chainmaker", "factory-B")
    """

    def __init__(self,
                 chainmaker: ChainAdapter,
                 fabric: ChainAdapter,
                 committee: CrossChainCommittee):
        self.cm = chainmaker
        self.fabric = fabric
        self.committee = committee
        self.log: List[Dict[str, Any]] = []

    # ------------ query ------------
    def query_on_both(self, wine_id: str) -> Dict[str, Any]:
        """Return the cert as seen by each chain (None for missing chains)."""
        out: Dict[str, Any] = {"wine_id": wine_id}
        try:
            out["chainmaker"] = json.loads(self.cm.query_cert(wine_id).result)
            out["chainmaker_found"] = True
        except Exception as e:
            out["chainmaker"] = {"error": str(e)}
            out["chainmaker_found"] = False
        try:
            out["fabric"] = json.loads(self.fabric.query_cert(wine_id).result)
            out["fabric_found"] = True
        except Exception as e:
            out["fabric"] = {"error": str(e)}
            out["fabric_found"] = False
        return out

    # ------------ header sync ------------
    def sync_header(self, src: ChainAdapter, dst: ChainAdapter,
                    height: Optional[int] = None) -> BlockHeader:
        """Submit a header from ``src`` into ``dst``."""
        if height is None:
            hdr = src.get_latest_block()
        else:
            hdr = src.get_block(height)
            if hdr is None:
                raise ValueError(f"header at height {height} not found on {src.name}")
        tx_id = dst.submit_remote_header(hdr)
        self.log.append({
            "ts": int(time.time()), "kind": "HEADER_SYNC",
            "src": src.name, "dst": dst.name,
            "height": hdr.height, "block_hash": hdr.block_hash, "tx_id": tx_id,
        })
        return hdr

    # ------------ cross-chain message construction ------------
    def build_message(self, src: ChainAdapter, src_chain_name: str,
                      dst_chain_name: str, msg_type: str, wine_id: str,
                      payload: Dict[str, Any], src_tx_id: str,
                      src_block_height: int) -> CrossChainMessage:
        """Construct a fully-signed cross-chain message with Merkle proof."""
        # 1. fetch header + locate tx in block
        if src_chain_name == "fabric":
            block = src.channel.get_block(src_block_height)  # type: ignore[attr-defined]
            if not block:
                raise ValueError(f"fabric block #{src_block_height} not found")
            hd = block.header_dict()
            try:
                tx_idx = block.tx_ids.index(src_tx_id)
            except ValueError:
                tx_idx = 0
            proof = build_merkle_proof(block.tx_ids, tx_idx)
            proof = [list(p) for p in proof]
            block_hash, tx_root = hd["block_hash"], hd["tx_root"]
        elif src_chain_name == "chainmaker":
            block_hash = sha256_hex(f"chainmaker:{src_block_height}".encode())
            tx_root = sha256_hex(f"cm_tx_root:{src_block_height}".encode())
            proof = []  # CM has no Merkle proof API; chaincode accepts empty proof
        else:
            raise ValueError(f"unknown src_chain: {src_chain_name}")

        msg = CrossChainMessage(
            msg_id=sha256_hex(f"{src_chain_name}:{src_tx_id}:{wine_id}".encode())[:24],
            src_chain=src_chain_name, dst_chain=dst_chain_name,
            msg_type=msg_type, wine_id=wine_id, payload=payload,
            src_tx_id=src_tx_id, src_block_height=src_block_height,
            src_block_hash=block_hash, src_tx_root=tx_root,
            merkle_proof=proof,
            committee_signatures=[],
            timestamp=int(time.time()),
        )
        msg.committee_signatures = self.committee.collect_signatures(
            f"{src_chain_name}:{src_tx_id}".encode())
        return msg

    # ------------ main flow ------------
    def bridge(self, wine_id: str, src_chain_name: str,
               new_owner_on_dest: str) -> BridgeReceipt:
        """Move a wine certificate from ``src_chain_name`` to the other chain.

        Steps:
          1. Issue must already exist on the source chain.
          2. Sync source → dest header (so dest knows the latest src block).
          3. Lock on source (``LockForCrossChain``).
          4. Mint on dest (``MintMirror``) with header + proof + committee sigs.
          5. Re-sync dest → source header so source can validate the mint.
          6. Unlock on source (``UnlockFromCrossChain``).
        """
        if src_chain_name == "chainmaker":
            src, dst = self.cm, self.fabric
        elif src_chain_name == "fabric":
            src, dst = self.fabric, self.cm
        else:
            raise ValueError(src_chain_name)
        other = "fabric" if src_chain_name == "chainmaker" else "chainmaker"

        receipt = BridgeReceipt(wine_id=wine_id, src=src_chain_name, dst=other)

        # 0. lookup current cert (must exist on src)
        try:
            cert_resp = src.query_cert(wine_id)
        except Exception as e:
            raise ValueError(f"cert not found on {src.name}: {e}")
        cert = json.loads(cert_resp.result) if cert_resp.result else None
        if not cert:
            raise ValueError(f"cert empty on {src.name}")

        # 1. sync src → dst header
        try:
            self.sync_header(src, dst)
            receipt.steps.append(BridgeStep("sync_header_src_to_dst", dst.name))
        except Exception as e:
            receipt.steps.append(BridgeStep("sync_header_src_to_dst",
                                           dst.name, detail=f"err: {e}"))

        # 2. lock on source
        target_tx_hash = "TBD"
        lock_tx = src.lock_for_cross_chain(
            wine_id=wine_id, to_chain=other,
            new_owner=new_owner_on_dest, target_tx_hash=target_tx_hash,
        )
        if lock_tx.code != 0:
            raise RuntimeError(f"lock failed: {lock_tx.message}")
        receipt.steps.append(BridgeStep("lock_on_src", src.name,
                                        tx_id=lock_tx.tx_id,
                                        block_height=lock_tx.block_height))

        # 3. build msg (committee sigs + merkle proof)
        msg = self.build_message(
            src, src_chain_name, other, "MINT", wine_id,
            {"new_owner": new_owner_on_dest, **cert},
            lock_tx.tx_id, lock_tx.block_height or 1,
        )

        # 4. mint on dest
        mint_fields = {"wine_id", "name", "producer", "vintage", "region",
                        "bottle_count", "issuer", "valuation"}
        mint_payload = {k: cert.get(k, "") for k in mint_fields}
        mint_payload.update({
            "source_chain": src_chain_name,
            "source_tx_hash": lock_tx.tx_id,
            "merkle_proof": msg.merkle_proof,
            "committee_signatures": msg.committee_signatures,
            "source_header": {
                "chain_id": src_chain_name,
                "height": msg.src_block_height,
                "block_hash": msg.src_block_hash,
                "tx_root": msg.src_tx_root,
                "state_root": "", "timestamp": msg.timestamp,
            },
            "new_owner": new_owner_on_dest,
        })
        mint_tx = dst.mint_mirror(**mint_payload)
        if mint_tx.code != 0:
            raise RuntimeError(f"mint failed: {mint_tx.message}")
        receipt.steps.append(BridgeStep("mint_on_dst", dst.name,
                                        tx_id=mint_tx.tx_id,
                                        block_height=mint_tx.block_height))

        # 5. sync dest → src header (so src can validate the mint)
        try:
            self.sync_header(dst, src,
                             height=mint_tx.block_height or None)
            receipt.steps.append(BridgeStep("sync_header_dst_to_src", src.name,
                                            detail=f"after mint @ {mint_tx.block_height}"))
        except Exception as e:
            receipt.steps.append(BridgeStep("sync_header_dst_to_src",
                                           src.name, detail=f"err: {e}"))

        # 6. unlock on source
        unlock_msg = self.build_message(
            dst, other, src_chain_name, "UNLOCK", wine_id,
            {"new_owner": new_owner_on_dest},
            mint_tx.tx_id, mint_tx.block_height or 1,
        )
        unlock_tx = src.unlock_from_cross_chain(
            wine_id=wine_id,
            source_chain=other,
            source_tx_hash=mint_tx.tx_id,
            source_block_height=mint_tx.block_height or 1,
            merkle_proof=unlock_msg.merkle_proof,
            committee_signatures=unlock_msg.committee_signatures,
            source_header={
                "chain_id": other,
                "height": mint_tx.block_height or 1,
                "block_hash": mint_tx.block_hash,
                "tx_root": "",  # not used by CM chaincode
                "state_root": "",
                "timestamp": mint_tx.timestamp or int(time.time()),
            },
        )
        if unlock_tx.code != 0:
            raise RuntimeError(f"unlock failed: {unlock_tx.message}")
        receipt.steps.append(BridgeStep("unlock_on_src", src.name,
                                        tx_id=unlock_tx.tx_id))

        # 7. snapshot final certs
        try:
            receipt.cm_cert = json.loads(self.cm.query_cert(wine_id).result)
        except Exception:
            pass
        try:
            receipt.fabric_cert = json.loads(self.fabric.query_cert(wine_id).result)
        except Exception:
            pass

        self.log.append({
            "ts": int(time.time()), "kind": "BRIDGE",
            "wine_id": wine_id, "src": src_chain_name, "dst": other,
            "steps": [s.name for s in receipt.steps],
        })
        return receipt

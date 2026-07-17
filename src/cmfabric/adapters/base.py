"""Abstract chain adapter interface.

Defines the contract every chain-side adapter must implement. The SDK ships
with two concrete adapters:

  - :class:`cmfabric.adapters.chainmaker.ChainMakerAdapter` — talks to a real
    ChainMaker v2.3+ node over gRPC.
  - :class:`cmfabric.adapters.fabric.FabricAdapter` — talks to a Hyperledger
    Fabric network. The shipped default uses the optional ``fabric-sdk-py``
    package when available, and falls back to an in-process Python reference
    ledger for offline development and CI.

Implementations only need to expose a small surface: chain info, latest block
header, block-by-height query, tx-by-id query, business method invocation,
committee configuration, and remote-header submission.
"""
from __future__ import annotations

import abc
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional


@dataclass
class BlockHeader:
    """Cross-chain block header summary. Same shape as our Go contract's RemoteHeader."""

    chain_id: str
    height: int
    block_hash: str
    tx_root: str
    state_root: str
    timestamp: int
    submitted_by: str = ""
    submitted_at: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "BlockHeader":
        return cls(**d)


@dataclass
class TxRecord:
    """Receipt of a business transaction on a chain."""

    tx_id: str
    chain: str  # "chainmaker" / "fabric"
    method: str
    args: Dict[str, str]
    timestamp: int
    block_height: int = 0
    block_hash: str = ""
    code: int = 0
    message: str = "OK"
    result: str = ""
    events: List[Dict[str, str]] = field(default_factory=list)


@dataclass
class EventRecord:
    """A contract event emitted by a chain (used for cross-chain polling)."""

    chain: str
    topic: str
    data: List[str]
    tx_id: str
    block_height: int = 0
    timestamp: int = 0


@dataclass
class ChainInfo:
    """Top-level chain metadata."""

    chain_id: str
    version: str
    height: int
    block_hash: str = ""
    extra: Dict[str, Any] = field(default_factory=dict)


class ChainAdapter(abc.ABC):
    """Abstract base class for chain adapters.

    All concrete adapters (ChainMaker, Fabric) implement this surface so the
    bridge / relayer logic is chain-agnostic.
    """

    name: str = "abstract"

    @abc.abstractmethod
    def get_chain_info(self) -> ChainInfo:
        """Return top-level metadata for the connected chain."""

    @abc.abstractmethod
    def get_latest_block(self) -> BlockHeader:
        """Return the header of the latest committed block."""

    @abc.abstractmethod
    def get_block(self, height: int) -> Optional[BlockHeader]:
        """Return the header at ``height`` (None if not yet committed)."""

    @abc.abstractmethod
    def get_tx(self, tx_id: str) -> Optional[TxRecord]:
        """Return a tx receipt by id, or None if unknown."""

    @abc.abstractmethod
    def submit_remote_header(self, header: BlockHeader) -> str:
        """Submit a remote-chain block header to this chain (returns witness tx_id)."""

    @abc.abstractmethod
    def query_remote_header(
        self, chain_id: str, height: Optional[int] = None
    ) -> BlockHeader:
        """Return a previously-submitted remote header."""

    @abc.abstractmethod
    def invoke(self, method: str, args: Dict[str, str],
               sync: bool = True) -> TxRecord:
        """Invoke a business-layer method (e.g. IssueWineCert)."""

    @abc.abstractmethod
    def query(self, method: str, args: Dict[str, str]) -> TxRecord:
        """Read-only invocation (no block produced)."""

    @abc.abstractmethod
    def set_committee(self, members: List[str], threshold: int) -> TxRecord:
        """Configure the cross-chain committee."""

    # ----- business helpers -----

    def issue(self, wine_id: str, name: str, producer: str, vintage: int,
              region: str, bottle_count: int, issuer: str,
              valuation: int) -> TxRecord:
        return self.invoke("IssueWineCert", {
            "wine_id": wine_id, "name": name, "producer": producer,
            "vintage": str(vintage), "region": region,
            "bottle_count": str(bottle_count), "issuer": issuer,
            "valuation": str(valuation),
        })

    def query_cert(self, wine_id: str) -> TxRecord:
        return self.query("QueryWineCert", {"wine_id": wine_id})

    def lock_for_cross_chain(self, wine_id: str, to_chain: str,
                             new_owner: str, target_tx_hash: str,
                             block_height: int = 0) -> TxRecord:
        return self.invoke("LockForCrossChain", {
            "wine_id": wine_id, "to_chain": to_chain,
            "new_owner": new_owner, "target_tx_hash": target_tx_hash,
            "block_height": str(block_height),
        })

    def unlock_from_cross_chain(self, wine_id: str, source_chain: str,
                                source_tx_hash: str, source_block_height: int,
                                merkle_proof: List[str],
                                committee_signatures: List[Dict[str, str]],
                                source_header: Dict[str, Any]) -> TxRecord:
        import json
        return self.invoke("UnlockFromCrossChain", {
            "wine_id": wine_id, "source_chain": source_chain,
            "source_tx_hash": source_tx_hash,
            "source_block_height": str(source_block_height),
            "merkle_proof": json.dumps(merkle_proof),
            "committee_signatures": json.dumps(committee_signatures),
            "source_header": json.dumps(source_header),
        })

    def mint_mirror(self, wine_id: str, name: str, producer: str, vintage: int,
                    region: str, bottle_count: int, issuer: str,
                    valuation: int, source_chain: str, source_tx_hash: str,
                    merkle_proof: List[str],
                    committee_signatures: List[Dict[str, str]],
                    source_header: Dict[str, Any], new_owner: str) -> TxRecord:
        import json
        return self.invoke("MintMirror", {
            "wine_id": wine_id, "name": name, "producer": producer,
            "vintage": str(vintage), "region": region,
            "bottle_count": str(bottle_count), "issuer": issuer,
            "valuation": str(valuation),
            "source_chain": source_chain, "source_tx_hash": source_tx_hash,
            "merkle_proof": json.dumps(merkle_proof),
            "committee_signatures": json.dumps(committee_signatures),
            "source_header": json.dumps(source_header),
            "new_owner": new_owner,
        })

"""cmfabric - Cross-chain middleware SDK for ChainMaker and Hyperledger Fabric.

Public API:
  - ``ChainAdapter`` / ``ChainMakerAdapter`` / ``FabricAdapter``: chain-side wrappers
  - ``WineCertBridge``: high-level cross-chain bridge for digital wine certificates
  - ``CrossChainCommittee`` / ``CrossChainRelayer``: committee + relayer primitives
  - ``CryptoUtils``: SHA256 + committee signing + Merkle proof helpers
"""

from .adapters.base import (
    ChainAdapter,
    BlockHeader,
    TxRecord,
    EventRecord,
    ChainInfo,
)
from .adapters.chainmaker import ChainMakerAdapter
from .adapters.fabric import FabricAdapter, FabricChannel, WineCertChaincode
from .crypto import (
    sha256_hex,
    committee_sign,
    verify_committee_signatures,
    merkle_root,
    build_merkle_proof,
    verify_merkle_proof,
)
from .committee import CrossChainCommittee
from .bridge import WineCertBridge, CrossChainMessage
from .relayer import CrossChainRelayer

__version__ = "0.1.0"

__all__ = [
    # adapters
    "ChainAdapter",
    "ChainMakerAdapter",
    "FabricAdapter",
    "FabricChannel",
    "WineCertChaincode",
    "BlockHeader",
    "TxRecord",
    "EventRecord",
    "ChainInfo",
    # crypto
    "sha256_hex",
    "committee_sign",
    "verify_committee_signatures",
    "merkle_root",
    "build_merkle_proof",
    "verify_merkle_proof",
    # committee + relayer + bridge
    "CrossChainCommittee",
    "CrossChainRelayer",
    "WineCertBridge",
    "CrossChainMessage",
]

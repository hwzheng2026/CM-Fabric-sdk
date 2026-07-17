"""Cross-chain committee (off-chain multi-signature scheme)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Tuple

from .crypto import committee_sign, verify_committee_signatures


@dataclass
class CrossChainCommittee:
    """Off-chain committee that collectively endorses cross-chain messages.

    Each member signs ``"{src_chain}:{src_tx_id}"`` so the same signatures
    can be verified on either side of the bridge.

    For production, swap :meth:`sign` for an ECDSA/Ed25519 implementation
    that uses a per-member private key.
    """

    members: List[str]
    threshold: int

    def __post_init__(self):
        if self.threshold <= 0:
            self.threshold = (len(self.members) + 1) // 2
        if self.threshold > len(self.members):
            self.threshold = len(self.members)

    def sign(self, message: bytes, member: str) -> Dict[str, str]:
        if member not in self.members:
            raise ValueError(f"{member} not in committee")
        return {"member": member, "sig": committee_sign(message, member)}

    def collect_signatures(self, message: bytes) -> List[Dict[str, str]]:
        """Every member signs (demo: don't filter by threshold on collection)."""
        return [self.sign(message, m) for m in self.members]

    def verify(self, message: bytes, sigs: List[Dict[str, str]]) -> Tuple[bool, str]:
        return verify_committee_signatures(
            message, sigs, self.members, self.threshold)

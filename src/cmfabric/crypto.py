"""SHA256 + committee signing + Merkle proof utilities.

Kept dependency-free (only ``hashlib`` + ``typing``) so it can be reused by
both the bridge, the relayer, the ChainMaker adapter and the Fabric
chaincode reference implementation.
"""
from __future__ import annotations

import hashlib
from typing import Iterable, List, Sequence, Tuple, Union


def sha256_hex(data: Union[bytes, str]) -> str:
    """SHA-256 hex digest of ``data``."""
    if isinstance(data, str):
        data = data.encode()
    return hashlib.sha256(data).hexdigest()


# ----- committee signing -----

def short_member(member: str) -> str:
    """Last 4 chars of a committee member id (demo-style signature scheme)."""
    return member[-4:] if len(member) >= 4 else member


def committee_sign(message: Union[bytes, str], member: str) -> str:
    """Demo-style committee signature.

    Returns ``sha256(message)[:16] + "-" + shortMember(member)``. This is a
    deterministic placeholder suitable for end-to-end demos; for production
    replace with ECDSA/Ed25519 over ``message`` and a per-member key.
    """
    return sha256_hex(message)[:16] + "-" + short_member(member)


def verify_committee_signatures(
    message: Union[bytes, str],
    sigs: Sequence[dict],
    committee: Iterable[str],
    threshold: int,
) -> Tuple[bool, str]:
    """Verify that at least ``threshold`` committee members signed ``message``.

    Returns ``(ok, detail)``.
    """
    members = list(committee)
    if threshold <= 0:
        threshold = (len(members) + 1) // 2
    threshold = min(threshold, len(members))
    cm = set(members)
    used: set = set()
    verified = 0
    for s in sigs:
        m = s.get("member")
        if not m or m not in cm or m in used:
            continue
        exp1 = sha256_hex(message)[:16] + "-" + short_member(m)
        exp2 = sha256_hex(message)
        if s.get("sig") == exp1 or s.get("sig") == exp2:
            used.add(m)
            verified += 1
    if verified < threshold:
        return False, f"only {verified}/{threshold} valid"
    return True, f"verified {verified}/{threshold}"


# ----- Merkle tree -----

def merkle_root(items: Sequence[str]) -> str:
    """SHA-256 Merkle root.

    ``items`` are treated as already-hashed leaves (callers must SHA-256
    their data themselves if needed). Empty input → empty string.
    """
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


def build_merkle_proof(items: Sequence[str], index: int) -> List[Tuple[str, str]]:
    """Return ``[(sibling, 'L'|'R'), ...]`` proving ``items[index]``.

    ``L`` means the sibling sits to the left of the current node; ``R``
    means to the right. The verifier uses the direction tag to reconstruct
    the exact hash combination used by :func:`merkle_root`. ``items`` are
    treated as already-hashed leaves (no extra hashing).

    Odd-layer nodes are duplicated (so the layer always has even length);
    the duplicate pair produces a same-hash sibling which is included in
    the proof as ``(self_hash, 'R')``.
    """
    if not items or index < 0 or index >= len(items):
        return []
    proof: List[Tuple[str, str]] = []
    layer = list(items)
    idx = index
    while len(layer) > 1:
        sib = idx ^ 1
        if sib < len(layer):
            pos = "L" if sib % 2 == 0 else "R"
            proof.append((layer[sib], pos))
        else:
            # odd node: duplicate self to the right
            pos = "R"
            proof.append((layer[idx], pos))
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
    """Verify ``proof`` against ``root``.

    ``proof`` can be a list of ``(sibling, 'L'|'R')`` tuples (preferred) or
    a flat list of sibling hashes (in which case every sibling is assumed
    to sit on the right).
    """
    cur = leaf
    for item in proof:
        if isinstance(item, tuple):
            sib, pos = item
            cur = (sha256_hex((sib + cur).encode()) if pos == "L"
                   else sha256_hex((cur + sib).encode()))
        else:
            cur = sha256_hex((cur + item).encode())
    return cur == root


__all__ = [
    "sha256_hex",
    "short_member",
    "committee_sign",
    "verify_committee_signatures",
    "merkle_root",
    "build_merkle_proof",
    "verify_merkle_proof",
]

"""Tests for crypto helpers."""
from cmfabric.crypto import (
    sha256_hex, committee_sign, verify_committee_signatures,
    merkle_root, build_merkle_proof, verify_merkle_proof,
    short_member,
)


def test_sha256_hex():
    assert sha256_hex("abc") == sha256_hex(b"abc")
    assert len(sha256_hex("anything")) == 64


def test_short_member():
    assert short_member("alice") == "lice"
    assert short_member("bo") == "bo"


def test_committee_sign_and_verify_ok():
    msg = b"chainmaker:abc123"
    sigs = [{"member": m, "sig": committee_sign(msg, m)}
            for m in ["alice", "bob", "charlie", "dave", "eve"]]
    ok, msg_out = verify_committee_signatures(msg, sigs,
        ["alice", "bob", "charlie", "dave", "eve"], 3)
    assert ok, msg_out


def test_committee_sign_and_verify_partial():
    msg = b"chainmaker:abc123"
    sigs = [{"member": "alice", "sig": committee_sign(msg, "alice")},
            {"member": "bob", "sig": committee_sign(msg, "bob")}]
    ok, msg_out = verify_committee_signatures(msg, sigs,
        ["alice", "bob", "charlie", "dave", "eve"], 3)
    assert not ok
    assert "2/3" in msg_out


def test_committee_sign_and_verify_bad_sig():
    msg = b"chainmaker:abc123"
    sigs = [{"member": m, "sig": "garbage"} for m in
            ["alice", "bob", "charlie", "dave", "eve"]]
    ok, _ = verify_committee_signatures(msg, sigs,
        ["alice", "bob", "charlie", "dave", "eve"], 3)
    assert not ok


def test_committee_sign_and_verify_outsider_ignored():
    msg = b"chainmaker:abc123"
    sigs = [{"member": m, "sig": committee_sign(msg, m)} for m in
            ["alice", "bob", "charlie", "dave", "eve", "mallory"]]
    ok, _ = verify_committee_signatures(msg, sigs,
        ["alice", "bob", "charlie", "dave", "eve"], 3)
    assert ok  # mallory's signature is simply ignored


def test_merkle_root_empty():
    assert merkle_root([]) == ""


def test_merkle_root_single():
    leaf = sha256_hex("abc".encode())
    assert merkle_root([leaf]) == leaf


def test_merkle_proof_and_verify_roundtrip():
    items = [sha256_hex(f"tx{i}".encode()) for i in range(5)]
    root = merkle_root(items)
    for idx in range(len(items)):
        proof = build_merkle_proof(items, idx)
        # proof elements are (sibling, 'L'|'R') tuples
        for p in proof:
            assert isinstance(p, tuple) and len(p) == 2
            assert p[1] in ("L", "R")
        assert verify_merkle_proof(items[idx], proof, root), \
            f"verify failed for idx={idx}"


def test_merkle_proof_tampered():
    items = [sha256_hex(f"tx{i}".encode()) for i in range(5)]
    root = merkle_root(items)
    proof = build_merkle_proof(items, 0)
    tampered = list(proof)
    if tampered:
        sib, pos = tampered[0]
        tampered[0] = ("00" * 32, pos)
    assert not verify_merkle_proof(items[0], tampered, root)


def test_merkle_proof_invalid_index():
    items = [sha256_hex(f"tx{i}".encode()) for i in range(3)]
    assert build_merkle_proof(items, -1) == []
    assert build_merkle_proof(items, 99) == []
    assert build_merkle_proof([], 0) == []

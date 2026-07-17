"""Tests for the Fabric adapter + WineCert chaincode reference."""
import json
import pytest

from cmfabric import FabricAdapter
from cmfabric.adapters.fabric import WineCertChaincode, merkle_root, merkle_proof, verify_merkle_proof


def test_fabric_issue_and_query(fabric_adapter):
    tx = fabric_adapter.issue("W-001", "Moutai", "Kweichow", 2024,
                              "Guizhou", 100, "factory-A", 800000)
    assert tx.code == 0
    assert tx.tx_id

    q = fabric_adapter.query_cert("W-001")
    assert q.code == 0
    cert = json.loads(q.result)
    assert cert["wine_id"] == "W-001"
    assert cert["status"] == "ISSUED"
    assert cert["origin_chain"] == "fabric"


def test_fabric_transfer(fabric_adapter):
    fabric_adapter.issue("W-002", "Wuliangye", "Wuliangye", 2024,
                         "Sichuan", 50, "factory-A", 300000)
    tx = fabric_adapter.invoke("TransferWineCert", {
        "wine_id": "W-002", "new_owner": "factory-B"})
    assert tx.code == 0
    cert = json.loads(fabric_adapter.query_cert("W-002").result)
    assert cert["issuer"] == "factory-B"


def test_fabric_lock_and_query_block(fabric_adapter):
    fabric_adapter.issue("W-003", "X", "Y", 2024, "Z", 10, "I", 100)
    tx = fabric_adapter.lock_for_cross_chain(
        "W-003", "chainmaker", "factory-B", "TBD")
    assert tx.code == 0
    cert = json.loads(fabric_adapter.query_cert("W-003").result)
    assert cert["status"] == "LOCKED"


def test_fabric_submit_remote_header(fabric_adapter):
    from cmfabric import BlockHeader
    hdr = BlockHeader(
        chain_id="chainmaker", height=42,
        block_hash="0xabc", tx_root="0xdef",
        state_root="0x123", timestamp=12345)
    tx_id = fabric_adapter.submit_remote_header(hdr)
    assert isinstance(tx_id, str) and tx_id
    got = fabric_adapter.query_remote_header("chainmaker", 42)
    assert got.height == 42
    assert got.block_hash == "0xabc"
    assert got.tx_root == "0xdef"


def test_fabric_chaincode_set_committee(fabric_adapter):
    tx = fabric_adapter.set_committee(["a", "b", "c"], 2)
    assert tx.code == 0
    # Committee + threshold stored in chaincode state
    cc = fabric_adapter.chaincode_obj
    import json as _json
    members = _json.loads(cc.state[cc.KEY_COMMITTEE])
    assert members == ["a", "b", "c"]
    assert cc.state[cc.KEY_THRESHOLD] == "2"


def test_fabric_block_progression(fabric_adapter):
    h0 = fabric_adapter.get_chain_info().height
    fabric_adapter.issue("W-A", "X", "Y", 2024, "Z", 1, "I", 1)
    h1 = fabric_adapter.get_chain_info().height
    assert h1 >= h0
    assert h1 == h0 + 1  # sync invoke → one block per call


def test_merkle_proof_via_chaincode(fabric_adapter):
    """Submit 4 issues to one block, generate a Merkle proof, verify it."""
    import secrets
    wid = f"W-{secrets.token_hex(3).upper()}"
    tx_ids = []
    for i in range(4):
        # sync=False → accumulate into pending block
        r = fabric_adapter.invoke("IssueWineCert", {
            "wine_id": f"{wid}-{i}", "name": "n", "producer": "p",
            "vintage": "2024", "region": "r", "bottle_count": "1",
            "issuer": "i", "valuation": "100"}, sync=False)
        tx_ids.append(r.tx_id)
    # flush manually
    fabric_adapter.channel.force_flush()
    block = fabric_adapter.channel.get_block(fabric_adapter.channel.height)
    assert len(block.tx_ids) >= 4
    root = block.tx_root
    # build proof for tx_ids[0]
    items = block.tx_ids
    idx = items.index(tx_ids[0])
    proof = merkle_proof(items, idx)
    assert verify_merkle_proof(tx_ids[0], proof, root)

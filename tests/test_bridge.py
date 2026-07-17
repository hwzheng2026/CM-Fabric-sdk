"""Tests for the WineCertBridge end-to-end flow."""
import json
import pytest

from cmfabric import (
    ChainMakerAdapter, FabricAdapter, CrossChainCommittee,
    WineCertBridge,
)


@pytest.fixture
def bridge(fabric_adapter, committee, tmp_path):
    """A bridge using the Fabric reference ledger + a sqlite-backed
    ChainMaker adapter (no live ChainMaker node needed in CI)."""
    cm = ChainMakerAdapter(
        addr="127.0.0.1:9999",  # never actually contacted — sqlite path
        sqlite_path=str(tmp_path / "cm.db"),
    )
    # initialise committee state via the business handler path
    cm._put(cm.KEY_PREFIX["committee"], json.dumps(committee.members))
    cm._put(cm.KEY_PREFIX["threshold"], str(committee.threshold))
    return WineCertBridge(cm, fabric_adapter, committee)


def test_bridge_cm_to_fabric(bridge):
    cm = bridge.cm
    fabric = bridge.fabric
    cm.issue("W-C2F", "Moutai", "Kweichow", 2024, "Guizhou",
             100, "factory-A", 800000)
    receipt = bridge.bridge("W-C2F", "chainmaker", "factory-B")
    assert receipt.passed()
    assert {s.name for s in receipt.steps} >= {
        "lock_on_src", "mint_on_dst", "unlock_on_src"}
    assert receipt.cm_cert["status"] == "CROSSED"
    assert receipt.fabric_cert["status"] == "CROSSED"
    assert receipt.fabric_cert["issuer"] == "factory-B"
    assert receipt.fabric_cert["origin_chain"] == "chainmaker"


def test_bridge_fabric_to_cm(bridge):
    cm = bridge.cm
    fabric = bridge.fabric
    fabric.issue("W-F2C", "Wuliangye", "Wuliangye", 2024,
                 "Sichuan", 50, "factory-X", 300000)
    receipt = bridge.bridge("W-F2C", "fabric", "factory-Y")
    assert receipt.passed()
    assert receipt.cm_cert["status"] == "CROSSED"
    assert receipt.cm_cert["issuer"] == "factory-Y"
    assert receipt.cm_cert["origin_chain"] == "fabric"
    assert receipt.fabric_cert["status"] == "CROSSED"


def test_bridge_rejects_double_mint(bridge):
    cm = bridge.cm
    cm.issue("W-DUP", "X", "Y", 2024, "Z", 1, "I", 1)
    bridge.bridge("W-DUP", "chainmaker", "factory-B")
    # try a second bridge of the same wine — should fail because the cert
    # is already CROSSED on chainmaker (cannot lock again)
    with pytest.raises(Exception):
        bridge.bridge("W-DUP", "chainmaker", "factory-C")


def test_bridge_rejects_bad_committee_signature(bridge):
    """Tamper with one of the committee signatures — MintMirror should fail."""
    cm = bridge.cm
    fabric = bridge.fabric
    cm.issue("W-BAD-SIG", "X", "Y", 2024, "Z", 1, "I", 1)
    # Patch the committee to have a corrupted signer so signatures fail
    cm.committee = CrossChainCommittee(["ghost1", "ghost2", "ghost3"], 3)
    # The bridge uses its own committee, not the adapter's — patch bridge:
    bridge.committee = cm.committee
    with pytest.raises(Exception):
        bridge.bridge("W-BAD-SIG", "chainmaker", "factory-B")

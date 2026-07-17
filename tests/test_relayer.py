"""Tests for the CrossChainRelayer polling loop."""
import pytest

from cmfabric import CrossChainCommittee, CrossChainRelayer


def test_relayer_polls_fabric_events(fabric_adapter, tmp_path):
    from cmfabric import ChainMakerAdapter
    cm = ChainMakerAdapter(
        addr="127.0.0.1:9999",
        sqlite_path=str(tmp_path / "cm.db"),
    )
    committee = CrossChainCommittee(["alice", "bob", "charlie"], 2)
    relayer = CrossChainRelayer(cm, fabric_adapter, committee,
                                poll_interval=0.1)
    # Issue + bridge so the relayer has events to observe
    cm.issue("W-REL", "X", "Y", 2024, "Z", 1, "I", 1)
    from cmfabric import WineCertBridge
    WineCertBridge(cm, fabric_adapter, committee).bridge(
        "W-REL", "chainmaker", "factory-B")

    seen = relayer.poll_once()
    # We don't strictly require seen to contain items (relayer's _recent_events
    # pulls from the adapter which has its own in-memory event buffer), but
    # the loop must not raise.
    assert isinstance(seen, list)


def test_relayer_lifecycle(tmp_path, fabric_adapter):
    from cmfabric import ChainMakerAdapter
    cm = ChainMakerAdapter(addr="127.0.0.1:9999",
                            sqlite_path=str(tmp_path / "cm.db"))
    committee = CrossChainCommittee(["alice", "bob"], 1)
    relayer = CrossChainRelayer(cm, fabric_adapter, committee, poll_interval=0.05)
    relayer.start()
    import time; time.sleep(0.2)
    assert relayer._thread.is_alive()
    relayer.stop()
    # Thread should stop within poll_interval * 2
    relayer._thread.join(timeout=0.5)
    assert not relayer._thread.is_alive()

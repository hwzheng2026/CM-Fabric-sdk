"""Shared pytest fixtures."""
import json
import pytest


@pytest.fixture
def fabric_adapter():
    from cmfabric import FabricAdapter
    a = FabricAdapter(channel_name="winechannel-test")
    # Default committee so chaincode knows about it.
    a.set_committee(["alice", "bob", "charlie", "dave", "eve"], threshold=3)
    return a


@pytest.fixture
def committee():
    from cmfabric import CrossChainCommittee
    return CrossChainCommittee(
        ["alice", "bob", "charlie", "dave", "eve"], threshold=3)

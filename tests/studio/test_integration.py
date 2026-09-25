"""
EvidenceVault — Studio Integration Tests (real consensus)

Run against a local GenLayer Studio node (docker `genlayer up`):

    cd /home/administrator/projects/evidence-vault
    gltest tests/studio/ -v --network localnet

These tests exercise the REAL consensus path: leader + validators each
fetch the evidence pages and run the LLM assessment independently, then
agree or disagree via the contract's equivalence principle.
"""
import json

from gltest import get_contract_factory
from gltest.assertions import tx_execution_succeeded

# Stable, publicly reachable pages used as evidence. The claim is written
# to match what these pages actually say so the consensus has a realistic
# chance to converge (validators judge only what they fetch).
CLAIM_TEXT = "The GenLayer documentation states that GenLayer is the adjudication layer"

SOURCES = [
    "https://docs.genlayer.com/",
    "https://www.genlayer.com/",
    "https://docs.genlayer.com/protocol/what-is-genlayer",
]


def test_full_lifecycle_with_real_consensus(default_account):
    factory = get_contract_factory("EvidenceVault")
    contract = factory.deploy(args=[2, 2, 40])
    assert contract is not None

    # 1. submit
    tx = contract.submit_claim(args=[
        "claim-1", CLAIM_TEXT, *SOURCES
    ]).transact()
    assert tx_execution_succeeded(tx), f"submit failed: {tx}"

    claim = json.loads(contract.get_claim(args=["claim-1"]).call())
    assert claim["status"] == "SUBMITTED"
    assert claim["text"] == CLAIM_TEXT

    # 2. queue
    tx = contract.request_verification(args=["claim-1"]).transact()
    assert tx_execution_succeeded(tx), f"queue failed: {tx}"
    claim = json.loads(contract.get_claim(args=["claim-1"]).call())
    assert claim["status"] == "READY_FOR_VERIFICATION"

    # 3. verify (real consensus: 3 per-source rounds + aggregation)
    tx = contract.verify_claim(args=["claim-1"]).transact()
    assert tx_execution_succeeded(tx), f"verify failed: {tx}"

    result = json.loads(contract.get_verification_result(args=["claim-1"]).call())
    assert result["verdict"] in ("SUPPORTED", "CONTRADICTED", "INCONCLUSIVE")
    assert result["reason_code"] in (
        "CORROBORATED", "CONFLICTING_EVIDENCE",
        "INSUFFICIENT_EVIDENCE", "INSUFFICIENT_CORROBORATION")
    assert len(result["sources"]) == 3
    assert result["resolved_at"] > 0

    # terminal state recorded on the claim
    claim = json.loads(contract.get_claim(args=["claim-1"]).call())
    assert claim["status"] == result["verdict"]

    # 4. re-verification must be rejected (terminal state)
    tx = contract.verify_claim(args=["claim-1"]).transact()
    assert not tx_execution_succeeded(tx), "re-verify should fail"


def test_policy_view(default_account):
    factory = get_contract_factory("EvidenceVault")
    contract = factory.deploy(args=[2, 2, 40])
    policy = json.loads(contract.get_policy().call())
    assert policy == {"min_retrieved": 2, "min_corroboration": 2,
                      "relevance_floor": 40}

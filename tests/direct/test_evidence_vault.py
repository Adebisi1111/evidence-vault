"""
EvidenceVault — Direct Mode Tests

Layers (per GenLayer testing strategy):
1. Pure storage / lifecycle tests (no nondet)
2. Mocked non-deterministic flow tests (happy paths + edge cases)
3. Consensus tests (validator agreement / disagreement via run_validator)
4. Aggregation math (mirror of the pure _aggregate function)
"""
import json
import re

import pytest


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_llm_json(relevance: int, stance: str, confidence: int = 80,
                  key_facts: str = "fact") -> str:
    return json.dumps({
        "relevance": relevance, "stance": stance,
        "confidence": confidence, "key_facts": key_facts,
    })


PAGE = ("The GenLayer Foundation announced that its testnet Bradbury "
        "processed over one million transactions in September 2026, "
        "according to the official network dashboard statistics page.")

CLAIM_TEXT = ("GenLayer's Bradbury testnet processed over one million "
              "transactions in September 2026")

URLS = ("https://example.org/stats", "https://example.org/news",
        "https://example.org/blog")


def deploy(direct_deploy, **policy):
    args = [policy.get("min_retrieved", 2),
            policy.get("min_corroboration", 2),
            policy.get("relevance_floor", 40)]
    return direct_deploy("contracts/evidence_vault.py", *args)


def submit_and_queue(contract, claim_id="claim-1", text=CLAIM_TEXT, urls=URLS):
    contract.submit_claim(claim_id, text, *urls)
    contract.request_verification(claim_id)


def mock_source(direct_vm, url, body=PAGE, status=200):
    direct_vm.mock_web(re.escape(url), {"status": status, "body": body})


def mock_sources(direct_vm, urls=URLS, stances=None, relevance=90,
                 confidence=80, bodies=None, key_facts="fact"):
    """Clear mocks, then register exactly ONE web mock and ONE llm mock per
    URL (mocks match in registration order, so per-URL specificity avoids
    override ambiguity).

    stances: per-URL stance tuple, or a single string applied to all.
    bodies:  per-URL page body tuple, or a single string for all.
    """
    direct_vm.clear_mocks()
    if stances is None:
        stances = ("SUPPORTS",) * len(urls)
    if isinstance(stances, str):
        stances = (stances,) * len(urls)
    if bodies is None:
        bodies = (PAGE,) * len(urls)
    if isinstance(bodies, str):
        bodies = (bodies,) * len(urls)
    for u, body in zip(urls, bodies):
        mock_source(direct_vm, u, body=body)
    for u, stance in zip(urls, stances):
        direct_vm.mock_llm(
            re.escape("EVIDENCE SOURCE (" + u + ")"),
            make_llm_json(relevance, stance, confidence, key_facts))


def mock_unreachable(direct_vm, urls=URLS):
    """All given URLs return 404 with empty body."""
    direct_vm.clear_mocks()
    for u in urls:
        direct_vm.mock_web(re.escape(u), {"status": 404, "body": ""})


# ---------------------------------------------------------------------------
# 1. Submission and lifecycle
# ---------------------------------------------------------------------------

class TestSubmission:
    def test_submit_claim_creates_submitted_claim(self, direct_vm, direct_deploy,
                                                  direct_alice):
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        contract.submit_claim("claim-1", CLAIM_TEXT, *URLS)

        data = json.loads(contract.get_claim("claim-1"))
        assert data["status"] == "SUBMITTED"
        assert data["claim_id"] == "claim-1"
        assert data["text"] == CLAIM_TEXT
        assert data["source_1"] == URLS[0]
        assert data["submitter"].lower() == "0x" + direct_alice.hex().lower()
        assert data["verification"]["verdict"] == ""

    def test_duplicate_claim_id_rejected(self, direct_vm, direct_deploy,
                                         direct_alice):
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        contract.submit_claim("claim-1", CLAIM_TEXT, *URLS)
        with direct_vm.expect_revert("already exists"):
            contract.submit_claim("claim-1", CLAIM_TEXT, *URLS)

    @pytest.mark.parametrize("bad", [
        ("", "text", "u1", "u2", "u3"),          # empty claim id
        ("claim-1", "", "u1", "u2", "u3"),       # empty text
        ("claim-1", "text", "", "u2", "u3"),     # empty source 1
        ("claim-1", "text", "u1", "", "u3"),     # empty source 2
        ("claim-1", "text", "u1", "u2", ""),     # empty source 3
    ])
    def test_invalid_inputs_rejected(self, direct_vm, direct_deploy,
                                     direct_alice, bad):
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        with direct_vm.expect_revert("required"):
            contract.submit_claim(*bad)

    def test_get_claim_not_found(self, direct_vm, direct_deploy):
        contract = deploy(direct_deploy)
        with direct_vm.expect_revert("not found"):
            contract.get_claim("nope")

    def test_claim_count_increments(self, direct_vm, direct_deploy, direct_alice):
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        assert contract.get_claim_count() == 0
        contract.submit_claim("claim-1", CLAIM_TEXT, *URLS)
        assert contract.get_claim_count() == 1
        contract.submit_claim("claim-2", CLAIM_TEXT, *URLS)
        assert contract.get_claim_count() == 2


# ---------------------------------------------------------------------------
# 2. Lifecycle gating and invalid transitions
# ---------------------------------------------------------------------------

class TestLifecycle:
    def test_request_verification_moves_to_ready(self, direct_vm, direct_deploy,
                                                  direct_alice):
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        contract.submit_claim("claim-1", CLAIM_TEXT, *URLS)
        contract.request_verification("claim-1")
        assert json.loads(contract.get_claim("claim-1"))["status"] == "READY_FOR_VERIFICATION"

    def test_request_verification_twice_rejected(self, direct_vm, direct_deploy,
                                                 direct_alice):
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        with direct_vm.expect_revert("only SUBMITTED"):
            contract.request_verification("claim-1")

    def test_verify_requires_ready_state(self, direct_vm, direct_deploy,
                                         direct_alice):
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        contract.submit_claim("claim-1", CLAIM_TEXT, *URLS)
        # still SUBMITTED
        with direct_vm.expect_revert("READY_FOR_VERIFICATION"):
            contract.verify_claim("claim-1")

    def test_verify_unknown_claim_rejected(self, direct_vm, direct_deploy):
        contract = deploy(direct_deploy)
        with direct_vm.expect_revert("not found"):
            contract.verify_claim("nope")

    def test_terminal_claims_cannot_transition(self, direct_vm, direct_deploy,
                                               direct_alice):
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_sources(direct_vm, stances="SUPPORTS")
        contract.verify_claim("claim-1")

        assert json.loads(contract.get_claim("claim-1"))["status"] == "SUPPORTED"
        # re-verify must fail: no transitions out of terminal states
        with direct_vm.expect_revert("READY_FOR_VERIFICATION"):
            contract.verify_claim("claim-1")
        with direct_vm.expect_revert("only SUBMITTED"):
            contract.request_verification("claim-1")

    def test_request_verification_unknown_claim(self, direct_vm, direct_deploy):
        contract = deploy(direct_deploy)
        with direct_vm.expect_revert("not found"):
            contract.request_verification("nope")


# ---------------------------------------------------------------------------
# 3. Verification flow (mocked nondet)
# ---------------------------------------------------------------------------

class TestVerificationFlow:
    def test_supporting_evidence_yields_supported(self, direct_vm, direct_deploy,
                                                  direct_alice):
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_sources(direct_vm, stances="SUPPORTS")
        verdict = contract.verify_claim("claim-1")
        assert verdict == "SUPPORTED"

        data = json.loads(contract.get_claim("claim-1"))
        assert data["status"] == "SUPPORTED"
        v = data["verification"]
        assert v["verdict"] == "SUPPORTED"
        assert v["reason_code"] == "CORROBORATED"
        assert v["retrieved_count"] == 3
        assert v["supports_count"] == 3
        assert v["contradicts_count"] == 0
        assert v["resolved_at"] > 0

    def test_contradicting_evidence_yields_contradicted(self, direct_vm,
                                                        direct_deploy,
                                                        direct_alice):
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_sources(direct_vm, stances="CONTRADICTS")
        verdict = contract.verify_claim("claim-1")
        assert verdict == "CONTRADICTED"

        v = json.loads(contract.get_claim("claim-1"))["verification"]
        assert v["verdict"] == "CONTRADICTED"
        assert v["reason_code"] == "CORROBORATED"
        assert v["contradicts_count"] == 3

    def test_conflicting_evidence_yields_inconclusive(self, direct_vm,
                                                      direct_deploy,
                                                      direct_alice):
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_sources(direct_vm, stances=("SUPPORTS", "SUPPORTS", "CONTRADICTS"))
        verdict = contract.verify_claim("claim-1")
        assert verdict == "INCONCLUSIVE"

        v = json.loads(contract.get_claim("claim-1"))["verification"]
        assert v["reason_code"] == "CONFLICTING_EVIDENCE"
        assert v["supports_count"] == 2
        assert v["contradicts_count"] == 1

    def test_insufficient_evidence_blocks_verdict(self, direct_vm, direct_deploy,
                                                  direct_alice):
        """All sources unreachable -> INCONCLUSIVE / INSUFFICIENT_EVIDENCE.
        No verdict from model priors."""
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        for u in URLS:
            direct_vm.mock_web(re.escape(u), {"status": 404, "body": ""})
        verdict = contract.verify_claim("claim-1")
        assert verdict == "INCONCLUSIVE"

        data = json.loads(contract.get_claim("claim-1"))
        v = data["verification"]
        assert v["reason_code"] == "INSUFFICIENT_EVIDENCE"
        assert v["retrieved_count"] == 0
        # unretrievable sources are recorded as transient failures, not judged
        for s in v["sources"]:
            assert s["retrieved"] is False
            assert s["status"] == "transient_failure"
            assert s["stance"] == "INSUFFICIENT"
        assert data["status"] == "INCONCLUSIVE"

    def test_single_retrieved_source_is_insufficient(self, direct_vm,
                                                     direct_deploy,
                                                     direct_alice):
        """Only 1 of 3 sources retrievable (policy min_retrieved=2):
        verdict must be INCONCLUSIVE, not SUPPORTED."""
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_source(direct_vm, URLS[0])
        direct_vm.mock_llm(re.escape("EVIDENCE SOURCE (" + URLS[0] + ")"),
                           make_llm_json(95, "SUPPORTS"))
        direct_vm.mock_web(re.escape(URLS[1]), {"status": 404, "body": ""})
        direct_vm.mock_web(re.escape(URLS[2]), {"status": 404, "body": ""})

        verdict = contract.verify_claim("claim-1")
        assert verdict == "INCONCLUSIVE"
        v = json.loads(contract.get_claim("claim-1"))["verification"]
        assert v["reason_code"] == "INSUFFICIENT_EVIDENCE"
        assert v["retrieved_count"] == 1

    def test_relevance_floor_forces_insufficient_stance(self, direct_vm,
                                                        direct_deploy,
                                                        direct_alice):
        """A source that is fetchable but irrelevant (relevance below the
        floor) must count as INSUFFICIENT, not SUPPORTS."""
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_sources(direct_vm, stances="SUPPORTS", relevance=20)
        verdict = contract.verify_claim("claim-1")
        assert verdict == "INCONCLUSIVE"

        v = json.loads(contract.get_claim("claim-1"))["verification"]
        assert v["reason_code"] == "INSUFFICIENT_CORROBORATION"
        assert v["supports_count"] == 0
        assert v["insufficient_count"] == 3

    def test_key_facts_persisted_per_source(self, direct_vm, direct_deploy,
                                            direct_alice):
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_sources(direct_vm, stances="SUPPORTS",
                     key_facts="dashboard shows 1.2M txns")
        contract.verify_claim("claim-1")

        v = json.loads(contract.get_claim("claim-1"))["verification"]
        assert len(v["sources"]) == 3
        for s in v["sources"]:
            assert s["url"] in URLS
            assert s["stance"] == "SUPPORTS"
            assert s["retrieved"] is True
            assert "dashboard" in s["key_facts"]


# ---------------------------------------------------------------------------
# 4. Consensus: validator agreement and disagreement
# ---------------------------------------------------------------------------

class TestConsensus:
    def test_validator_agrees_on_matching_decision_fields(self, direct_vm,
                                                          direct_deploy,
                                                          direct_alice):
        """Validator re-runs the leader flow and agrees when decision
        fields (retrieved, stance) match."""
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_sources(direct_vm, stances="SUPPORTS")
        contract.verify_claim("claim-1")  # leader run captures validators

        # Same mocks -> validator reproduces the same decisions -> agree
        assert direct_vm.run_validator(index=0) is True
        assert direct_vm.run_validator(index=1) is True
        assert direct_vm.run_validator(index=2) is True

    def test_validator_disagrees_on_stance_change(self, direct_vm, direct_deploy,
                                                  direct_alice):
        """A dissenting validator (sees different LLM output) must reject
        the leader's assessment for that source."""
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_sources(direct_vm, stances="SUPPORTS")
        contract.verify_claim("claim-1")

        # Validator sees a contradicting stance for source 1
        mock_sources(direct_vm, stances=("CONTRADICTS", "SUPPORTS", "SUPPORTS"))
        assert direct_vm.run_validator(index=0) is False  # disagree

    def test_validator_disagrees_on_retrieved_change(self, direct_vm,
                                                     direct_deploy,
                                                     direct_alice):
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_sources(direct_vm, stances="SUPPORTS")
        contract.verify_claim("claim-1")

        # Validator cannot fetch source 2 at all (register 404 as the ONLY
        # mock for that URL — mocks match in registration order)
        direct_vm.clear_mocks()
        mock_source(direct_vm, URLS[0])
        direct_vm.mock_web(re.escape(URLS[1]), {"status": 404, "body": ""})
        mock_source(direct_vm, URLS[2])
        for u in (URLS[0], URLS[2]):
            direct_vm.mock_llm(re.escape("EVIDENCE SOURCE (" + u + ")"),
                               make_llm_json(90, "SUPPORTS"))
        assert direct_vm.run_validator(index=1) is False  # disagree

    def test_validator_agrees_when_both_fail_transiently(self, direct_vm,
                                                         direct_deploy,
                                                         direct_alice):
        """Leader and validator both see the source fail to render ->
        both return retrieved=False -> agreement (no leader rotation)."""
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_unreachable(direct_vm)
        contract.verify_claim("claim-1")

        assert direct_vm.run_validator(index=0) is True
        assert direct_vm.run_validator(index=1) is True
        assert direct_vm.run_validator(index=2) is True

    def test_validator_disagrees_when_leader_llm_output_malformed(self,
                                                                  direct_vm,
                                                                  direct_deploy,
                                                                  direct_alice):
        """Leader hit valid JSON; validator re-runs and hits persistent LLM
        garbage -> validator errors -> disagree (forces leader rotation)."""
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_sources(direct_vm, stances="SUPPORTS")
        contract.verify_claim("claim-1")

        direct_vm.clear_mocks()
        for u in URLS:
            mock_source(direct_vm, u)
        direct_vm.mock_llm(re.escape("EVIDENCE SOURCE (" + URLS[0] + ")"),
                           "not json at all")
        # Leader result was a Return; validator re-runs and errors -> False
        assert direct_vm.run_validator(index=0) is False

    def test_malformed_llm_output_retries_then_fails_cleanly(self, direct_vm,
                                                             direct_deploy,
                                                             direct_alice):
        """If the LLM returns garbage for all retries, the source round
        raises. On a real network the transaction is atomic: nothing is
        written and the claim stays READY_FOR_VERIFICATION (retryable).
        Direct mode applies writes eagerly, so emulate the rollback with a
        snapshot taken before verify_claim()."""
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_sources(direct_vm, stances="SUPPORTS")
        direct_vm.clear_mocks()
        for u in URLS:
            mock_source(direct_vm, u)
        direct_vm.mock_llm(re.escape("EVIDENCE SOURCE (" + URLS[0] + ")"),
                           "garbage not json")
        direct_vm.mock_llm(re.escape("EVIDENCE SOURCE (" + URLS[1] + ")"),
                           make_llm_json(90, "SUPPORTS"))
        direct_vm.mock_llm(re.escape("EVIDENCE SOURCE (" + URLS[2] + ")"),
                           make_llm_json(90, "SUPPORTS"))

        snap = direct_vm.snapshot()
        with direct_vm.expect_revert("LLM"):
            contract.verify_claim("claim-1")

        # Emulated atomic rollback: claim still READY_FOR_VERIFICATION
        direct_vm.revert(snap)
        data = json.loads(contract.get_claim("claim-1"))
        assert data["status"] == "READY_FOR_VERIFICATION"
        assert data["verification"]["verdict"] == ""


# ---------------------------------------------------------------------------
# 5. Aggregation math (mirror of the pure on-chain function)
# ---------------------------------------------------------------------------

def aggregate_mirror(retrieved, supports, contradicts, min_ret=2, min_cor=2):
    if retrieved < min_ret:
        return ("INCONCLUSIVE", "INSUFFICIENT_EVIDENCE")
    if supports >= min_cor and contradicts == 0:
        return ("SUPPORTED", "CORROBORATED")
    if contradicts >= min_cor and supports == 0:
        return ("CONTRADICTED", "CORROBORATED")
    if supports >= 1 and contradicts >= 1:
        return ("INCONCLUSIVE", "CONFLICTING_EVIDENCE")
    return ("INCONCLUSIVE", "INSUFFICIENT_CORROBORATION")


class TestAggregation:
    @pytest.mark.parametrize("r,s,c,expected_verdict,expected_reason", [
        # insufficient retrieval
        (0, 0, 0, "INCONCLUSIVE", "INSUFFICIENT_EVIDENCE"),
        (1, 1, 0, "INCONCLUSIVE", "INSUFFICIENT_EVIDENCE"),
        # corroboration
        (2, 2, 0, "SUPPORTED", "CORROBORATED"),
        (3, 3, 0, "SUPPORTED", "CORROBORATED"),
        (3, 2, 0, "SUPPORTED", "CORROBORATED"),
        (2, 0, 2, "CONTRADICTED", "CORROBORATED"),
        (3, 0, 3, "CONTRADICTED", "CORROBORATED"),
        # conflict
        (3, 2, 1, "INCONCLUSIVE", "CONFLICTING_EVIDENCE"),
        (3, 1, 2, "INCONCLUSIVE", "CONFLICTING_EVIDENCE"),
        (2, 1, 1, "INCONCLUSIVE", "CONFLICTING_EVIDENCE"),
        # insufficient corroboration
        (3, 1, 0, "INCONCLUSIVE", "INSUFFICIENT_CORROBORATION"),
        (2, 1, 0, "INCONCLUSIVE", "INSUFFICIENT_CORROBORATION"),
        (3, 0, 1, "INCONCLUSIVE", "INSUFFICIENT_CORROBORATION"),
    ])
    def test_aggregation_matrix(self, r, s, c, expected_verdict, expected_reason):
        assert aggregate_mirror(r, s, c) == (expected_verdict, expected_reason)

    def test_mirror_matches_contract_behavior(self, direct_vm, direct_deploy,
                                              direct_alice):
        """The mirror function must match what the contract actually stores
        for a conflicting-evidence scenario."""
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_sources(direct_vm, stances=("SUPPORTS", "SUPPORTS", "CONTRADICTS"))
        contract.verify_claim("claim-1")

        v = json.loads(contract.get_claim("claim-1"))["verification"]
        expected = aggregate_mirror(3, 2, 1)
        assert (v["verdict"], v["reason_code"]) == expected

    def test_strict_policy_three_corroborating_sources_required(
            self, direct_vm, direct_deploy, direct_alice):
        """Deploy-time policy: min_corroboration=3. Two supporting sources
        are no longer enough -> INCONCLUSIVE."""
        contract = deploy(direct_deploy, min_retrieved=3, min_corroboration=3)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_sources(direct_vm, stances=("SUPPORTS", "SUPPORTS", "INSUFFICIENT"))
        contract.verify_claim("claim-1")

        v = json.loads(contract.get_claim("claim-1"))["verification"]
        assert v["verdict"] == "INCONCLUSIVE"
        assert v["reason_code"] == "INSUFFICIENT_CORROBORATION"


# ---------------------------------------------------------------------------
# 6. State persistence and reusability
# ---------------------------------------------------------------------------

class TestPersistence:
    def test_multiple_claims_independent(self, direct_vm, direct_deploy,
                                         direct_alice, direct_bob):
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        contract.submit_claim("claim-1", CLAIM_TEXT, *URLS)
        direct_vm.sender = direct_bob
        contract.submit_claim("claim-2", "A different claim", *URLS)

        d1 = json.loads(contract.get_claim("claim-1"))
        d2 = json.loads(contract.get_claim("claim-2"))
        assert d1["submitter"].lower() == "0x" + direct_alice.hex().lower()
        assert d2["submitter"].lower() == "0x" + direct_bob.hex().lower()
        assert d1["text"] != d2["text"]

    def test_verified_claim_state_persists_across_reads(self, direct_vm,
                                                        direct_deploy,
                                                        direct_alice):
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_sources(direct_vm, stances="SUPPORTS")
        contract.verify_claim("claim-1")

        for _ in range(3):
            data = json.loads(contract.get_claim("claim-1"))
            assert data["status"] == "SUPPORTED"
            assert data["verification"]["verdict"] == "SUPPORTED"

    def test_snapshot_revert_restores_pre_verify_state(self, direct_vm,
                                                       direct_deploy,
                                                       direct_alice):
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_sources(direct_vm, stances="SUPPORTS")

        snap = direct_vm.snapshot()
        contract.verify_claim("claim-1")
        assert json.loads(contract.get_claim("claim-1"))["status"] == "SUPPORTED"

        direct_vm.revert(snap)
        data = json.loads(contract.get_claim("claim-1"))
        assert data["status"] == "READY_FOR_VERIFICATION"
        assert data["verification"]["verdict"] == ""


# ---------------------------------------------------------------------------
# 7. Deploy-time policy validation
# ---------------------------------------------------------------------------

class TestPolicyValidation:
    @pytest.mark.parametrize("args", [
        [0, 2, 40],      # min_retrieved too low
        [4, 2, 40],      # min_retrieved too high
        [2, 0, 40],      # min_corroboration too low
        [2, 4, 40],      # min_corroboration too high
        [2, 2, 101],     # relevance_floor too high
        [2, 2, -1],      # relevance_floor negative
        [1, 2, 40],      # min_corroboration > min_retrieved
    ])
    def test_invalid_policy_rejected(self, direct_vm, direct_deploy, args):
        with direct_vm.expect_revert(""):
            direct_deploy("contracts/evidence_vault.py", *args)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])

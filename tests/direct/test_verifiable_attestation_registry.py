"""
Verifiable Attestation Registry — Direct Mode Tests

Tests the core contract logic in GenLayer's direct (in-memory) mode.
No network, no Docker, no LLM calls — uses mock_llm and mock_web cheatcodes.

Covers:
1. Submission and lifecycle
2. Lifecycle gating and invalid transitions
3. Verification flow (mocked non-deterministic extraction)
4. Consensus: validator agreement/disagreement
5. Edge cases and error handling
"""

import json
import re

import pytest


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_llm_extraction(has_position=True, position="SUPPORTS", 
                         key_facts="source confirms the claim",
                         confidence=80) -> str:
    """Return a JSON string that gl.exec_prompt would return."""
    return json.dumps({
        "has_position": has_position,
        "position": position,
        "key_facts": key_facts,
        "confidence": confidence,
    })


CLAIM_TEXT = "The GenLayer Foundation processed over one million transactions in September 2026"
SOURCE_URL = "https://example.org/genlayer-stats"


def deploy(direct_deploy, **policy):
    """Deploy the registry with optional policy overrides."""
    min_evidence_length = policy.get("min_evidence_length", 50)
    verification_policy = policy.get("verification_policy", "balanced")
    return direct_deploy(
        "contracts/verifiable_attestation_registry.py",
        min_evidence_length,
        verification_policy,
    )


def submit_and_queue(contract, claim_id="claim-1", text=CLAIM_TEXT, 
                     source_url=SOURCE_URL):
    """Submit a claim and queue it for verification."""
    contract.submit_claim(claim_id, text, source_url)
    contract.request_verification(claim_id)


def mock_source(direct_vm, url, body="Source content here", status=200):
    """Mock a web fetch for a URL."""
    direct_vm.mock_web(re.escape(url), {"status": status, "body": body})


def mock_extraction(direct_vm, url, **extraction_kwargs):
    """Mock the LLM extraction result for a URL."""
    defaults = {
        "has_position": True,
        "position": "SUPPORTS",
        "key_facts": "source confirms the claim",
        "confidence": 80,
    }
    defaults.update(extraction_kwargs)
    prompt_pattern = re.escape("SOURCE (" + url + ")")
    direct_vm.mock_llm(prompt_pattern, make_llm_extraction(**extraction_kwargs))


def mock_unreachable(direct_vm, url):
    """Mock a URL that returns 404 with empty body."""
    direct_vm.mock_web(re.escape(url), {"status": 404, "body": ""})


# ---------------------------------------------------------------------------
# 1. Submission and lifecycle
# ---------------------------------------------------------------------------

class TestSubmission:
    def test_submit_claim_creates_submitted_claim(self, direct_vm, direct_deploy,
                                                   direct_alice):
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        contract.submit_claim("claim-1", CLAIM_TEXT, SOURCE_URL)

        data = json.loads(contract.get_claim("claim-1"))
        assert data["status"] == "SUBMITTED"
        assert data["claim_id"] == "claim-1"
        assert data["text"] == CLAIM_TEXT
        assert data["source_url"] == SOURCE_URL
        assert data["submitter"].lower() == "0x" + direct_alice.hex().lower()
        assert data["attestation"]["verdict"] == ""

    def test_duplicate_claim_id_rejected(self, direct_vm, direct_deploy,
                                          direct_alice):
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        contract.submit_claim("claim-1", CLAIM_TEXT, SOURCE_URL)
        with direct_vm.expect_revert("already exists"):
            contract.submit_claim("claim-1", CLAIM_TEXT, SOURCE_URL)

    @pytest.mark.parametrize("bad", [
        ("", "text", "url"),            # empty claim_id
        ("claim-1", "", "url"),         # empty text
        ("claim-1", "text", ""),        # empty source_url
        ("claim-1", "text", "ftp://bad"),  # invalid scheme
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

    def test_get_attestation_not_found(self, direct_vm, direct_deploy):
        contract = deploy(direct_deploy)
        with direct_vm.expect_revert("not found"):
            contract.get_attestation("nope")

    def test_get_attestation_not_yet_verified(self, direct_vm, direct_deploy,
                                               direct_alice):
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        contract.submit_claim("claim-1", CLAIM_TEXT, SOURCE_URL)
        # Submitted but not yet verified
        with direct_vm.expect_revert("no attestation yet"):
            contract.get_attestation("claim-1")

    def test_claim_count_increments(self, direct_vm, direct_deploy, direct_alice):
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        assert contract.get_claim_count() == 0
        contract.submit_claim("claim-1", CLAIM_TEXT, SOURCE_URL)
        assert contract.get_claim_count() == 1
        contract.submit_claim("claim-2", CLAIM_TEXT, SOURCE_URL)
        assert contract.get_claim_count() == 2

    def test_get_policy_returns_deploy_params(self, direct_vm, direct_deploy):
        contract = deploy(direct_deploy, min_evidence_length=100,
                          verification_policy="conservative")
        policy = json.loads(contract.get_policy())
        assert policy["min_evidence_length"] == 100
        assert policy["verification_policy"] == "conservative"
        assert policy["confidence_threshold"] == 70  # conservative threshold

    def test_list_claims_returns_newest_first(self, direct_vm, direct_deploy,
                                                direct_alice):
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        contract.submit_claim("claim-1", CLAIM_TEXT, SOURCE_URL)
        contract.submit_claim("claim-2", CLAIM_TEXT, SOURCE_URL)
        claims = json.loads(contract.list_claims())
        assert len(claims) == 2
        assert claims[0]["claim_id"] == "claim-2"
        assert claims[1]["claim_id"] == "claim-1"


# ---------------------------------------------------------------------------
# 2. Lifecycle gating and invalid transitions
# ---------------------------------------------------------------------------

class TestLifecycle:
    def test_request_verification_moves_to_ready(self, direct_vm, direct_deploy,
                                                  direct_alice):
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        contract.submit_claim("claim-1", CLAIM_TEXT, SOURCE_URL)
        contract.request_verification("claim-1")
        assert json.loads(contract.get_claim("claim-1"))["status"] == \
            "READY_FOR_VERIFICATION"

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
        contract.submit_claim("claim-1", CLAIM_TEXT, SOURCE_URL)
        # Still SUBMITTED, not ready
        with direct_vm.expect_revert("verification requires READY"):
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
        mock_source(direct_vm, SOURCE_URL)
        mock_extraction(direct_vm, SOURCE_URL, position="SUPPORTS")
        contract.verify_claim("claim-1")

        assert json.loads(contract.get_claim("claim-1"))["status"] == "VERIFIED"
        # Re-verify must fail
        with direct_vm.expect_revert("verification requires READY"):
            contract.verify_claim("claim-1")
        with direct_vm.expect_revert("only SUBMITTED"):
            contract.request_verification("claim-1")

    def test_request_verification_unknown_claim(self, direct_vm, direct_deploy):
        contract = deploy(direct_deploy)
        with direct_vm.expect_revert("not found"):
            contract.request_verification("nope")


# ---------------------------------------------------------------------------
# 3. Verification flow (mocked non-deterministic extraction)
# ---------------------------------------------------------------------------

class TestVerificationFlow:
    def test_supporting_evidence_yields_verified(self, direct_vm, direct_deploy,
                                                 direct_alice):
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_source(direct_vm, SOURCE_URL)
        mock_extraction(direct_vm, SOURCE_URL, position="SUPPORTS",
                        confidence=80)
        verdict = contract.verify_claim("claim-1")
        assert verdict == "VERIFIED"

        data = json.loads(contract.get_claim("claim-1"))
        assert data["status"] == "VERIFIED"
        att = data["attestation"]
        assert att["verdict"] == "VERIFIED"
        assert att["reason_code"] == "CORROBORATED"
        assert att["extraction"]["position"] == "SUPPORTS"

    def test_contradicting_evidence_yields_rejected(self, direct_vm, direct_deploy,
                                                    direct_alice):
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_source(direct_vm, SOURCE_URL)
        mock_extraction(direct_vm, SOURCE_URL, position="CONTRADICTS",
                        confidence=80)
        verdict = contract.verify_claim("claim-1")
        assert verdict == "REJECTED"

        att = json.loads(contract.get_claim("claim-1"))["attestation"]
        assert att["verdict"] == "REJECTED"
        assert att["reason_code"] == "CORROBORATED"
        assert att["extraction"]["position"] == "CONTRADICTS"

    def test_no_position_yields_inconclusive(self, direct_vm, direct_deploy,
                                              direct_alice):
        """Source is relevant but doesn't take a position on the claim."""
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_source(direct_vm, SOURCE_URL)
        mock_extraction(direct_vm, SOURCE_URL, has_position=False,
                        position="NO_POSITION")
        verdict = contract.verify_claim("claim-1")
        assert verdict == "INCONCLUSIVE"

        att = json.loads(contract.get_claim("claim-1"))["attestation"]
        assert att["verdict"] == "INCONCLUSIVE"
        assert att["reason_code"] == "INSUFFICIENT_EVIDENCE"

    def test_low_confidence_yields_inconclusive(self, direct_vm, direct_deploy,
                                                 direct_alice):
        """Source has a position but below confidence threshold."""
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_source(direct_vm, SOURCE_URL)
        mock_extraction(direct_vm, SOURCE_URL, position="SUPPORTS",
                        confidence=30)  # below balanced threshold of 40
        verdict = contract.verify_claim("claim-1")
        assert verdict == "INCONCLUSIVE"

        att = json.loads(contract.get_claim("claim-1"))["attestation"]
        assert att["verdict"] == "INCONCLUSIVE"
        assert att["reason_code"] == "INSUFFICIENT_EVIDENCE"

    def test_conservative_policy_requires_higher_confidence(
            self, direct_vm, direct_deploy, direct_alice):
        """Conservative policy requires confidence >= 70."""
        contract = deploy(direct_deploy, verification_policy="conservative")
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_source(direct_vm, SOURCE_URL)
        mock_extraction(direct_vm, SOURCE_URL, position="SUPPORTS",
                        confidence=60)  # below 70
        verdict = contract.verify_claim("claim-1")
        assert verdict == "INCONCLUSIVE"

        # Same extraction with confidence 75 should pass
        contract2 = deploy(direct_deploy, verification_policy="conservative")
        direct_vm.sender = direct_alice
        submit_and_queue(contract2)
        mock_source(direct_vm, SOURCE_URL)
        mock_extraction(direct_vm, SOURCE_URL, position="SUPPORTS",
                        confidence=75)
        verdict2 = contract2.verify_claim("claim-1")
        assert verdict2 == "VERIFIED"

    def test_cannot_determine_yields_inconclusive(self, direct_vm, direct_deploy,
                                                   direct_alice):
        """Source can't determine position from content."""
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_source(direct_vm, SOURCE_URL)
        mock_extraction(direct_vm, SOURCE_URL, position="CANNOT_DETERMINE",
                        has_position=True)
        verdict = contract.verify_claim("claim-1")
        assert verdict == "INCONCLUSIVE"

    def test_unreachable_source_yields_inconclusive(self, direct_vm, direct_deploy,
                                                     direct_alice):
        """Source returns 404 — no verdict from model priors."""
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_unreachable(direct_vm, SOURCE_URL)
        verdict = contract.verify_claim("claim-1")
        assert verdict == "INCONCLUSIVE"

        att = json.loads(contract.get_claim("claim-1"))["attestation"]
        assert att["extraction"]["has_position"] is False
        assert att["extraction"]["position"] == "CANNOT_DETERMINE"

    def test_malformed_llm_output_yields_inconclusive(self, direct_vm,
                                                       direct_deploy,
                                                       direct_alice):
        """LLM returns garbage — extraction fails cleanly."""
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_source(direct_vm, SOURCE_URL)
        # Mock LLM returning invalid JSON
        direct_vm.mock_llm(re.escape("SOURCE (" + SOURCE_URL + ")"),
                           "this is not json at all")
        verdict = contract.verify_claim("claim-1")
        assert verdict == "INCONCLUSIVE"

    def test_extraction_persisted_in_attestation(self, direct_vm, direct_deploy,
                                                  direct_alice):
        """Full extraction details are stored in the attestation."""
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_source(direct_vm, SOURCE_URL)
        mock_extraction(direct_vm, SOURCE_URL, position="SUPPORTS",
                        key_facts="dashboard shows 1.2M transactions",
                        confidence=90)
        contract.verify_claim("claim-1")

        att = json.loads(contract.get_claim("claim-1"))["attestation"]
        assert att["extraction"]["url"] == SOURCE_URL
        assert att["extraction"]["has_position"] is True
        assert att["extraction"]["position"] == "SUPPORTS"
        assert "dashboard" in att["extraction"]["key_facts"]
        assert att["extraction"]["confidence"] == 90

    def test_attestation_verified_at_set(self, direct_vm, direct_deploy,
                                          direct_alice):
        """verified_at is set when verification completes."""
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        before = contract._now()
        mock_source(direct_vm, SOURCE_URL)
        mock_extraction(direct_vm, SOURCE_URL)
        contract.verify_claim("claim-1")
        att = json.loads(contract.get_claim("claim-1"))["attestation"]
        assert att["verified_at"] >= before


# ---------------------------------------------------------------------------
# 4. Consensus: validator agreement and disagreement
# ---------------------------------------------------------------------------

class TestConsensus:
    def test_validator_agrees_on_matching_extraction(self, direct_vm,
                                                      direct_deploy,
                                                      direct_alice):
        """Validator re-runs extraction and agrees when results match."""
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_source(direct_vm, SOURCE_URL)
        mock_extraction(direct_vm, SOURCE_URL, position="SUPPORTS")
        contract.verify_claim("claim-1")  # leader run

        # Same mocks -> validator reproduces same extraction -> agree
        assert direct_vm.run_validator(index=0) is True
        assert direct_vm.run_validator(index=1) is True

    def test_validator_agrees_on_unreachable_source(self, direct_vm,
                                                     direct_deploy,
                                                     direct_alice):
        """Both leader and validator see 404 -> agree on failure."""
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_unreachable(direct_vm, SOURCE_URL)
        contract.verify_claim("claim-1")

        assert direct_vm.run_validator(index=0) is True
        assert direct_vm.run_validator(index=1) is True

    def test_validator_disagrees_on_position_change(self, direct_vm,
                                                     direct_deploy,
                                                     direct_alice):
        """Validator sees different position than leader -> disagree."""
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_source(direct_vm, SOURCE_URL)
        mock_extraction(direct_vm, SOURCE_URL, position="SUPPORTS")
        contract.verify_claim("claim-1")

        # Validator sees CONTRADICTS instead
        direct_vm.clear_mocks()
        mock_source(direct_vm, SOURCE_URL)
        mock_extraction(direct_vm, SOURCE_URL, position="CONTRADICTS")
        assert direct_vm.run_validator(index=0) is False

    def test_validator_disagrees_on_has_position_change(self, direct_vm,
                                                         direct_deploy,
                                                         direct_alice):
        """Leader says has_position=True, validator says False -> disagree."""
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_source(direct_vm, SOURCE_URL)
        mock_extraction(direct_vm, SOURCE_URL, has_position=True)
        contract.verify_claim("claim-1")

        direct_vm.clear_mocks()
        mock_source(direct_vm, SOURCE_URL)
        mock_extraction(direct_vm, SOURCE_URL, has_position=False,
                        position="CANNOT_DETERMINE")
        assert direct_vm.run_validator(index=0) is False

    def test_validator_disagrees_on_malformed_llm(self, direct_vm,
                                                    direct_deploy,
                                                    direct_alice):
        """Leader got valid JSON; validator hits LLM garbage -> disagree."""
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_source(direct_vm, SOURCE_URL)
        mock_extraction(direct_vm, SOURCE_URL, position="SUPPORTS")
        contract.verify_claim("claim-1")

        direct_vm.clear_mocks()
        mock_source(direct_vm, SOURCE_URL)
        direct_vm.mock_llm(re.escape("SOURCE (" + SOURCE_URL + ")"),
                           "not json")
        assert direct_vm.run_validator(index=0) is False


# ---------------------------------------------------------------------------
# 5. Edge cases and policy enforcement
# ---------------------------------------------------------------------------

class TestEdgeCases:
    def test_claim_text_truncated_in_attestation(self, direct_vm, direct_deploy,
                                                  direct_alice):
        """Long claim text is truncated in attestation storage."""
        long_text = "A" * 2000
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        contract.submit_claim("claim-1", long_text, SOURCE_URL)
        submit_and_queue(contract)
        mock_source(direct_vm, SOURCE_URL)
        mock_extraction(direct_vm, SOURCE_URL)
        contract.verify_claim("claim-1")

        att = json.loads(contract.get_claim("claim-1"))["attestation"]
        # Claim text should be stored but extraction.claim_text may be
        # the original (depends on implementation)
        assert len(att["claim_text"]) <= 1000

    def test_calldata_access_pattern_on_result(self, direct_vm, direct_deploy,
                                                direct_alice):
        """Verify that the contract accesses the result correctly.

        This tests the run_nondet_unsafe result access pattern.
        In direct mode, gl.eq_principle_strict_eq returns a JSON string
        that the contract parses with json.loads.
        """
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        mock_source(direct_vm, SOURCE_URL)
        mock_extraction(direct_vm, SOURCE_URL, position="SUPPORTS")
        # If this doesn't throw, the contract accessed the result correctly
        contract.verify_claim("claim-1")
        assert json.loads(contract.get_claim("claim-1"))["status"] == "VERIFIED"

    def test_min_evidence_length_enforced(self, direct_vm, direct_deploy,
                                          direct_alice):
        """Short content (below min_evidence_length) is treated as unreachable."""
        contract = deploy(direct_deploy, min_evidence_length=500)
        direct_vm.sender = direct_alice
        submit_and_queue(contract)
        # Mock a very short page
        direct_vm.mock_web(re.escape(SOURCE_URL),
                           {"status": 200, "body": "short"})
        verdict = contract.verify_claim("claim-1")
        assert verdict == "INCONCLUSIVE"

    def test_very_long_source_url_handled(self, direct_vm, direct_deploy,
                                           direct_alice):
        """Very long URLs are handled without crashing."""
        long_url = "https://example.org/" + "a" * 500
        contract = deploy(direct_deploy)
        direct_vm.sender = direct_alice
        contract.submit_claim("claim-1", CLAIM_TEXT, long_url)
        contract.request_verification("claim-1")
        # Should not crash
        mock_source(direct_vm, long_url)
        mock_extraction(direct_vm, long_url)
        verdict = contract.verify_claim("claim-1")
        assert verdict in ("VERIFIED", "REJECTED", "INCONCLUSIVE")


# ---------------------------------------------------------------------------
# 6. Contract identity and introspection
# ---------------------------------------------------------------------------

class TestIntrospection:
    def test_contract_name_in_source(self, direct_deploy):
        """The contract class should be VerifiableAttestationRegistry."""
        # Read the source to verify the class name
        with open("contracts/verifiable_attestation_registry.py") as f:
            source = f.read()
        assert "VerifiableAttestationRegistry" in source
        assert "class VerifiableAttestationRegistry" in source

    def test_has_required_methods(self, direct_deploy):
        """Contract should have all required public methods."""
        contract = direct_deploy("contracts/verifiable_attestation_registry.py")
        assert hasattr(contract, "submit_claim")
        assert hasattr(contract, "request_verification")
        assert hasattr(contract, "verify_claim")
        assert hasattr(contract, "get_claim")
        assert hasattr(contract, "get_attestation")
        assert hasattr(contract, "get_claim_count")
        assert hasattr(contract, "list_claims")
        assert hasattr(contract, "get_policy")

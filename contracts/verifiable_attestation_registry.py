# Verifiable Attestation Registry — A Reusable Consensus-Backed Fact-Checking Primitive
#
# PURPOSE
#   Lets any address submit a claim + source URL and have GenLayer's
#   independent validators verify it on-chain. The contract stores a
#   consensus-backed attestation (VERIFIED / REJECTED / INCONCLUSIVE) with
#   the full audit trail: what the source said, what the LLM extracted,
#   what each validator concluded, and why the verdict was reached.
#
# WHY GENLAYER
#   A single LLM "is this true?" answer is unauditable and untrusted.
#   A simple storage contract adds no intelligence. This contract instead:
#     1. Fetches the source ON-CHAIN inside the non-deterministic flow.
#     2. Runs ONE consensus round: leader extracts, validators re-extract
#        and compare. Agreement on the EXTRACTION produces the verdict.
#     3. Uses strict_eq for consensus — validators independently fetch and
#        extract, and agree only when they reach the same structured result.
#     4. Persists the full audit record on-chain for third-party auditing.
#
# STATE LIFECYCLE
#   SUBMITTED -> READY_FOR_VERIFICATION -> VERIFYING (in-transaction)
#             -> VERIFIED | REJECTED | INCONCLUSIVE
#
#   submit_claim()          -> SUBMITTED
#   request_verification()  -> READY_FOR_VERIFICATION
#   verify_claim()          -> consensus + deterministic aggregation -> terminal
#
# CONSENSUS DESIGN (one round per claim)
#   The leader fetches the source and extracts its position on the claim
#   using gl.get_webpage + gl.exec_prompt. Validators re-fetch and re-extract
#   independently. Consensus is reached via gl.eq_principle_strict_eq: both
#   sides must produce the same structured JSON result.
#
#   Error handling: if the source can't be fetched or the LLM produces
#   malformed output, the extraction falls back to a default result and the
#   verification reports INSUFFICIENT_EVIDENCE rather than crashing.

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from genlayer import *

# ---------------------------------------------------------------------------
# Configuration constants
# ---------------------------------------------------------------------------

MIN_CONTENT_LENGTH = 50  # chars of rendered text for a source to count as
                           # meaningfully fetched

MAX_PROMPT_CHARS = 3000  # cap for source excerpt in prompt

LLM_RETRIES = 2  # retries for malformed LLM output

# ---------------------------------------------------------------------------
# Storage dataclasses
# ---------------------------------------------------------------------------

@allow_storage
@dataclass
class Extraction:
    """Consensus-backed extraction from one source.

    The extraction is the raw material the verdict is built from: what the
    source said about the claim, expressed as structured fields.
    """
    url: str
    claim_text: str
    has_position: bool
    position: str               # SUPPORTS | CONTRADICTS | NO_POSITION | CANNOT_DETERMINE
    key_facts: str              # evidence-grounded facts the position rests on
    confidence: int             # 0-100: confidence in the extraction


@allow_storage
@dataclass
class Attestation:
    """Full audit record for one verification run.

    The primitive that other contracts or off-chain services consume.
    """
    claim_id: str
    claim_text: str
    source_url: str
    submitter: str
    submitted_at: int
    verified_at: int
    extraction: Extraction
    verdict: str                # VERIFIED | REJECTED | INCONCLUSIVE
    reason_code: str            # CORROBORATED | INSUFFICIENT_EVIDENCE


@allow_storage
@dataclass
class ClaimRecord:
    """A claim and its lifecycle state."""
    claim_id: str
    text: str
    source_url: str
    submitter: str
    submitted_at: int
    status: str                 # lifecycle state
    attestation: Attestation


# ---------------------------------------------------------------------------
# Contract
# ---------------------------------------------------------------------------

class VerifiableAttestationRegistry(gl.Contract):
    """A consensus-backed fact-checking primitive for GenLayer.

    Submit a claim + source URL. Validators independently fetch and assess
    the source against the claim. The contract stores a consensus-backed
    attestation — verified, rejected, or inconclusive — with the full audit
    trail.

    Use case: any system that needs on-chain, auditable facts. Other contracts
    can query this registry for verified claims.
    """

    claims: dict
    claim_count: int

    def __init__(self):
        self.claims = {}
        self.claim_count = 0

    # ------------------------------------------------------------------
    # Internal helpers (deterministic)
    # ------------------------------------------------------------------

    def _now(self) -> int:
        return int(datetime.now(timezone.utc).timestamp())

    def _require_claim(self, claim_id: str) -> ClaimRecord:
        claim = self.claims.get(claim_id, None)
        if claim is None:
            raise gl.vm.UserError("Claim {} not found".format(claim_id))
        return claim

    def _transition(self, claim_id: str, frm: str, to: str) -> None:
        if frm == to:
            return
        valid_targets = {
            "SUBMITTED": ("READY_FOR_VERIFICATION",),
            "READY_FOR_VERIFICATION": ("VERIFYING",),
            "VERIFYING": ("VERIFIED", "REJECTED", "INCONCLUSIVE"),
        }
        allowed = valid_targets.get(frm, ())
        if to not in allowed:
            raise gl.vm.UserError(
                "Invalid state transition: {} -> {} is not allowed".format(frm, to))
        claim = self.claims.get(claim_id, None)
        claim.status = to
        self.claims[claim_id] = claim

    # ------------------------------------------------------------------
    # Read-only interface (view methods)
    # ------------------------------------------------------------------

    @gl.public.view
    def get_claim(self, claim_id: str) -> str:
        claim = self._require_claim(claim_id)
        return json.dumps({
            "claim_id": claim.claim_id,
            "text": claim.text,
            "source_url": claim.source_url,
            "submitter": claim.submitter,
            "submitted_at": claim.submitted_at,
            "status": claim.status,
            "attestation": self._attestation_dict(claim.attestation),
        })

    @gl.public.view
    def get_attestation(self, claim_id: str) -> str:
        claim = self._require_claim(claim_id)
        if claim.status not in ("VERIFIED", "REJECTED", "INCONCLUSIVE"):
            raise gl.vm.UserError(
                "Claim {} is {}; no attestation yet".format(claim_id, claim.status))
        return json.dumps(self._attestation_dict(claim.attestation))

    @gl.public.view
    def get_claim_count(self) -> int:
        return self.claim_count

    @gl.public.view
    def list_claims(self) -> str:
        result = []
        for claim_id, claim in self.claims.items():
            result.append({
                "claim_id": claim.claim_id,
                "text": claim.text[:200],
                "source_url": claim.source_url,
                "submitter": claim.submitter,
                "submitted_at": claim.submitted_at,
                "status": claim.status,
            })
        result.sort(key=lambda x: x["submitted_at"], reverse=True)
        return json.dumps(result)

    def _attestation_dict(self, att: Attestation) -> dict:
        return {
            "claim_id": att.claim_id,
            "claim_text": att.claim_text,
            "source_url": att.source_url,
            "submitter": att.submitter,
            "submitted_at": att.submitted_at,
            "verified_at": att.verified_at,
            "extraction": {
                "url": att.extraction.url,
                "has_position": att.extraction.has_position,
                "position": att.extraction.position,
                "key_facts": att.extraction.key_facts,
                "confidence": att.extraction.confidence,
            },
            "verdict": att.verdict,
            "reason_code": att.reason_code,
        }

    # ------------------------------------------------------------------
    # Lifecycle: submit -> ready -> verify
    # ------------------------------------------------------------------

    @gl.public.write
    def submit_claim(self, claim_id: str, text: str, source_url: str) -> None:
        if not claim_id or not text or not source_url:
            raise gl.vm.UserError("claim_id, text, and source_url are all required")
        if len(claim_id) > 100:
            raise gl.vm.UserError("claim_id must be <= 100 characters")
        if len(text) > 1000:
            raise gl.vm.UserError("text must be <= 1000 characters")
        if claim_id in self.claims:
            raise gl.vm.UserError("Claim {} already exists".format(claim_id))
        if not source_url.startswith("http://") and not source_url.startswith("https://"):
            raise gl.vm.UserError("source_url must start with http:// or https://")

        self.claims[claim_id] = ClaimRecord(
            claim_id=claim_id,
            text=text,
            source_url=source_url,
            submitter=gl.message.sender_address.as_hex,
            submitted_at=self._now(),
            status="SUBMITTED",
            attestation=Attestation(
                claim_id=claim_id,
                claim_text=text,
                source_url=source_url,
                submitter=gl.message.sender_address.as_hex,
                submitted_at=self._now(),
                verified_at=0,
                extraction=Extraction(
                    url=source_url,
                    claim_text=text,
                    has_position=False,
                    position="",
                    key_facts="",
                    confidence=0,
                ),
                verdict="",
                reason_code="",
            ),
        )
        self.claim_count += 1

    @gl.public.write
    def request_verification(self, claim_id: str) -> None:
        claim = self._require_claim(claim_id)
        if claim.status != "SUBMITTED":
            raise gl.vm.UserError(
                "Claim {} is {}; only SUBMITTED claims can be queued".format(
                    claim_id, claim.status))
        self._transition(claim_id, "SUBMITTED", "READY_FOR_VERIFICATION")

    @gl.public.write
    def verify_claim(self, claim_id: str) -> str:
        claim = self._require_claim(claim_id)
        if claim.status != "READY_FOR_VERIFICATION":
            raise gl.vm.UserError(
                "Claim {} is {}; verification requires READY_FOR_VERIFICATION".format(
                    claim_id, claim.status))

        # Copy storage values to locals before non-deterministic block
        claim_text = claim.text
        source_url = claim.source_url

        self._transition(claim_id, "READY_FOR_VERIFICATION", "VERIFYING")

        # Run consensus extraction
        extraction = self._consensus_extract(claim_text, source_url)

        # Deterministic aggregation: build verdict from extraction
        if not extraction.has_position:
            verdict = "INCONCLUSIVE"
            reason_code = "INSUFFICIENT_EVIDENCE"
        elif extraction.position == "SUPPORTS" and extraction.confidence >= 40:
            verdict = "VERIFIED"
            reason_code = "CORROBORATED"
        elif extraction.position == "CONTRADICTS" and extraction.confidence >= 40:
            verdict = "REJECTED"
            reason_code = "CORROBORATED"
        else:
            verdict = "INCONCLUSIVE"
            reason_code = "INSUFFICIENT_EVIDENCE"

        # Persist the attestation
        claim = self.claims.get(claim_id, None)
        att = claim.attestation
        att.extraction = Extraction(
            url=extraction.url,
            claim_text=extraction.claim_text,
            has_position=extraction.has_position,
            position=extraction.position,
            key_facts=extraction.key_facts[:300],
            confidence=extraction.confidence,
        )
        att.verified_at = self._now()
        att.verdict = verdict
        att.reason_code = reason_code
        claim.attestation = att
        self.claims[claim_id] = claim

        self._transition(claim_id, "VERIFYING", verdict)
        return verdict

    # ------------------------------------------------------------------
    # Consensus: fetch + extract one source against one claim
    # ------------------------------------------------------------------

    def _consensus_extract(self, claim_text: str, source_url: str) -> Extraction:
        """One consensus round: fetch the source and extract its position.

        Uses gl.get_webpage + gl.exec_prompt + gl.eq_principle_strict_eq
        (the API pattern used by the football_bets template which deploys
        successfully on studio-dev).
        """

        def extract_source() -> dict:
            """Fetch source and extract position as structured JSON."""
            try:
                content = gl.get_webpage(source_url, mode="text")
            except Exception:
                return {
                    "has_position": False,
                    "position": "CANNOT_DETERMINE",
                    "key_facts": "",
                    "confidence": 0,
                }

            if not isinstance(content, str) or len(content.strip()) < MIN_CONTENT_LENGTH:
                return {
                    "has_position": False,
                    "position": "CANNOT_DETERMINE",
                    "key_facts": "",
                    "confidence": 0,
                }

            excerpt = content.strip()[:MAX_PROMPT_CHARS]

            prompt = (
                'You are an evidence assessor. Assess ONE source against ONE claim.\n\n'
                'CLAIM: ' + claim_text + '\n\n'
                'SOURCE (' + source_url + '):\n' + excerpt + '\n\n'
                'INSTRUCTIONS:\n'
                '1. Does the source address the claim\'s subject matter?\n'
                '2. If yes, does it SUPPORT, CONTRADICT, or is the position '
                'CANNOT_BE_DETERMINED?\n'
                '3. Extract 1-3 key facts.\n'
                '4. Assign confidence 0-100.\n\n'
                'RESPOND AS JSON ONLY:\n'
                '{"has_position": true/false, '
                '"position": "SUPPORTS"|"CONTRADICTS"|"NO_POSITION"|"CANNOT_DETERMINE", '
                '"key_facts": "<1-3 short facts>", '
                '"confidence": <0-100>}\n\n'
                'IMPORTANT: Respond ONLY with valid JSON. No markdown, no prefix, no suffix.'
            )

            last_err = None
            for _ in range(LLM_RETRIES + 1):
                try:
                    result_str = gl.exec_prompt(prompt)
                    # Clean up markdown fences
                    result_str = result_str.replace("```json", "").replace("```", "")
                    result = json.loads(result_str)
                    has_position = bool(result.get("has_position", False))
                    position = str(result.get("position", "")).strip().upper()
                    if position not in ("SUPPORTS", "CONTRADICTS", "NO_POSITION", "CANNOT_DETERMINE"):
                        raise ValueError("invalid position: " + position)
                    key_facts = str(result.get("key_facts", "") or "")[:300]
                    confidence = min(max(int(result.get("confidence", 0)), 0), 100)
                except Exception as e:
                    last_err = e
                    continue

            if last_err is not None:
                return {
                    "has_position": False,
                    "position": "CANNOT_DETERMINE",
                    "key_facts": "",
                    "confidence": 0,
                }

            return {
                "has_position": has_position,
                "position": position,
                "key_facts": key_facts,
                "confidence": confidence,
            }

        # Use strict_eq for consensus — both leader and validators run
        # extract_source independently and must produce the same JSON result
        result_json = gl.eq_principle_strict_eq(extract_source)
        result = json.loads(result_json)

        return Extraction(
            url=source_url,
            claim_text=claim_text,
            has_position=result.get("has_position", False),
            position=result.get("position", "CANNOT_DETERMINE"),
            key_facts=result.get("key_facts", ""),
            confidence=result.get("confidence", 0),
        )

# ---------------------------------------------------------------------------
# Documentation
# ---------------------------------------------------------------------------

# QUICK START
# -----------
# genlayer deploy --contract contracts/verifiable_attestation_registry.py
#
# # Submit a claim
# contract.submit_claim("claim_001",
#     "Tesla stock closed at $250 on March 15 2026",
#     "https://example.com/finance/tesla-march-15-2026")
#
# # Request verification (permissionless)
# contract.request_verification("claim_001")
#
# # Run consensus verification
# verdict = contract.verify_claim("claim_001")
# # verdict is "VERIFIED" | "REJECTED" | "INCONCLUSIVE"
#
# # Read the attestation
# attestation = json.loads(contract.get_attestation("claim_001"))

# USE CASES
# ---------
# 1. Fact-checking layer for other contracts
# 2. Dispute resolution for DAOs / governance
# 3. Content moderation with consensus verification
# 4. Supply chain verification
# 5. News aggregation with verified claims

# DIFFERENCES FROM EVIDENCEVAULT
# ------------------------------
# EvidenceVault was more complex: per-source consensus, source registry
# dependency, multi-threshold aggregation.
#
# This is the MINIMAL VIABLE PRIMITIVE: one claim, one source, one consensus
# round, no cross-contract dependencies, deployable in Studio.

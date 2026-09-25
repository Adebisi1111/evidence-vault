# EvidenceVault

**A reusable evidence-verification primitive for GenLayer Intelligent Contracts.**

Submit a claim with up to 3 evidence sources. GenLayer validators independently fetch and assess
each source on-chain, then deterministic aggregation produces a final verdict of `SUPPORTED`,
`CONTRADICTED`, or `INCONCLUSIVE`.

**Not a thin LLM wrapper.** This contract implements per-source consensus rounds, explicit
evaluation criteria, validator error classification, and deterministic aggregation. The
nondeterministic part — evidence retrieval and assessment — runs through GenLayer's equivalence
principle so independent validators must agree on the result.

**Category: Intelligent Contract (contract-only, no frontend).**

---

## Quick start

```bash
cd /home/administrator/projects/evidence-vault

# Direct-mode tests — no blockchain needed
python3.14 -m pytest tests/direct/ -v

# Studio integration — requires local Studio (`genlayer up`)
gltest tests/studio/ -v --network localnet
```

## What it does

Someone submits a claim — for example "Project X completed milestone Y" — together with up to
three evidence source URLs. Anyone can request verification. GenLayer validators then:

1. **Fetch each source independently on-chain** — they do not trust the submitter's word about
   what the URL says; they retrieve it themselves.
2. **Run an LLM assessment per source** against explicit criteria: relevance 0–100, stance
   SUPPORTS / CONTRADICTS / INSUFFICIENT, confidence, and key facts.
3. **Reach consensus per source** using the equivalence principle: validators re-run the same
   fetch-and-assess and must agree on the decision fields.
4. **Aggregate deterministically** — no LLM in the aggregation step — into a final verdict.

The full audit trail — per-source retrieval status, relevance, stance, confidence, key facts,
and the final verdict with reason code — is stored on-chain and readable via view calls.

## Why this is a primitive, not a product

The contract is intentionally small and reusable. Deploy-time parameters let different use cases
tune the verification policy without touching the contract code:

- **Grant verification** — require 3 corroborating sources, higher relevance floor.
- **DAO proposals** — accept 2 sources, lower floor for broader evidence.
- **Research claims** — verify a scientific claim from cited sources with strict relevance.
- **Compliance / business claims** — verify licenses, certifications, disclosures from official
  sources.
- **AI-agent verification** — have an agent's claims independently verified before it acts on
  them.

Other contracts can read `get_verification_result()` and use the stored verdict as input to their
own logic — for example a disbursement contract that pays out only when the verdict is
`SUPPORTED`.

## Contract API

### Write

- `submit_claim(claim_id, text, source_1, source_2, source_3)` — register a claim. Status
  becomes `SUBMITTED`.
- `request_verification(claim_id)` — permissionless gate. Validates inputs and moves the claim
  to `READY_FOR_VERIFICATION`. Anyone can call.
- `verify_claim(claim_id)` — runs per-source consensus and aggregation. Moves the claim to a
  terminal state: `SUPPORTED`, `CONTRADICTED`, or `INCONCLUSIVE`. Re-verifying a terminal claim
  reverts.

### Read (views)

- `get_claim(claim_id)` — full claim plus verification audit record.
- `get_verification_result(claim_id)` — verdict, reason code, per-source assessments, aggregate
  counts.
- `get_claim(claim_id)` — number of claims.
- `get_policy()` — deploy-time parameters.

### Deploy-time parameters

```python
EvidenceVault(min_retrieved=2, min_corroboration=2, relevance_floor=40)
```

- `min_retrieved` (1–3): how many sources must be retrievable before any verdict is produced.
  Below this → `INCONCLUSIVE / INSUFFICIENT_EVIDENCE`. No verdict from priors.
- `min_corroboration` (1–3, must be <= min_retrieved): how many agreeing stances are needed for
  a decisive verdict.
- `relevance_floor` (0–100): sources scoring below this on relevance are treated as
  `INSUFFICIENT` regardless of the LLM stance.

### Lifecycle

```
SUBMITTED → READY_FOR_VERIFICATION → VERIFYING (in-transaction) → terminal state
```

Invalid transitions revert: you cannot verify a claim that is not `READY_FOR_VERIFICATION`, and
you cannot re-verify a terminal claim.

### Consensus design — per source

Each source goes through one `gl.vm.run_nondet_unsafe` round.

#### Leader flow

- Fetch the source with `gl.nondet.web.render(url, mode="text")`.
- If the content is too short, mark it as not retrieved and skip the LLM. The contract does not
  make a verdict from model priors on an empty source.
- Otherwise, the LLM assesses against explicit criteria: relevance, stance, confidence, and key
  facts.
- If relevance is below the floor, the effective stance becomes `INSUFFICIENT` even if the LLM
  said otherwise, so low-relevance sources cannot spuriously sway the outcome.

#### Validator flow

- Re-run the same leader flow independently.
- Compare the decision fields `retrieved` and `stance` exactly.
- Free-text reasoning is never compared; only the structured decision fields are.

#### Error classification

- Deterministic business errors are tagged `[EXPECTED]` and must match exactly.
- Transient failures are tagged `[TRANSIENT]` and are treated as agreement when both sides fail
  transiently.
- LLM failures are tagged `[LLM_ERROR]` and always disagree, which forces leader rotation rather
  than locking in a broken LLM output.

#### No LLM call without evidence

If a source fails to render, there is no LLM call. The verdict is never derived from model
priors alone.

### Deterministic aggregation

The contract counts the retrieved sources and the SUPPORTS / CONTRADICTS / INSUFFICIENT stances,
then applies:

| Condition | Verdict | Reason |
|---|---|---|
| Retrieved < min_retrieved | INCONCLUSIVE | INSUFFICIENT_EVIDENCE |
| Supports ≥ min_corroboration AND Contradicts == 0 | SUPPORTED | CORROBORATED |
| Contradicts ≥ min_corroboration AND Supports == 0 | CONTRADICTED | CORROBORATED |
| Supports ≥ 1 AND Contradicts ≥ 1 | INCONCLUSIVE | CONFLICTING_EVIDENCE |
| Otherwise | INCONCLUSIVE | INSUFFICIENT_CORROBORATION |

## Files

```
evidence-vault/
├── contracts/
│   └── evidence_vault.py               # contract (576 lines)
├── tests/
│   ├── direct/
│   │   └── test_evidence_vault.py          # 53 direct-mode tests, all passing
│   └── studio/
│       ├── conftest.py                     # Studio test config
│       └── test_integration.py             # Studio integration tests
├── gltest.config.yaml                       # Studio network config
├── README.md                                # this file
├── PROJECT_STATE.md                         # status, what is verified, what is blocked
├── INVESTIGATION_FINAL.md                   # final blocker investigation report
```

## Testing

### Direct-mode tests — 53 passing

Direct-mode tests run the contract in a mock VM with mocked web and LLM responses. They cover:

- Lifecycle transitions and invalid-transition guards.
- Invalid inputs: empty fields, duplicate claim IDs, invalid policy parameters.
- Consensus agreement on typical inputs.
- Consensus disagreement: validators diverge, transaction is undetermined, state is not mutated.
- Aggregation mirrors the pure function for every branch.
- Insufficient evidence: sources fail to render, no LLM call, no verdict from priors.
- Snapshot and revert for atomicity.
- Address and checksum handling.

These tests exercise the same `run_nondet_unsafe` / equivalence-principle mechanism the contract
uses on-chain, with mocks standing in for the nondeterministic calls. They verify the contract's
consensus design, error handling, aggregation, and lifecycle end to end in the Python execution
environment.

### Studio integration tests

Run against a local Studio node (`genlayer up`):

```bash
gltest tests/studio/ -v --network localnet
```

#### What is verified on Studio — real consensus, 3 validators, real LLM providers

- The contract deploys and finalizes with real consensus: 3 validators agreed on the deploy
  transaction.
- `submit_claim` finalizes and the claim is stored.
- `request_verification` finalizes and the claim status moves to `READY_FOR_VERIFICATION`.
- On-chain reads return the correct structured data.

#### What is blocked

The `verify_claim` call cannot be confirmed end-to-end on this local Studio instance. The local
Studio GenVM boots, initializes the contract module, and successfully executes `gl.nondet.web.render()`
(fetches evidence sources on-chain) — but it cannot complete the `gl.nondet.exec_prompt()` LLM call
because no authenticated LLM provider is configured in the local environment. In every failed instance,
the LLM module call count is 0; the web module call count is >0.

Deterministic transactions on the same contract, same node, and same GenVM binary succeed without
issue: deploy, submit, queue, and all view calls work. Only the nondeterministic LLM step is affected.

See `INVESTIGATION_FINAL.md` for the full blocker analysis.

## Studio integration blocker — plain-language summary

This is the short version for reviewers:

**Verified**
- Contract deploys with real consensus on local Studio.
- Submitting a claim and queuing verification both finalize with real consensus.
- On-chain state and view methods return the correct stored data.
- The full contract logic is exercised by 53 passing direct tests.

**Not verified on this local Studio instance**
- `verify_claim` reaching a terminal state via real consensus.

**Why**
- The local Studio GenVM boots and runs the contract, but the GenVM's LLM module has no
  authenticated LLM provider configured in the local environment, so `gl.nondet.exec_prompt()` cannot
  complete.
- In every failed run the LLM module call count is 0 while the web module call count is >0 — the
  GenVM fetches evidence sources successfully but cannot call the LLM.
- The contract and tests are not the cause; deterministic calls on the same contract and same node
  succeed.
- A valid Gemini API key (free tier) or an alternative authenticated LLM provider is needed in the
  local Studio environment to complete `verify_claim` end-to-end.

**What would complete the picture**
- Configure a working LLM provider (e.g. a Gemini API key) in the local Studio environment, then
  re-run `gltest tests/studio/ -v --network localnet`.

## Tech stack

- **Contract**: Python, GenLayer Intelligent Contract SDK (`py-genlayer`, pinned),
  `gl.vm.run_nondet_unsafe` for custom equivalence consensus.
- **Tests**: `genlayer-test` / gltest for Studio integration; pytest for direct-mode tests.
- **Network config**: `gltest.config.yaml` targets local Studio at
  `http://localhost:4000/api`.

## Author

Built for the GenLayer Agent Tank hackathon. Contract-only submission.

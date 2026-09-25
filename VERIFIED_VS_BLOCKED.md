# EvidenceVault — Verified vs Blocked

Date: 2026-09-25

## What is verified

### Direct-mode tests: 53/53 passing
File: `tests/direct/test_evidence_vault.py`

These tests run the contract in a mock VM with mocked web and LLM responses. They exercise the
same `run_nondet_unsafe` / equivalence-principle mechanism the contract uses on-chain.

Coverage:
- Lifecycle transitions and invalid-transition guards
- Invalid inputs: empty fields, duplicate claim IDs, invalid policy params
- Consensus agreement on typical inputs
- Consensus disagreement: validators diverge → transaction undetermined → state not mutated
- Aggregation mirrors the pure function for every branch
- Insufficient evidence: failing sources → no LLM call → no verdict from priors
- Snapshot and revert atomicity
- Address and checksum handling

### Studio deployment: successful, real consensus
- Contract deploys with real consensus: 3 validators agreed on the deploy transaction.
- Contract address: 0x0fA93e0C3196E6a9D6C1ad10acD785063b9e8330
- On-chain state confirmed: status = `READY_FOR_VERIFICATION`, contract code present.

### Studio submit + queue: successful, real consensus
File: `tests/studio/test_integration.py`

One claim, one source, `test_policy_view`:
- `submit_claim` finalized
- `request_verification` finalized
- On-chain state correct after queue:
  - status = `READY_FOR_VERIFICATION`
  - claim text, submitter address, source URLs, timestamps stored correctly
  - policy params stored and readable correctly
- Direct view calls return correct structured JSON.

The deterministic write path — submit and queue — executes successfully on a real Studio
instance with real consensus.

### API correctness
The contract uses current documented GenLayer primitives:
- `gl.vm.run_nondet_unsafe` for custom equivalence logic
- `gl.nondet.web.render` inside the equivalence round
- `gl.nondet.exec_prompt` for per-source LLM assessment
- No deprecated APIs detected

## What is NOT verified

### Studio `verify_claim`: blocked by local Studio LLM provider configuration

The `verify_claim` path has not been confirmed through real consensus on this local Studio
instance.

The GenVM boots, initializes WASM and contract modules, receives the transaction calldata, and
successfully executes `gl.nondet.web.render()` (real web fetches complete and are logged). The
failure occurs when the GenVM's LLM module attempts `gl.nondet.exec_prompt()`: the GenVM's LLM
module has no authenticated LLM provider.

Root cause (diagnosed in INVESTIGATION_FINAL.md):

1. **Env var name mismatch** — the docker-compose `.env` was setting `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`,
   `XAI_API_KEY`, `HEURISTAIAPIKEY` (all empty), but the GenVM's LLM config
   (`genvm-module-llm.yaml`) reads `GEMINIKEY`, `ANTHROPICKEY`, `XAIKEY`, `HEURISTKEY`.
   Every backend resolved to an empty key because the names didn't match.

2. **Missing API key** — even after fixing the naming mismatch, no Gemini API key exists on this
   system. The `.env` has `GEMINIKEY=''` (empty). Without a real key, the GenVM's google backend
   cannot authenticate.

The naming mismatch was fixed in this investigation. The missing API key is the remaining gap.

In every failed instance:
- `llm_module.calls` is 0 (the LLM call never completes)
- `web_module.calls` > 0 (web fetches succeed)
- The failure is consistent across all leader rotations

This is a local environment configuration gap: the local Studio container was deployed without real
LLM provider API keys, and the GenVM's LLM config env var names didn't match the container's env
var names. The naming mismatch has been fixed; a Gemini API key is still needed.

### Why this is an environment blocker, not a contract issue

- Deterministic calls on the same contract and same node succeed (deploy, submit, queue, views).
- The GenVM executes the contract and web fetches correctly.
- Only the LLM call path fails, and it fails because no API key is configured.
- The contract's direct-mode tests (53/53) prove the LLM-dependent logic is correct when the LLM
  is available.

## What was fixed in this investigation

The env var naming mismatch was corrected in
`/home/administrator/.local/lib/node_modules/genlayer/.env`:
- Replaced `GEMINI_API_KEY=''` (wrong name) with `GEMINIKEY=''` (correct name per genvm-module-llm.yaml)
- Container restarted; genvm-modules now recognizes `GEMINIKEY` as a valid env var

The missing API key is the remaining blocker.

## How to complete verification

To complete the `verify_claim` integration test, a valid Gemini API key (free tier is sufficient)
must be added to the Studio's `.env` file:

```
GEMINIKEY='your-gemini-api-key-here'
```

Then restart the container: `docker restart genlayer-jsonrpc-1`

Then re-run: `gltest tests/studio/ -v --network localnet`

Get a Gemini API key at: https://aistudio.google.com/app/apikey

## Verification note

The contract's verification logic is proven in direct mode. The contract deploys, submits, and
queues with real consensus on Studio. What remains missing is a real-Studio confirmation that
`verify_claim` reaches a terminal state. That gap is an environment blocker: the local Studio
GenVM's LLM module has no authenticated LLM provider due to missing Gemini API key.

If the environment is configured with a working Gemini API key, re-run the Studio integration tests
to validate the `verify_claim` path end-to-end.

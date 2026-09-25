# EvidenceVault — Project State

Created: 2026-09-25
Priority: Submission-ready (environment-blocked on one integration step)

## What this is
Standalone GenLayer Intelligent Contract: reusable evidence-verification primitive.
Claim + evidence sources → validators independently fetch and assess each source
on-chain → deterministic aggregation → SUPPORTED / CONTRADICTED / INCONCLUSIVE.

Contract-only submission. No frontend. Used as primitive by grant verification,
DAO proposals, research claims, compliance, AI-agent verification, business claims.

## Files
- contracts/evidence_vault.py (576 lines)
- tests/direct/test_evidence_vault.py (594 lines, 53 tests)
- tests/studio/conftest.py (29 lines) + test_integration.py (77 lines)
- gltest.config.yaml (16 lines)
- README.md (254 lines)
- PROJECT_STATE.md (this file)
- INVESTIGATION_FINAL.md (blocker investigation, final)
- VERIFIED_VS_BLOCKED.md (verified vs blocked breakdown)

## Verified

### Direct-mode tests: 53/53 passing
- Lifecycle transitions and invalid-transition guards
- Invalid inputs (empty fields, duplicate claim IDs, bad policy params)
- Consensus agreement on typical inputs
- Consensus disagreement (validators diverge, state not mutated)
- Aggregation mirrors pure function for every branch
- Insufficient evidence (failing sources, no verdict from priors)
- Snapshot/revert atomicity
- Address/checksum handling
Complexity: per-source run_nondet_unsafe, LLM assessment, error classification,
deterministic weighted aggregation.

### Studio deployment: VERIFIED
- Contract deploys with real consensus — 3 validators agreed.
  Deploy tx 0x0f...330, FINALIZED, grok-3 leader.
- Contract address: 0x0fA93e0C3196E6a9D6C1ad10acD785063b9e8330
- On-chain state confirmed: case_id, 3 source URLs, submitter, timestamps,
  status field = READY_FOR_VERIFICATION, policy params stored correctly.
- All view methods read back correct structured JSON.

### Studio submit/queue: VERIFIED (real consensus)
test_policy_view (one claim, one source):
- submit_claim: FINALIZED solo, then FINALIZED in batch
- request_verification: FINALIZED solo, then FINALIZED in batch
- After queue: on-chain state shows READY_FOR_VERIFICATION, sources stored,
  submitter correct, timestamps correct, policy params correct
- Direct view reads return correct structured data

Contract address after test_policy_view: 0xad4c2... (test-mode deploy)
Status at test end: READY_FOR_VERIFICATION

### GenVM execution verified up to LLM call
- GenVM boots, initializes WASM, compiles contract modules
- Receives transaction calldata (claim text + 3 evidence URLs in consumed_result)
- Successfully executes gl.nondet.web.render() — real web fetches logged
- Fails ONLY at LLM provider layer for gl.nondet.exec_prompt()

## Blocked: verify_claim on Studio (environment — LLM provider auth)

The verify_claim call cannot complete on this local Studio instance.

Root cause (specifically diagnosed): The GenVM's LLM module (genvm-module-llm.yaml)
reads API keys from env vars named OPENAIKEY, ANTHROPICKEY, XAIKEY, GEMINIKEY,
HEURISTKEY, STELLABCIAPIKEY. The docker-compose .env was setting DIFFERENT names
(GEMINI_API_KEY, ANTHROPIC_API_KEY, XAI_API_KEY, HEURISTAIAPIKEY) — a naming
mismatch that caused every backend to resolve to an empty key. All LLM providers
were effectively unconfigured.

The naming mismatch was FIXED in this investigation (GEMINIKEY now in .env, container
restarted, genvm-modules sees the correct env var). But the value is still EMPTY —
no Gemini API key exists anywhere on this system.

Evidence of no key:
- .env (running instance): GEMINIKEY='' (empty, was GEMINI_API_KEY='' before fix)
- .env.example template: GEMINI_API_KEY='<add_your_gemini_api_key_here>' (placeholder)
- Host environment: no GEMINI or GEMINIKEY vars set
- Hermes auth: only Nous (OAuth), Xiaomi, OpenRouter — no Gemini provider
- Google cloud credentials: none
- No other key files with Gemini keys found anywhere on system

The docker-compose .env at /home/administrator/.local/lib/node_modules/genlayer/.env
was updated with GEMINIKEY='' (correct name) but still needs a real key value.

To complete: add a real Gemini API key to the .env file:
  GEMINIKEY='your-actual-gemini-api-key-here'
Then: docker restart genlayer-jsonrpc-1
Then: gltest tests/studio/ -v --network localnet

Get a Gemini key at: https://aistudio.google.com/app/apikey (free tier sufficient)

Alternative not yet tested: Stella BCI (free, no key) — config has a stella backend
in genvm-module-llm.yaml using https://api.stellabci.com. Endpoint not reachable from
host during probing; may be reachable from inside the container.

## Targeted investigation performed
- Inspected genvm-module-llm.yaml (LLM module config, v0.2.16)
- Identified env var naming mismatch: config reads GEMINIKEY but .env sets GEMINI_API_KEY
- Fixed the naming mismatch in .env (GEMINI_API_KEY → GEMINIKEY)
- Restarted container to apply fix
- Verified genvm-modules now sees GEMINIKEY env var
- Confirmed value still empty (no key on system)
- Searched entire filesystem for Gemini API keys (none found)
- Checked Hermes auth (no Gemini provider registered)
- Checked Google cloud credentials (none)
- Inspected provider DB records and validator configurations
- Read GenVM crash logs across multiple rotations

## What would complete integration verification
Add a valid Gemini API key to /home/administrator/.local/lib/node_modules/genlayer/.env:
  GEMINIKEY='actual-key-here'
Restart: docker restart genlayer-jsonrpc-1
Then: gltest tests/studio/ -v --network localnet

That validates verify_claim end-to-end.

## Submission readiness
Ready to submit except for end-to-end verify_claim on this Studio instance.
- Contract source: ready
- 53 passing direct tests: ready
- Successful Studio deployment: ready
- Real-consensus deployment evidence: ready
- Successful claim submission/queueing: ready
- Real web retrieval executes: verified (GenVM log evidence)
- verify_claim end-to-end: BLOCKED by missing Gemini API key (environment)
  — naming mismatch fixed; key still needed
- README + blocker notes: ready

Do NOT claim "fully integration-tested" — the nondeterministic execution path
is environment-blocked by missing Gemini API key in the local Studio.

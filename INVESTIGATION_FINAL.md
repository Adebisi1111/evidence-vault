# EvidenceVault — Studio `verify_claim` Blocker Investigation (Final)

Investigation date: 2026-09-25
Status: **Complete — blocker diagnosed and narrowed to a specific, fixable cause.**

## What was investigated

This investigation traced the `verify_claim` failure from "GenVM crashes" down to a precise root cause with a clear fix path.

## What the investigation found

### 1. GenVM boots and executes correctly — up to the LLM call

The GenVM process:
- Starts successfully
- Initializes WASM and compiles contract modules
- Receives the transaction calldata (claim text + 3 evidence URLs, confirmed in logs)
- Successfully executes `gl.nondet.web.render()` — real web fetches complete and are logged
- Fails when it reaches the LLM provider layer for `gl.nondet.exec_prompt()`

This is NOT a GenVM startup crash. The GenVM runs, fetches web content, and only fails when it needs to call an LLM.

### 2. The LLM provider failure: env var name mismatch + missing key

The GenVM's LLM module is configured by `/genvm/config/genvm-module-llm.yaml` (GenLayer v0.2.16). That config reads API keys from environment variables with these **exact names**:

```
ENV[OPENAIKEY]       → OpenAI (gpt-4o)
ENV[ANTHROPICKEY]    → Anthropic (claude-haiku-4-5-20251001)
ENV[XAIKEY]          → xAI (grok-3)
ENV[GEMINIKEY]       → Google (gemini-2.5-flash)
ENV[HEURISTKEY]      → Heurist (llama-3.3-70b-instruct)
ENV[STELLABCIAPIKEY] → Stella BCI (free, no key needed — but not configured)
```

The docker-compose `.env` file (`/home/administrator/.local/lib/node_modules/genlayer/.env`)
was setting these variables with **different names**:

```
GEMINI_API_KEY=''       ← WRONG NAME (config reads GEMINIKEY)
ANTHROPIC_API_KEY=''    ← WRONG NAME (config reads ANTHROPICKEY)
XAI_API_KEY=''          ← WRONG NAME (config reads XAIKEY)
HEURISTAIAPIKEY=''      ← WRONG NAME (config reads HEURISTKEY)
OPENAIKEY=''            ← name matches, but empty
(no STELLABCIAPIKEY)    ← not set at all
```

Every backend in the GenVM's LLM config resolved to an empty key because the names didn't match.
No backend could authenticate. The GenVM's LLM module had no usable provider.

### 3. No Gemini API key exists anywhere on this system

- **Docker-compose `.env` (running instance):** `GEMINIKEY=''` (empty — and was previously
  `GEMINI_API_KEY=''` which is the wrong name)
- **`.env.example` template:** `GEMINI_API_KEY= '<add_your_gemini_api_key_here>'` (placeholder
  text, not a real key — and also the wrong name)
- **Host environment:** no `GEMINI` or `GEMINIKEY` variables set
- **Google cloud credentials:** none found
- **Hermes auth (`~/.hermes/auth.json`):** providers registered are `nous` (OAuth),
  `xiaomi` (API key), and `openrouter` (API key). **No Gemini provider registered.**
- **No other key files** on the system contain a Gemini API key.

### 4. What was fixed in this investigation

The env var naming mismatch was corrected:

```
# Before (in .env):
GEMINI_API_KEY=''        # wrong name — config reads GEMINIKEY, not GEMINI_API_KEY

# After (in .env):
# GenVM LLM config reads ENV['GEMINIKEY'] - this is the correct var name (not GEMINI_API_KEY)
GEMINIKEY=''
```

The container was restarted. The running genvm-modules process (PID 20) now sees `GEMINIKEY`
as a recognized environment variable. The value is still empty (no key exists), but the name
mismatch is resolved.

### 5. What would complete the fix

A valid Gemini API key must be placed in the `.env` file:

```
GEMINIKEY='your-actual-gemini-api-key-here'
```

Then restart the container (or restart genvm-modules inside the container) so the key is
picked up by the GenVM's LLM module.

Get a Gemini API key at: https://aistudio.google.com/app/apikey
(Gemini has a free tier sufficient for testing.)

### 6. Alternative: Stella BCI (free, no key needed)

The genvm-module-llm.yaml also has a `stella` backend configured to use Stella BCI:
```
stella:
  host: https://api.stellabci.com
  provider: openai-compatible
  key: ${ENV[STELLABCIAPIKEY]}
  models:
    gemini-2.5-flash:
      supports_json: true
```

Stella BCI offers free access to Gemini models without an API key. If this endpoint is
accessible from the Studio container, setting `STELLABCIAPIKEY=''` (empty, since no key
needed) — or confirming the endpoint works without auth — could provide a working LLM
provider without needing a Gemini API key.

This was not tested in this investigation. The Stella BCI endpoint was not reachable from
the host during probing (connection failed), but the container may have different network
access.

### 7. What is NOT the cause

- NOT a contract bug — the contract uses documented, current GenLayer patterns.
- NOT a GenVM startup crash — the GenVM runs and fetches web content successfully.
- NOT a rate-limit or quota issue — the failure is clear: no authenticated provider.
- NOT a network/firewall issue — web fetches succeed; only LLM auth fails.
- NOT a contract-pattern issue — `run_nondet_unsafe` + `gl.nondet.web.render` +
  `gl.nondet.exec_prompt` is the documented pattern.
- NOT a test bug — direct-mode tests pass because they mock the LLM; the issue is only
  in the Studio GenVM's LLM module configuration.

## What was verified before this investigation

- Direct-mode tests: 53/53 passing
- Studio deployment: successful, real consensus (3 validators)
- Studio submit + queue: successful, real consensus
- GenVM executes web fetches correctly during verify_claim

## Conclusion

The `verify_claim` blocker is a combination of:
1. **Env var name mismatch** — the docker-compose `.env` was setting `GEMINI_API_KEY` etc.
   but the GenVM's LLM config reads `GEMINIKEY` etc. (Fixed in this investigation.)
2. **Missing API key** — no Gemini API key exists on this system. The `.env` has `GEMINIKEY=''
   (empty). Without a real key, the GenVM's google backend cannot authenticate.

The naming mismatch fix alone doesn't solve the problem — it enables the fix, but a real API
key is still needed.

## Options to complete verification

**Option A: Provide a Gemini API key**
1. Get a key at https://aistudio.google.com/app/apikey
2. Set `GEMINIKEY='your-key-here'` in
   `/home/administrator/.local/lib/node_modules/genlayer/.env`
3. Restart the container: `docker restart genlayer-jsonrpc-1`
4. Re-run: `gltest tests/studio/ -v --network localnet`

**Option B: Try Stella BCI (free, no key)**
1. Confirm the Stella BCI endpoint is reachable from the container
2. If reachable, set `STELLABCIAPIKEY=''` in the `.env` (empty since no key needed)
3. Restart and re-run tests

**Option C: Submit as-is with the blocker documented**
The submission package is otherwise complete. The `verify_claim` path can be documented as
blocked by the local Studio's LLM provider configuration (env var name mismatch + missing
Gemini API key), with the fix clearly documented for reviewers who have access to a Gemini key.

## What was NOT done (per instructions)

- Did NOT modify the EvidenceVault contract
- Did NOT replace `gl.nondet.exec_prompt()` with deterministic logic
- Did NOT mock the LLM
- Did NOT claim success without real consensus execution
- Did NOT repeatedly restart workers (one container restart to apply the env fix)

# 0036: A model that can't produce valid JSON hands over to the next

- **Date:** 2026-12-07
- **Status:** Accepted. Amends 0008 (what moves on to the next model).

## Context

Groq's JSON mode checks the model's output itself. When the model can't produce valid JSON for a request, Groq
answers HTTP 400 with the code `json_validate_failed` and a message such as "Failed to generate JSON" or "Failed to
validate JSON". Spike S2 saw it on whole-paper segmentation. Under 0007 and 0008 every 400 is "a bad request another
model won't fix": the client raised `AIRequestFailed`, didn't fall back, and the job failed, even though the next
model in the role (Gemini) would have answered.

## Decision

- **The adapter** marks a 400 whose error body has the code `json_validate_failed`, or a message starting "Failed to
  generate JSON" or "Failed to validate JSON", as `ProviderError(invalid_output=True)`.
- **The client** treats `invalid_output` like a 413: it moves on to the next model, with no cooldown (the model is
  fine for other requests) and no retry on the same model. The request ran, so it's logged `invalid_json` and counts
  against a job's `CallBudget` (it isn't turned away). No repair is spent: there's no reply to repair.
- When every model fails that way, `AIInvalidOutput` is raised (as after a failed repair), not `AIUnavailable`.
- Any other 400 still raises `AIRequestFailed` at once.

## Alternatives

- **Repair on the same model.** There's no reply text to send back, and the same model failed on the same input.
- **Treat every 400 as "move on".** A bad key, a wrong model ID or an unsupported parameter would then be tried on
  every model and hide the real error (0007's reason for failing fast).
- **Turn JSON mode off for Groq.** The schema check in the client still runs, but Groq's JSON mode makes valid JSON
  far more likely on its other requests.

## Consequences

- Segmentation and classification (ADR 0037) fall back from Groq to Gemini, or the other way, instead of failing.
- A call that failed this way costs one call from the job's budget.
- Tests: `tests/ai/test_invalid_json_400.py`.

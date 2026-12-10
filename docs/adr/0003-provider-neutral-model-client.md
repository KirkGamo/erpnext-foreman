# 0003. A provider-neutral model client, Gemini on a free tier, Anthropic as a switch

Status: accepted

## Context

The plan was to use Anthropic's Claude, but the API key could not be obtained during the build. A free Gemini key was available. Tying the loop to either SDK would have stalled the work or locked it to one vendor.

## Decision

The loop talks to an `LLMClient` protocol with neutral messages, tool calls and stop reasons, and stores each provider's raw reply to replay it verbatim. Three clients implement it: an OpenAI-compatible client over `httpx` with a Gemini profile (the default, `gemini-3.5-flash-lite` at low effort), an Anthropic client on the official SDK, and a scripted client for tests. A replay client for the demo came later ([ADR 0010](0010-replay-mode-with-real-tools.md)). The provider and model are settings; a session pins both for life.

## Consequences

- The build and the demo run at no cost, within 15 requests a minute and 500 a day.
- On Gemini's unpaid tier Google may use prompts and responses to improve its products, so the demo uses only fictional data; production would need a paid tier or another provider under a data processing agreement.
- Switching to Claude is a settings change; that client is unit-tested but has not run live in this project.
- Raw replies must round-trip byte for byte (Gemini's thought signatures), which constrains storage (ADR 0006).
- Changing provider closes open sessions, because a stored history may not be valid for another provider.

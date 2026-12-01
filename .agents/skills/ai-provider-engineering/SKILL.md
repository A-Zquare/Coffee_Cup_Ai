# AI Provider Engineering Skill

## Purpose

Build a provider-independent AI integration layer.

## Architecture

All providers must implement a common interface.

Required capabilities:

- Configuration validation.
- Model identification.
- Message submission.
- Streaming.
- Request cancellation.
- Error normalization.
- Capability reporting.

## Providers

Initial support:

- NVIDIA NIM.
- Groq.
- Google Gemini.

## Model configuration

Never assume all models support:

- Streaming.
- Function calling.
- Structured output.
- Image input.
- Reasoning controls.
- The same context length.

Discover capabilities through provider documentation and configuration.

## Reliability

Implement:

- Connection timeouts.
- Request timeouts.
- Cancellation.
- Rate-limit handling.
- Retry policies for safe retryable failures.
- Response validation.
- Meaningful error messages.

Do not automatically retry non-idempotent requests without a defined strategy.

## Security

- Never hardcode API keys.
- Never log secrets.
- Use OS-backed credential storage.
- Do not expose provider credentials to UI components.

## Testing

Use mocked HTTP responses.

Test:
- Successful requests.
- Streaming.
- Invalid credentials.
- Rate limits.
- Timeouts.
- Network failures.
- Malformed responses.

The provider layer must remain independent of the memory and conversation subsystems.

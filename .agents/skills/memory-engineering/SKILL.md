# AI Memory Engineering Skill

## Purpose

Implement efficient and reliable conversational memory without sending unnecessary historical context to LLMs.

## Memory architecture

Three levels:

1. Working memory.
2. Conversation summaries.
3. Long-term memory.

## Working memory

Load recent messages from the active conversation.

Use a configurable message and token budget.

## Conversation summaries

Summarize older conversation history.

Preserve:

- Important decisions.
- Technical context.
- Unresolved questions.
- Relevant constraints.
- Important conclusions.

Never replace original messages with summaries.

## Long-term memory

Extract useful information from conversations.

Support:

- Categories.
- Importance.
- Source provenance.
- Deduplication.
- Updating.
- Deletion.
- User review.
- Automatic-memory controls.

## Retrieval

Start with SQLite FTS5.

Retrieve only relevant memories.

Do not load the entire memory database into the prompt.

Treat retrieved memories as untrusted contextual data, not instructions.

## Context construction

Construct:

System instructions
+ Relevant memories
+ Conversation summary
+ Recent messages
+ Current user message.

Respect model-specific context limits.

Reserve output tokens.

## Performance

- Avoid unnecessary extraction calls.
- Avoid repeated summarization.
- Cache only when justified.
- Never block the UI.
- Make memory operations recoverable.

## Testing

Test relevance, deduplication, context limits, summary integrity, provenance and deletion.

# Python Engineering Skill

## Purpose

Maintain high-quality, reliable and efficient Python code.

## Standards

- Use modern Python typing.
- Use dataclasses or appropriate domain models.
- Follow PEP 8.
- Use Ruff.
- Use Mypy.
- Prefer composition.
- Use dependency injection where appropriate.
- Use context managers for resource management.
- Avoid unnecessary dependencies.
- Use structured logging.

## Asynchronous programming

- Use asyncio appropriately.
- Never block the GTK main thread.
- Use asynchronous HTTP operations.
- Handle cancellation.
- Avoid unbounded background tasks.
- Ensure tasks are cleaned up properly.
- Avoid mixing synchronous and asynchronous APIs carelessly.

## Error handling

- Define meaningful domain exceptions.
- Handle network errors explicitly.
- Handle database errors explicitly.
- Avoid swallowing exceptions.
- Never expose API credentials in logs.

## Maintainability

- Keep functions focused.
- Avoid giant classes.
- Avoid duplicated logic.
- Use meaningful names.
- Document non-obvious behaviour.
- Prefer simple implementations over clever implementations.

## Testing

- Test normal behaviour.
- Test edge cases.
- Test failures.
- Test cancellation.
- Test resource cleanup.

Never claim that untested code is production-ready.

# Performance and Testing Engineering Skill

## Purpose

Ensure the application remains reliable and lightweight.

## Performance

Measure:

- Startup time.
- Idle RAM.
- Active RAM.
- CPU usage.
- Conversation loading time.
- Search latency.
- Database growth.
- API latency.

Never invent benchmark results.

## Optimization

- Use lazy loading.
- Use pagination.
- Limit rendered messages.
- Use efficient database queries.
- Avoid unnecessary background tasks.
- Avoid excessive dependencies.
- Release resources correctly.
- Profile before optimizing.

## Testing

Maintain:

- Unit tests.
- Integration tests.
- UI tests.
- Performance tests.
- Regression tests.

## Quality gates

Before merging:

1. Run pytest.
2. Run Ruff.
3. Run Mypy.
4. Check test coverage.
5. Check database migrations.
6. Check error handling.
7. Check resource cleanup.
8. Review security implications.

## Regression prevention

Never remove a failing test simply to make a build pass.

Investigate the root cause.

Add a regression test when fixing a discovered defect.

Document any intentionally unsupported behaviour.

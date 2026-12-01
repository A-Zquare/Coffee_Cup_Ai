# System Architecture Engineering Skill

## Purpose

Ensure all features follow a consistent, maintainable and extensible architecture.

## Mandatory practices

1. Follow Clean Architecture principles.
2. Maintain clear boundaries between presentation, application, domain and infrastructure.
3. Apply SOLID principles appropriately.
4. Keep business logic independent of UI frameworks.
5. Use dependency inversion.
6. Define interfaces for infrastructure dependencies.
7. Prevent circular dependencies.
8. Avoid unnecessary abstraction layers.
9. Keep modules focused on one responsibility.
10. Document significant architectural decisions.

## Before implementing a feature

1. Identify the responsible layer.
2. Identify existing components that can be reused.
3. Define inputs and outputs.
4. Define dependencies.
5. Identify failure scenarios.
6. Define test cases.
7. Evaluate performance implications.

## Low-Level Design requirements

For substantial features, document:

- Component responsibilities.
- Class responsibilities.
- Public interfaces.
- Data models.
- Sequence flows.
- Error handling.
- Dependency relationships.

## Prohibited practices

- Business logic inside UI widgets.
- Direct database access from UI components.
- Provider-specific logic inside chat services.
- Global mutable application state without justification.
- Circular imports.
- Unnecessary singleton patterns.
- Unnecessary abstractions.

## Completion criteria

The feature must be independently testable, documented and consistent with existing architecture.

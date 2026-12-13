# Sample Backend API Standard

> Training example only. These are fictional engineering guidelines.

## Request Validation

Validate required fields, data types, string lengths, and allowed values at the API boundary. Return a stable error code and a clear message for invalid input. Do not rely only on frontend validation.

## Dependency Failures

Set connection and response timeouts for every downstream HTTP call. Retry only operations that are safe to retry. Use bounded retries with exponential backoff and jitter. Convert dependency failures into a stable application error instead of exposing internal stack traces.

## Observability

Log a correlation ID, operation name, outcome, and latency. Do not log passwords, access tokens, full identity documents, or other sensitive customer data. Record enough information to investigate a failure without exposing confidential values.

## Testing

Provide unit tests for business rules and integration tests for database and downstream-service behavior. Include tests for invalid requests, timeouts, dependency errors, and successful flows.
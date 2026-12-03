# TrustGrid invariants

These are system-wide correctness requirements.

Each must become an automated test when the
corresponding feature is implemented.

## 1. Quorum completion

A task is COMPLETE only if a quorum of valid,
agreeing instances exists within one platform class.

## 2. No duplicate live lease

A worker never holds two live instances of the same task.

## 3. Exactly-once credit

A task instance receives credit at most once,
and only when its state is VALID.

## 4. Idempotent expiry

Running lease expiry more than once has no additional
effect after the first successful expiry.

## 5. Late result isolation

A late submission for an expired instance may be
retained for statistics but cannot modify an already
decided task outcome.

## 6. Replay protection

Each result is bound to its task_instance_id and nonce.
A replay is rejected.

## Lifecycle reference

Task:

PENDING -> ACTIVE -> VALIDATING -> COMPLETE

Possible additional transitions:

NEEDS_MORE_REPLICAS -> ACTIVE

NEEDS_REVIEW

Task instance:

LEASED -> RUNNING -> SUBMITTED -> VALID / INVALID

Additional states:

EXPIRED
ABANDONED

## Development rule

Do not implement transitions implicitly in serializers
or views.

Put state changes behind explicit, tested service functions.

# TrustGrid invariants

These are system-wide correctness requirements.

Each invariant must be enforced by the implementation and
covered by automated tests.

## 1. Quorum completion

A task is COMPLETE only when its required execution policy
has accepted the result.

- Single-replica tasks require one accepted execution.
- Replicated tasks require at least two agreeing workers.
- Replicated agreement must occur within one platform class.
- Only workers in the accepted quorum receive task rewards.

## 2. Worker independence

A worker can execute a given task at most once.

The database enforces this through the unique
`(task, worker)` constraint on TaskInstance.

Expired, invalid, and abandoned instances do not permit
the same worker to execute that task again.

## 3. Exactly-once credit

A task instance receives credit at most once,
and only when its state is VALID and its task validation
is ACCEPTED.

The database enforces unique task-worker reward records
and a one-to-one relationship between a credit transaction
and its task instance.

## 4. Idempotent expiry

Running lease expiry more than once has no additional
effect after the first successful expiry.

An expired instance cannot be submitted successfully.
Expiry and task recovery must preserve any existing
accepted task outcome.

## 5. Late result isolation

A late submission for an expired instance is rejected.

It cannot modify:
- The task's terminal status.
- The parent job's terminal status or counters.
- An accepted validation decision.
- Previously awarded credits or reputation outcomes.

## 6. Replay protection

Each result is bound to its TaskInstance and nonce.

The coordinator stores a hash of the lease nonce,
verifies it during submission, and rejects duplicate
or unauthorized submissions.

## 7. Atomic task decisions

Task result processing, validation decisions,
terminal task transitions, job counter updates,
and associated reward/reputation changes execute
within database transactions.

Concurrent submissions for the same task must not
produce conflicting terminal decisions or duplicate rewards.

## Lifecycle reference

### Job

PENDING -> ACTIVE -> COMPLETE

Possible terminal alternative:

FAILED

A job becomes terminal when all its tasks are terminal.
A failed task causes the job to finish as FAILED.

### Task

PENDING -> ACTIVE -> COMPLETE

Possible terminal alternative:

FAILED

A task may return to PENDING after lease loss or
a disputed execution, provided further attempts remain.

COMPLETE and FAILED are terminal states.

### Task instance

LEASED -> RUNNING -> SUBMITTED -> VALID / INVALID

Additional terminal or abandoned states:

- EXPIRED
- ABANDONED

A worker cannot receive another instance of the same task,
regardless of the previous instance's state.

### Task validation

PENDING -> ACCEPTED

Possible alternative:

DISPUTED

PENDING means that a final validation decision has not
been reached.

ACCEPTED records the accepted result, platform class,
agreeing workers, and dissenting workers.

DISPUTED records an unresolved disagreement or exhausted
validation attempts.

### Golden task assignment

PENDING -> LEASED -> COMPLETED

Possible alternative:

EXPIRED

Golden reference results and assignment details are
coordinator-only and must never be exposed through
worker APIs.

## Development rule

Do not implement state transitions implicitly in serializers
or views.

Put state changes behind explicit, tested service functions.

Database constraints must enforce invariants wherever
possible, especially for uniqueness and reward idempotency.

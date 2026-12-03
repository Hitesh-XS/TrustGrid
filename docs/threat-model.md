# TrustGrid threat model

TrustGrid assumes that workers are untrusted.

The coordinator and pre-registered task implementations
are trusted in v1.

The system does not claim to defeat a colluding majority.

| Adversary | Possible behavior | Main defense |
|---|---|---|
| Lazy worker | Cached, partial, or random output | Golden tasks, redundancy, quorum |
| Random-garbage worker | Returns noise | Quorum and reputation reduction |
| Consistent cheater | Repeatedly returns the same wrong answer | Golden tasks and diverse replica placement |
| Intermittent cheater | Cheats on only some tasks | Random golden tasks, decay, probation |
| Colluding/Sybil group | Multiple identities return the same wrong result | Diverse owner/subnet placement and golden tasks |
| Straggler/flaky worker | Slow or disappears | Leases, deadlines, speculative re-issue |
| Result withholder | Takes a lease but never submits | Lease timeout and reliability score |
| Credit farmer | Creates fake identities | Validated-result credits and registration limits |
| Replayer | Resubmits an old result | Task-instance ID and nonce |

## Spot-check detection estimate

If golden tasks check a worker at rate s and that
worker cheats on a fraction c of tasks:

Expected tasks before first detection:

    1 / (s * c)

This assumes checks and cheating events are independent.

Experiments will measure actual behavior.

## Important limitations

- A majority-colluding worker population can control
  a simple quorum.
- Platform differences can cause honest floating-point
  outputs to differ.
- Platform classes and empirically calibrated tolerances
  are required.
- Registration limits reduce but do not eliminate
  Sybil attacks.
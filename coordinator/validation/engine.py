from dataclasses import dataclass
from enum import StrEnum
import math
from typing import Any


class ValidationStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    DISPUTED = "disputed"


@dataclass(frozen=True, slots=True)
class ValidationPolicy:
    quorum: int = 2
    absolute_tolerance: float = 1e-9
    relative_tolerance: float = 1e-6

    def __post_init__(self) -> None:
        if isinstance(self.quorum, bool) or self.quorum < 1:
            raise ValueError("Quorum must be a positive integer.")

        if not isinstance(self.quorum, int):
            raise ValueError("Quorum must be a positive integer.")

        for name, value in (
            ("absolute_tolerance", self.absolute_tolerance),
            ("relative_tolerance", self.relative_tolerance),
        ):
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                raise ValueError(f"{name} must be a non-negative number.")

            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be a finite non-negative number.")


@dataclass(frozen=True, slots=True)
class ResultSubmission:
    worker_id: str
    platform_class: str
    result: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ValidationDecision:
    status: ValidationStatus
    platform_class: str | None = None
    accepted_result: dict[str, Any] | None = None
    agreeing_worker_ids: tuple[str, ...] = ()
    dissenting_worker_ids: tuple[str, ...] = ()


def _is_json_value(value: Any) -> bool:
    if value is None or isinstance(value, (str, bool, int)):
        return True

    if isinstance(value, float):
        return math.isfinite(value)

    if isinstance(value, list):
        return all(_is_json_value(item) for item in value)

    if isinstance(value, dict):
        return all(
            isinstance(key, str) and _is_json_value(item)
            for key, item in value.items()
        )

    return False


def results_agree(
    left: Any,
    right: Any,
    *,
    absolute_tolerance: float = 1e-9,
    relative_tolerance: float = 1e-6,
) -> bool:
    """Recursively compare two JSON-compatible results."""

    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right

    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return math.isclose(
            left,
            right,
            rel_tol=relative_tolerance,
            abs_tol=absolute_tolerance,
        )

    if type(left) is not type(right):
        return False

    if isinstance(left, dict):
        if left.keys() != right.keys():
            return False

        return all(
            results_agree(
                left[key],
                right[key],
                absolute_tolerance=absolute_tolerance,
                relative_tolerance=relative_tolerance,
            )
            for key in left
        )

    if isinstance(left, list):
        if len(left) != len(right):
            return False

        return all(
            results_agree(
                left_item,
                right_item,
                absolute_tolerance=absolute_tolerance,
                relative_tolerance=relative_tolerance,
            )
            for left_item, right_item in zip(left, right)
        )

    return left == right


def validate_results(
    submissions: list[ResultSubmission],
    policy: ValidationPolicy | None = None,
) -> ValidationDecision:
    """
    Determine whether worker submissions reach an agreeing quorum.

    Workers vote once. Votes from different platform classes are
    never combined.
    """
    policy = policy or ValidationPolicy()

    if not isinstance(submissions, list):
        raise TypeError("Submissions must be a list.")

    seen_workers: set[str] = set()
    grouped: dict[str, list[ResultSubmission]] = {}

    for submission in submissions:
        if not isinstance(submission, ResultSubmission):
            raise TypeError("Every submission must be a ResultSubmission.")

        if not isinstance(submission.worker_id, str) or not submission.worker_id.strip():
            raise ValueError("Worker ID cannot be empty.")

        if not isinstance(submission.platform_class, str) or not submission.platform_class.strip():
            raise ValueError("Platform class cannot be empty.")

        if submission.worker_id in seen_workers:
            raise ValueError(
                f"Worker '{submission.worker_id}' submitted more than once."
            )

        if not isinstance(submission.result, dict):
            raise ValueError("Worker result must be a dictionary.")

        if not _is_json_value(submission.result):
            raise ValueError("Worker result must contain valid JSON values.")

        seen_workers.add(submission.worker_id)
        grouped.setdefault(submission.platform_class, []).append(submission)

    if not submissions:
        return ValidationDecision(status=ValidationStatus.PENDING)

    winning_clusters: list[
        tuple[str, list[ResultSubmission]]
    ] = []

    has_enough_votes_to_dispute = False

    for platform_class, class_submissions in sorted(grouped.items()):
        # Sorting makes cluster selection deterministic.
        ordered = sorted(
            class_submissions,
            key=lambda submission: submission.worker_id,
        )

        if len(ordered) >= policy.quorum:
            has_enough_votes_to_dispute = True

        clusters: list[list[ResultSubmission]] = []

        for submission in ordered:
            matching_cluster = None

            for cluster in clusters:
                representative = cluster[0]

                if results_agree(
                    submission.result,
                    representative.result,
                    absolute_tolerance=policy.absolute_tolerance,
                    relative_tolerance=policy.relative_tolerance,
                ):
                    matching_cluster = cluster
                    break

            if matching_cluster is None:
                clusters.append([submission])
            else:
                matching_cluster.append(submission)

        for cluster in clusters:
            if len(cluster) >= policy.quorum:
                winning_clusters.append((platform_class, cluster))

    # If multiple platform classes independently reach quorum,
    # do not silently choose one.
    if len(winning_clusters) > 1:
        return ValidationDecision(
            status=ValidationStatus.DISPUTED,
            dissenting_worker_ids=tuple(sorted(seen_workers)),
        )

    if len(winning_clusters) == 1:
        platform_class, winning_cluster = winning_clusters[0]

        agreeing_ids = tuple(
            sorted(submission.worker_id for submission in winning_cluster)
        )

        dissenting_ids = tuple(
            sorted(seen_workers - set(agreeing_ids))
        )

        return ValidationDecision(
            status=ValidationStatus.ACCEPTED,
            platform_class=platform_class,
            accepted_result=winning_cluster[0].result,
            agreeing_worker_ids=agreeing_ids,
            dissenting_worker_ids=dissenting_ids,
        )

    status = (
        ValidationStatus.DISPUTED
        if has_enough_votes_to_dispute
        else ValidationStatus.PENDING
    )

    return ValidationDecision(
        status=status,
        dissenting_worker_ids=tuple(sorted(seen_workers)),
    )
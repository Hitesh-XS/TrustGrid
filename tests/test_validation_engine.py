import pytest

from validation.engine import (
    ResultSubmission,
    ValidationPolicy,
    ValidationStatus,
    results_agree,
    validate_results,
)


def submission(worker_id, result, platform_class="cpu"):
    return ResultSubmission(
        worker_id=worker_id,
        platform_class=platform_class,
        result=result,
    )


def test_empty_submissions_are_pending():
    decision = validate_results([])

    assert decision.status == ValidationStatus.PENDING


def test_two_matching_results_are_accepted():
    decision = validate_results(
        [
            submission("worker-1", {"result": 60}),
            submission("worker-2", {"result": 60}),
        ]
    )

    assert decision.status == ValidationStatus.ACCEPTED
    assert decision.accepted_result == {"result": 60}
    assert decision.agreeing_worker_ids == ("worker-1", "worker-2")
    assert decision.dissenting_worker_ids == ()


def test_one_result_is_not_enough_for_quorum():
    decision = validate_results(
        [submission("worker-1", {"result": 60})]
    )

    assert decision.status == ValidationStatus.PENDING


def test_conflicting_results_are_disputed():
    decision = validate_results(
        [
            submission("worker-1", {"result": 60}),
            submission("worker-2", {"result": 90}),
        ]
    )

    assert decision.status == ValidationStatus.DISPUTED


def test_majority_result_is_accepted():
    decision = validate_results(
        [
            submission("worker-1", {"result": 60}),
            submission("worker-2", {"result": 60}),
            submission("worker-3", {"result": 90}),
        ]
    )

    assert decision.status == ValidationStatus.ACCEPTED
    assert decision.accepted_result == {"result": 60}
    assert decision.agreeing_worker_ids == ("worker-1", "worker-2")
    assert decision.dissenting_worker_ids == ("worker-3",)


def test_different_platform_classes_do_not_share_votes():
    decision = validate_results(
        [
            submission("worker-1", {"result": 60}, "cpu"),
            submission("worker-2", {"result": 60}, "gpu"),
        ]
    )

    assert decision.status == ValidationStatus.PENDING


def test_two_platform_classes_reaching_quorum_are_disputed():
    decision = validate_results(
        [
            submission("worker-1", {"result": 60}, "cpu"),
            submission("worker-2", {"result": 60}, "cpu"),
            submission("worker-3", {"result": 60}, "gpu"),
            submission("worker-4", {"result": 60}, "gpu"),
        ]
    )

    assert decision.status == ValidationStatus.DISPUTED


def test_nested_results_are_compared():
    left = {
        "output": {
            "values": [10, 20, 30],
            "metadata": {"valid": True},
        }
    }

    right = {
        "output": {
            "values": [10, 20, 30],
            "metadata": {"valid": True},
        }
    }

    assert results_agree(left, right)


def test_numeric_tolerance_is_supported():
    assert results_agree(
        {"result": 10.0000001},
        {"result": 10.0000002},
    )


def test_numeric_difference_outside_tolerance_is_rejected():
    assert not results_agree(
        {"result": 10.0},
        {"result": 10.5},
    )


def test_boolean_is_not_treated_as_number():
    assert not results_agree(True, 1)


def test_dictionary_key_difference_is_rejected():
    assert not results_agree(
        {"result": 10},
        {"value": 10},
    )


def test_list_length_difference_is_rejected():
    assert not results_agree([1, 2], [1, 2, 3])


def test_custom_quorum():
    decision = validate_results(
        [
            submission("worker-1", {"result": 60}),
            submission("worker-2", {"result": 60}),
        ],
        policy=ValidationPolicy(quorum=3),
    )

    assert decision.status == ValidationStatus.PENDING


def test_duplicate_worker_submission_is_rejected():
    with pytest.raises(ValueError, match="more than once"):
        validate_results(
            [
                submission("worker-1", {"result": 60}),
                submission("worker-1", {"result": 60}),
            ]
        )


def test_invalid_result_type_is_rejected():
    with pytest.raises(ValueError, match="dictionary"):
        validate_results(
            [
                ResultSubmission(
                    worker_id="worker-1",
                    platform_class="cpu",
                    result=[60],
                )
            ]
        )


def test_non_finite_result_is_rejected():
    with pytest.raises(ValueError, match="valid JSON"):
        validate_results(
            [submission("worker-1", {"result": float("nan")})]
        )


def test_invalid_quorum_is_rejected():
    with pytest.raises(ValueError, match="positive integer"):
        ValidationPolicy(quorum=0)


def test_negative_tolerance_is_rejected():
    with pytest.raises(ValueError, match="non-negative"):
        ValidationPolicy(absolute_tolerance=-1)
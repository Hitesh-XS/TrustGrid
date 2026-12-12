
"""Policies for explainable worker risk scoring."""

from dataclasses import dataclass


@dataclass(frozen=True)
class FraudScoringPolicy:
    """Configurable thresholds and weights for baseline risk scoring."""

    golden_failure_weight: int = 60
    rejection_rate_weight: int = 25
    invalid_rate_weight: int = 15

    min_golden_samples: int = 5
    min_reputation_samples: int = 10
    min_execution_samples: int = 10

    golden_confidence_samples: int = 20
    reputation_confidence_samples: int = 40
    execution_confidence_samples: int = 40

    medium_risk_threshold: int = 20
    high_risk_threshold: int = 40
    critical_risk_threshold: int = 70


DEFAULT_FRAUD_POLICY = FraudScoringPolicy()

from django.db import migrations

FORWARD_SQL = """
CREATE OR REPLACE FUNCTION fraud_prevent_worker_risk_review_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'Worker risk reviews are immutable.'
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$;

CREATE TRIGGER fraud_worker_risk_review_immutable
BEFORE UPDATE OR DELETE ON fraud_workerriskreview
FOR EACH ROW
EXECUTE FUNCTION fraud_prevent_worker_risk_review_mutation();
"""


REVERSE_SQL = """
DROP TRIGGER IF EXISTS fraud_worker_risk_review_immutable
ON fraud_workerriskreview;

DROP FUNCTION IF EXISTS fraud_prevent_worker_risk_review_mutation();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("fraud", "0002_workerriskreview"),
    ]

    operations = [
        migrations.RunSQL(
            sql=FORWARD_SQL,
            reverse_sql=REVERSE_SQL,
        ),
    ]

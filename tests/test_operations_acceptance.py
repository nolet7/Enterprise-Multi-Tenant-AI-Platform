import unittest
from datetime import datetime, timezone
from uuid import UUID
from unittest.mock import patch

from platform_app.ai_telemetry import MetadataTracer, TRACE_PERMISSION
from scripts.enable_enterprise_access import validate_discovery
from scripts.operations_acceptance import quota_snapshot, sample_instances, metadata_shape, billing_discover, metric_scope, paid_probe_budget

class OperationsTests(unittest.TestCase):
    def test_paid_probe_requires_current_positive_monetary_headroom(self):
        day="2026-12-23"
        today={"period":day,"daily_budget_micros":1000000,"estimated":10,"held":20,"reconciled":30}
        totals={"monthly_budget_micros":10000000,"estimated":10,"held":20,"reconciled":30}
        summary={"month":"2026-12","today":today,"totals":totals}
        self.assertEqual(paid_probe_budget(summary,day)["daily_remaining_micros"],999940)
        for row in ({**today,"daily_budget_micros":None},{**today,"held":1000000},{**today,"period":"2026-12-22"}):
            with self.assertRaises(ValueError):
                paid_probe_budget({**summary,"today":row},day)
        with self.assertRaises(ValueError):
            paid_probe_budget({**summary,"totals":{**totals,"monthly_budget_micros":None}},day)

    def test_quota_is_daily_not_money(self):
        payload={"quota":100000,"days":[{"day":"2026-12-23","reserved":99765,"requests":34}]}
        self.assertEqual(quota_snapshot(payload,"2026-12-23")["remaining"],235)
        self.assertEqual(quota_snapshot(payload,"2026-12-24")["remaining"],100000)

    def test_metric_freshness(self):
        rows=[{"metric":{"instance":"a"},"value":[1,"42"]},{"metric":{"instance":"b"},"value":[1,"121"]}]
        self.assertEqual(sample_instances(rows),{"a":42.0})
        with self.assertRaises(ValueError):
            sample_instances([{"metric":{"instance":"x"},"value":[1,"NaN"]}])
        self.assertIn('cluster="lsk-ai"',metric_scope({"project_id":"demo","region":"us-central1","cluster_name":"lsk-ai","namespace":"lsk-platform"}))

    def test_billing_discovery_refuses_missing_or_ambiguous(self):
        with patch("scripts.operations_acceptance.command",return_value="[]"):
            self.assertFalse(billing_discover("demo-project.billing","demo")["unique_table_available"])
        import json
        item=lambda table: {"tableReference":{"projectId":"demo-project","datasetId":"billing","tableId":table}}
        with patch("scripts.operations_acceptance.command",return_value=json.dumps([item("gcp_billing_export_resource_v1_ABC"),item("unrelated")])):
            self.assertEqual(billing_discover("demo-project.billing","demo")["detailed_export_tables"],["demo-project.billing.gcp_billing_export_resource_v1_ABC"])
        with patch("scripts.operations_acceptance.command",return_value=json.dumps([item("gcp_billing_export_resource_v1_A"),item("gcp_billing_export_resource_v1_B")])):
            self.assertFalse(billing_discover("demo-project.billing","demo")["unique_table_available"])

    def test_discovery_checks_approved_endpoints_and_pkce(self):
        access={"enabled":True,"ingressClass":"private","host":"agents.internal.test","tlsSecret":"tls",
                "oidc":{"issuer":"https://id.internal.test","audience":"agents","jwksUrl":"https://id.internal.test/jwks","browserClientId":"agents",
                        "authorizationUrl":"https://id.internal.test/authorize","tokenUrl":"https://id.internal.test/token"}}
        metadata={"issuer":"https://id.internal.test","authorization_endpoint":"https://id.internal.test/authorize",
                  "token_endpoint":"https://id.internal.test/token","jwks_uri":"https://id.internal.test/jwks",
                  "response_types_supported":["code"],"code_challenge_methods_supported":["S256"]}
        self.assertFalse(validate_discovery(access,metadata,{"keys":[{"kty":"RSA","n":"abc","e":"AQAB"}]})["actual_browser_login_verified"])
        with self.assertRaises(ValueError): validate_discovery(access,{**metadata,"code_challenge_methods_supported":["plain"]},{"keys":[{"kty":"RSA"}]})
        with self.assertRaises(ValueError): validate_discovery(access,metadata,{"keys":[{"kty":"RSA","d":"private"}]})

    def test_trace_id_and_fixed_schema(self):
        class Fake:
            def __init__(self): self.events=[]
            def create_run(self,**event): self.events.append(event)
        fake=Fake()
        tracer=MetadataTracer(client=fake,enabled=True)
        try:
            started=datetime.now(timezone.utc)
            self.assertIsNone(tracer.emit({"external_allowed":False,"allowed_models":[]},started,1,0,0,True))
            ident=tracer.emit({"external_allowed":True,"allowed_models":[TRACE_PERMISSION]},started,1,0,0,True)
            tracer.queue.join()
            self.assertEqual(fake.events[0]["id"],UUID(ident))
            self.assertTrue(metadata_shape(fake.events[0]["inputs"],fake.events[0]["outputs"]))
            self.assertFalse(metadata_shape({"source_count":1,"document":"private"},fake.events[0]["outputs"]))
            self.assertFalse(metadata_shape({"source_count":True},fake.events[0]["outputs"]))
        finally:
            tracer.close()

if __name__=="__main__":
    unittest.main()

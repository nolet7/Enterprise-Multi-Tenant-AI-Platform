import unittest
from scripts.prepare_private_endpoints import validate_config, verified_ip
from scripts.run_cloud_capacity import validate as capacity_validate
from scripts.run_managed_dr_controlplane import validate_targets, verify_instance

class EnterpriseFinishTests(unittest.TestCase):
    def test_private_ip_requires_actual_internal_rule(self):
        svc={"metadata":{"annotations":{"networking.gke.io/load-balancer-type":"Internal"}},"spec":{"type":"LoadBalancer"},"status":{"loadBalancer":{"ingress":[{"ip":"10.60.0.21"}]}}}
        rules=[{"IPAddress":"10.60.0.21","loadBalancingScheme":"INTERNAL","region":"projects/p/regions/us-central1"}]
        self.assertEqual(verified_ip(svc,rules,"us-central1"),"10.60.0.21")
        with self.assertRaises(ValueError): verified_ip(svc,[],"us-central1")
        with self.assertRaises(ValueError): verified_ip(svc,rules,"us-east1")
        svc["metadata"]["annotations"]={}
        with self.assertRaises(ValueError): verified_ip(svc,rules,"us-central1")
    def test_domain_must_match_endpoint_names(self):
        i={"id_host":"id.lab.corp.test","studio_host":"agents.lab.corp.test","ingress_class":"lsk-private","ingress_namespace":"lsk-ingress","tls_secret":"keycloak-tls","database_secret":"keycloak-db","bootstrap_secret":"keycloak-bootstrap","image":"quay.io/keycloak/keycloak@sha256:"+"a"*64,"cloud_sql_connection":"ai-platform-lab-509800:us-central1:lsk-ai","proxy_image":"gcr.io/cloud-sql-connectors/cloud-sql-proxy@sha256:"+"b"*64,"service_account":"lsk-keycloak"}
        c={"domain":"lab.corp.test","zone":"lsk-enterprise-private","identity":i,"tls":{d:{"certificate":"cert","key":"key"} for d in ("identity","studio")}}
        self.assertEqual(validate_config(c),"lab.corp.test")
        with self.assertRaises(ValueError): validate_config({**c,"domain":"other.corp.test"})
    def test_sandbox_guards(self):
        with self.assertRaises(ValueError): capacity_validate("ai-platform-lab-509800","lsk-drill-test","lsk-drill-test")
        with self.assertRaises(ValueError): validate_targets("ai-platform-lab-509800","lsk-drill-src","lsk-drill-dst")
        with self.assertRaises(ValueError): validate_targets("sandbox-123456","lsk-drill-src","lsk-drill-src")
        capacity_validate("sandbox-123456","lsk-drill-test","lsk-drill-test")
        validate_targets("sandbox-123456","lsk-drill-src","lsk-drill-dst")
    def test_dr_requires_private_labeled_regional_pg(self):
        i={"state":"RUNNABLE","databaseVersion":"POSTGRES_16","settings":{"availabilityType":"REGIONAL","userLabels":{"lsk-purpose":"disposable-dr-target"},"ipConfiguration":{"ipv4Enabled":False,"privateNetwork":"net","sslMode":"ENCRYPTED_ONLY"},"backupConfiguration":{"enabled":True,"pointInTimeRecoveryEnabled":True}}}
        self.assertEqual(verify_instance(i,"target"),"net")
        with self.assertRaises(ValueError): verify_instance(i,"source")
        i["settings"]["ipConfiguration"]["ipv4Enabled"]=True
        with self.assertRaises(ValueError): verify_instance(i,"target")

if __name__=="__main__":unittest.main()

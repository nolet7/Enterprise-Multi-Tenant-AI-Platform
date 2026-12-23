import copy
import unittest
from scripts import configure_gcp_alerts as a

S={"project_id":"lab-project","region":"us-central1","cluster_name":"lsk-ai","namespace":"lsk-platform"}
CHANNEL="projects/lab-project/notificationChannels/123"

def rules():
    return {"spec":{"groups":[{"interval":"30s","rules":[
        {"alert":name,"expr":'sum(rate(platform_http_requests_total{status=~"5.."}[5m])) > 0',
         "for":"5m","labels":{"severity":"warning"},"annotations":{"summary":"Example"}}
        for name in sorted(a.ALERTS)]}]}}

class AlertTests(unittest.TestCase):
    def test_exact_five_and_scoped(self):
        rows=a.desired(S,rules(),CHANNEL)
        self.assertEqual(len(rows),5)
        for row in rows:
            c=row["conditions"][0]["conditionPrometheusQueryLanguage"]
            self.assertIn(a.metric_scope(S),c["query"])
            self.assertIn('status=~"5.."',c["query"])
            self.assertEqual(c["duration"],"300s")
            self.assertEqual(row["notificationChannels"],[CHANNEL])

    def test_invalid_inventory_fails(self):
        r=rules()
        r["spec"]["groups"][0]["rules"].pop()
        with self.assertRaises(ValueError):
            a.desired(S,r,CHANNEL)

    def test_test_expires(self):
        row=a.test_policy(S,CHANNEL,now=1000)
        c=row["conditions"][0]["conditionPrometheusQueryLanguage"]
        self.assertIn("vector(time()) < 1300",c["query"])
        self.assertEqual(row["userLabels"]["kind"],"test")

    def test_drift_and_default_duration(self):
        row=a.test_policy(S,CHANNEL,now=1000)
        existing=copy.deepcopy(row)
        existing["conditions"][0]["conditionPrometheusQueryLanguage"].pop("duration")
        self.assertTrue(a.exact_match(existing,row))
        existing["notificationChannels"]=["projects/lab-project/notificationChannels/999"]
        self.assertFalse(a.exact_match(existing,row))

    def test_read_only_channel_does_not_create(self):
        calls=[]
        def call(method,path,body=None):
            calls.append(method)
            return {}
        with self.assertRaises(ValueError):
            a.channel_for(call,"projects/lab-project",S)
        self.assertEqual(calls,["GET"])

    def test_mismatched_email_refused(self):
        existing={"name":CHANNEL,"type":"email","labels":{"email_address":"other@example.com"},
                  "userLabels":a.labels(S,"email"),"enabled":True}
        def call(method,path,body=None):
            self.assertEqual(method,"GET")
            return {"notificationChannels":[existing]}
        with self.assertRaisesRegex(ValueError,"different address"):
            a.channel_for(call,"projects/lab-project",S,"approved@example.com",create=True)

if __name__=="__main__":
    unittest.main()

import json
import os
import smtplib
import tempfile
import unittest
import urllib.error
from unittest.mock import patch, MagicMock
from pathlib import Path

import monitor as m
import qq_mail_notify as mail
import sources as s

NOW=1798502400
SOC=s.Source("thsottiaux","social","Codex","Tibo",handle="thsottiaux")
GOO=s.Source("_mohansolo","social","Antigravity","Mohan",handle="_mohansolo")
PAGE=s.Source("codex_policy","policy","Codex","policy",url="https://chatgpt.com/codex/pricing/")
NEWS=s.Source("codex_news","news","Codex","news",url="https://learn.chatgpt.com/docs/changelog")
BLOG=s.Source("ag_blog","rss","Antigravity","blog",url="https://antigravity.google/blog/rss.xml",fallback_url="https://antigravity.google/blog/")

def item(i,text,source=SOC):
    return s.Item(str(i),text,source.url or f"https://x.com/{source.handle}/status/{i}","Mon, 28 Dec 2026 23:03:00 GMT")

class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)/"state.json"
        self.config=m.Settings((SOC,GOO,PAGE,NEWS))
        self.data={SOC.id:[item(1,"We will reset again tomorrow.")],
                   GOO.id:[item(2,"Resetting Gemini quota for everyone!",GOO)],
                   PAGE.id:[item("a","Plus quota currently refreshes every 5 hours",PAGE)],
                   NEWS.id:[]}
        self.sent=[]
        self.called=[]
    def tearDown(self):
        self.temp.cleanup()
    def fetch(self,source):
        self.called.append(source.id)
        value=self.data[source.id]
        if isinstance(value,Exception):
            raise value
        return value
    def send(self,subject,body):
        self.sent.append((subject,body))
    def run_scan(self,now=NOW,**kwargs):
        return m.scan(self.path,self.config,self.fetch,self.send,now=now,**kwargs)
    def state(self,now=NOW):
        return m.read_state(self.path,self.config,now)
    def test_initial_baseline(self):
        self.assertEqual(self.run_scan(),(0,0,4))
        self.assertEqual(self.sent,[])
        self.assertTrue(all(x["initialized"] for x in self.state()["sources"].values()))
    def test_new_post_dedup(self):
        self.run_scan()
        self.data[SOC.id]+=[item(3,"We have reset the Codex quota for everyone now.")]
        self.assertEqual(self.run_scan(NOW+900),(1,0,4))
        self.assertIn("https://x.com/thsottiaux/status/3",self.sent[0][1])
        self.assertEqual(self.run_scan(NOW+1800),(0,0,4))
        self.assertEqual(len(self.sent),1)
    def test_15min_social_2h_official(self):
        self.run_scan()
        self.called.clear()
        self.assertEqual(self.run_scan(NOW+900,scheduled=True),(0,0,2))
        self.assertEqual(set(self.called),{SOC.id,GOO.id})
        self.assertEqual(self.run_scan(NOW+7200,scheduled=True),(0,0,4))
    def test_no_social_state_churn(self):
        self.run_scan()
        before=self.path.read_bytes()
        self.run_scan(NOW+900,scheduled=True)
        self.assertEqual(before,self.path.read_bytes())
    def test_policy_add_remove_and_order(self):
        self.run_scan()
        self.data[PAGE.id]=[item("b","Plus quota refreshed every 3 hours.",PAGE)]
        self.assertEqual(self.run_scan(NOW+7200),(1,0,4))
        self.assertIn("官方额度规则变化",self.sent[0][1])
        self.assertIn("不代表个人额度已实际重置",self.sent[0][1])
        self.data[PAGE.id].append(item("c","Ultra has higher quota.",PAGE))
        self.assertEqual(self.run_scan(NOW+14400),(1,0,4))
        self.data[PAGE.id].reverse()
        self.assertEqual(self.run_scan(NOW+21600),(0,0,4))
        self.data[PAGE.id].pop()
        self.assertEqual(self.run_scan(NOW+28800),(1,0,4))
    def test_dedup_cross_sources_but_not_products(self):
        self.run_scan()
        text="We have reset the Codex weekly quota for all users today."
        self.data[SOC.id].append(item(3,text))
        self.data[GOO.id].append(item(4,text,GOO))
        self.data[NEWS.id].append(item("new",text,NEWS))
        self.assertEqual(self.run_scan(NOW+900),(2,0,4))
    def test_distinct_phase_not_suppressed(self):
        self.run_scan()
        self.data[SOC.id].append(item(3,"We will reset the Codex quota tomorrow."))
        self.run_scan(NOW+900)
        self.data[NEWS.id].append(item("done","We have reset the Codex quota for everyone now.",NEWS))
        self.assertEqual(self.run_scan(NOW+1800),(1,0,4))
    def test_failure_threshold_and_recovery(self):
        self.run_scan()
        self.data[PAGE.id]=ValueError("bad page")
        self.run_scan(NOW+7200,scheduled=True)
        self.run_scan(NOW+8100,scheduled=True)
        self.assertEqual(self.sent,[])
        self.run_scan(NOW+9000,scheduled=True)
        self.assertEqual(len(self.sent),1)
        self.assertIn("连续 3 次",self.sent[0][1])
        self.run_scan(NOW+9900,scheduled=True)
        self.assertEqual(len(self.sent),1)
        self.data[PAGE.id]=[item("a","Plus quota currently refreshes every 5 hours",PAGE)]
        self.run_scan(NOW+10800,scheduled=True)
        self.assertEqual(len(self.sent),2)
        self.assertIn("数据源恢复",self.sent[1][1])
    def test_all_down_health_persists(self):
        self.run_scan()
        before=self.state()["sources"][SOC.id]["seen"]
        self.data={key:OSError("down") for key in self.data}
        for i in range(1,4):
            self.assertEqual(self.run_scan(NOW+i*900),(0,4,4))
        self.assertEqual(len(self.sent),1)
        self.assertEqual(before,self.state()["sources"][SOC.id]["seen"])
        self.assertEqual(self.state()["sources"][SOC.id]["failures"],3)
    def test_delivery_failure_preserves_checkpoint(self):
        self.run_scan()
        before=self.path.read_bytes()
        self.data[SOC.id].append(item(3,"Weekly quota increased"))
        with self.assertRaises(smtplib.SMTPException):
            m.scan(self.path,self.config,self.fetch,lambda *_: (_ for _ in ()).throw(smtplib.SMTPException("failure")),now=NOW+900)
        self.assertEqual(before,self.path.read_bytes())
        self.assertEqual(self.run_scan(NOW+900),(1,0,4))
    def test_preview_readonly(self):
        self.run_scan(preview=True)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.sent,[])
    def test_weekly_report(self):
        self.run_scan()
        self.run_scan(NOW+7*86400)
        self.assertEqual(len(self.sent),1)
        self.assertIn("每周运行报告",self.sent[0][1])
        self.run_scan(NOW+7*86400+900)
        self.assertEqual(len(self.sent),1)
    def test_migrate_v1(self):
        self.path.write_text(json.dumps({"version":1,"accounts":{SOC.id:["1"],GOO.id:["2"]}}))
        self.data[SOC.id].append(item(3,"We will reset again tomorrow."))
        self.assertEqual(self.run_scan(),(1,0,4))
        self.assertEqual(self.state()["version"],2)
        self.assertIn("1",self.state()["sources"][SOC.id]["seen"])
    def test_history_bound(self):
        cfg=m.Settings((SOC,),max_seen_per_source=100)
        seen={str(i):i for i in range(200)}
        result=m.prune_seen(seen,{"0"},cfg,200)
        self.assertEqual(len(result),100)
        self.assertIn("0",result)
    def test_filter(self):
        cases={"We will reset again tomorrow":"reset_forecast","Plus reset got a bit stuck, but done now":"reset_done",
               "Resetting Gemini quota for everyone":"reset_hint","Weekly quota increased":"increase",
               "Back to 100%":"reset_hint","Something was pressed":"reset_hint",
               "No quota reset today":None,"How to reset your password today":None,"Happy holidays!":None,
               "The weekly quota was reduced":"decrease","A new model was released":None}
        for text,expected in cases.items():
            self.assertEqual(m.classify(text),expected,text)

class SourceTests(unittest.TestCase):
    def test_social_author_filter(self):
        raw=json.dumps({"results":[{"id":"11","author":{"screen_name":"thsottiaux"},"text":"Quota reset!", "created_at":"2026-12-29T00:58:00Z"},
                                  {"id":"12","author":{"screen_name":"another"},"text":"Quota reset!"}]}).encode()
        with patch("sources.fetch_bytes",return_value=raw) as f:
            out=s.fetch_timeline(SOC)
            self.assertEqual(len(out),1)
            self.assertEqual(out[0].key,"11")
            self.assertIn("with_replies=1",f.call_args.args[0])
    def test_timeline_404_fallback_to_documented_normal_timeline(self):
        error=urllib.error.HTTPError("https://api.fxtwitter.com/",404,"Not Found",{},None)
        raw=json.dumps({"results":[{"id":"11","author":{"screen_name":"thsottiaux"},"text":"Quota reset!"}]}).encode()
        with patch("sources.fetch_bytes",side_effect=[error,error,raw]) as fetch:
            self.assertEqual(len(s.fetch_timeline(SOC)),1)
            self.assertIn("count=20&with_replies=1",fetch.call_args_list[1].args[0])
            self.assertTrue(fetch.call_args_list[2].args[0].endswith("?count=20"))
    def test_timeline_no_bypass_for_forbidden(self):
        error=urllib.error.HTTPError("https://api.fxtwitter.com/",403,"Forbidden",{},None)
        with patch("sources.fetch_bytes",side_effect=error) as fetch:
            with self.assertRaises(urllib.error.HTTPError):
                s.fetch_timeline(SOC)
            self.assertEqual(fetch.call_count,1)
    def test_policy_visible_table_rows(self):
        html=b"""<html><head><script>quota increased to infinity</script></head><body>
        <nav>Fake quota reset</nav><main><h1>Codex</h1><p>Details for personal users.</p>
        <h2>Usage limits</h2><table><tr><th>Model</th><th>Plus</th></tr>
        <tr><td>GPT-X</td><td>10-50</td></tr></table><p>Quota refreshes every five hours.</p>
        <p>See your current usage limits.</p></main><footer>Quota footer</footer></body></html>"""
        out=s.policy_items(PAGE,s.content_blocks(s.parse_page(html)))
        texts=[x.text for x in out]
        self.assertTrue(any("10-50" in t for t in texts),texts)
        self.assertFalse(any("Fake" in t or "infinity" in t or "footer" in t for t in texts))
    def test_empty_policy_does_not_look_like_deletion(self):
        with self.assertRaises(ValueError):
            s.policy_items(PAGE,[s.Block("p","Sign in to continue")])
    def test_blog_rss_and_title_fallback_same_ids(self):
        xml=b"""<rss><channel><item><title>Changes to Antigravity plans</title><link>https://antigravity.google/blog/sample/</link><description>Quota increased.</description></item></channel></rss>"""
        a=s.rss_items(BLOG,xml)
        html=b"""<main><h1>Google Antigravity blog</h1><p>Explore the latest updates and product announcements.</p><div><a href="/blog/sample/">Changes to Antigravity plans</a></div><p>More information and blog articles.</p></main>"""
        with patch("sources.fetch_bytes",return_value=html):
            b=s.blog_fallback(BLOG)
        self.assertEqual(a[0].key,b[0].key)
        self.assertEqual(m.classify(a[0].text,"rss"),"policy")
    def test_transient_retry(self):
        response=MagicMock()
        response.__enter__.return_value.read.return_value=b"ok"
        opener=MagicMock()
        opener.open.side_effect=[urllib.error.URLError("timeout"),response]
        with patch("sources.urllib.request.build_opener",return_value=opener),patch("sources.time.sleep"):
            self.assertEqual(s.fetch_bytes("https://chatgpt.com/codex/pricing/"),b"ok")
        self.assertEqual(opener.open.call_count,2)
    def test_unsafe_host_rejected(self):
        self.assertFalse(s.approved("https://chatgpt.com.evil.example/"))
        self.assertFalse(s.approved("http://chatgpt.com/"))
        with self.assertRaises(ValueError):
            s.fetch_bytes("https://example.com/")
    def test_smtp_transport(self):
        with patch.dict(os.environ,{"QQ_MAIL_ADDRESS":"123456@qq.com","QQ_MAIL_AUTH_CODE":"fake-code"},clear=True),patch.object(mail.smtplib,"SMTP_SSL") as client:
            smtp=client.return_value.__enter__.return_value
            smtp.send_message.return_value={}
            mail.send_mail("测试","中文正文")
            self.assertEqual(client.call_args.args,("smtp.qq.com",465))
            smtp.login.assert_called_once_with("123456@qq.com","fake-code")
            self.assertNotIn("fake-code",smtp.send_message.call_args.args[0].as_string())

if __name__=="__main__":
    unittest.main()

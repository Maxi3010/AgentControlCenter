import importlib.util
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.request import urlopen, Request
from urllib.error import HTTPError
from http.server import ThreadingHTTPServer

spec=importlib.util.spec_from_file_location("acc_app",Path(__file__).with_name("agent-control-center.py"))
app=importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)

class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        state=Path(self.temp.name)/"events.jsonl"
        app.record(state,"dot","Synthetic task","running","demo")
        self.server=ThreadingHTTPServer(("127.0.0.1",0),app.handler(state,{},"synthetic-test-token"))
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url=f"http://127.0.0.1:{self.server.server_port}"
    def test_api_requires_token(self):
        with self.assertRaises(HTTPError) as ctx: urlopen(self.url+"/api/state")
        self.assertEqual(ctx.exception.code,401)
        with urlopen(Request(self.url+"/api/state",headers={"Authorization":"Bearer synthetic-test-token"})) as r:
            d=json.load(r)
        self.assertEqual(d["latest"]["dot"]["task"],"Synthetic task")
        self.assertEqual(d["telemetry"],[])
    def test_local_host_only_and_charts_present(self):
        with self.assertRaises(HTTPError) as ctx:
            urlopen(Request(self.url,headers={"Host":"invalid.example"}))
        self.assertEqual(ctx.exception.code,403)
        with urlopen(self.url) as r:
            self.assertIn(b"chartView",r.read())
            self.assertIn("frame-ancestors",r.headers["Content-Security-Policy"])
if __name__=="__main__": unittest.main()

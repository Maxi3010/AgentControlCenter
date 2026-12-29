import importlib.util
import json
from pathlib import Path
import tempfile
import threading
import subprocess
import sys
from unittest.mock import patch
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
        self.assertEqual(d["usage"],{"sessions":[],"providers":[]})
    def test_local_host_only_and_charts_present(self):
        with self.assertRaises(HTTPError) as ctx:
            urlopen(Request(self.url,headers={"Host":"invalid.example"}))
        self.assertEqual(ctx.exception.code,403)
        with urlopen(self.url) as r:
            page=r.read()
            self.assertIn(b"chartView",page)
            self.assertIn(b"usage-providers",page)
            self.assertIn("frame-ancestors",r.headers["Content-Security-Policy"])
    def test_usage_view_for_selected_synthetic_source(self):
        path=Path(self.temp.name)/"claude.jsonl"
        usage={"input_tokens":100,"output_tokens":20,"cache_read_input_tokens":30,"cache_creation_input_tokens":10}
        path.write_text(json.dumps({"type":"assistant","message":{"id":"m1","usage":usage}})+"\n")
        rates={"claude":{"input_uncached":2,"output":10,"cache_read":0.2,"cache_write":3}}
        server=ThreadingHTTPServer(("127.0.0.1",0),app.handler(Path(self.temp.name)/"missing.jsonl",{"claude":[path]},"synthetic",rates))
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            url=f"http://127.0.0.1:{server.server_port}/api/state"
            with urlopen(Request(url,headers={"Authorization":"Bearer synthetic"})) as response:
                data=json.load(response)
            self.assertAlmostEqual(data["usage"]["sessions"][0]["estimate_usd"],0.000436)
            self.assertEqual(data["usage"]["providers"][0]["buckets"]["input_uncached"],100)
            self.assertNotIn(str(path),json.dumps(data))
        finally:
            server.shutdown()
            server.server_close()
    def test_record_validation_and_log_boundary(self):
        state=Path(self.temp.name)/"state.jsonl"
        with self.assertRaises(ValueError): app.record(state,"dot","bad\nline","done","demo")
        app.record(state,"dot","First","done","demo")
        record=app.record(state,"claude","Second","done","demo")
        line=(json.dumps(record,ensure_ascii=False)+"\n").encode()
        with patch.object(app,"MAX_FILE",len(line)):
            self.assertEqual(app.read_state(state)["latest"]["claude"]["task"],"Second")
        alias=Path(self.temp.name)/"alias.jsonl";alias.symlink_to(state)
        with self.assertRaises(OSError): app.record(alias,"dot","No","done","demo")
    def test_run_reports_exit_and_missing_program(self):
        state=Path(self.temp.name)/"run.jsonl"
        base=[sys.executable,str(Path(__file__).with_name("agent-control-center.py")),"--state",str(state),"run","--role","codex","--task","Synthetic","--"]
        r=subprocess.run(base+[sys.executable,"-c","raise SystemExit(7)"],capture_output=True)
        self.assertEqual(r.returncode,7)
        r=subprocess.run(base+["absent-command-acc-test"],capture_output=True)
        self.assertEqual(r.returncode,127)
        self.assertEqual(app.read_state(state)["latest"]["codex"]["status"],"failed")

if __name__=="__main__": unittest.main()

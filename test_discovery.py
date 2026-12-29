import importlib.util
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.request import urlopen, Request
from http.server import ThreadingHTTPServer
import source_discovery as sd

spec = importlib.util.spec_from_file_location("acc_app", Path(__file__).with_name("agent-control-center.py"))
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)

class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.workspace=self.root/"workspace"
        self.workspace.mkdir()
        self.logs=self.root/"logs"
        self.logs.mkdir()
    def write(self, name, cwd=None, provider="claude"):
        path=self.logs/name
        row={"cwd":str(cwd)} if provider=="claude" else {"type":"session_meta","payload":{"cwd":str(cwd)}}
        path.write_text(json.dumps(row)+"\n")
        return path
    def test_exact_metadata_and_special_files(self):
        good=self.write("good.jsonl", self.workspace)
        self.write("other.jsonl", self.root)
        self.write("missing.jsonl")
        (self.logs/"bad.jsonl").write_text("{ malformed")
        (self.logs/"symlink.jsonl").symlink_to(good)
        os.mkfifo(self.logs/"fifo.jsonl")
        (self.logs/"dirlink").symlink_to(self.root, target_is_directory=True)
        self.assertEqual([x.path for x in sd.discover(self.logs,self.workspace,"claude")],[good])
        self.assertEqual(sd.discover(self.logs,self.workspace,"codex"),[])
        self.assertEqual(sd.discover(self.root/"missing",self.workspace,"claude"),[])
    def test_codex_and_cap(self):
        for i in range(8):
            self.write(f"{i}.jsonl",self.workspace,"codex")
        self.assertEqual(len(sd.discover(self.logs,self.workspace,"codex")),sd.MAX_SESSIONS)
        with patch.object(sd,"MAX_ENTRIES",2):
            self.assertLessEqual(len(sd.discover(self.logs,self.workspace,"codex")),2)
    def test_recheck_cached_source_and_dedup(self):
        good=self.write("good.jsonl",self.workspace)
        sources=sd.DiscoverySources({"claude":[good],"codex":[],"hermes":[]},self.workspace,{"claude":self.logs})
        self.assertEqual(len(sources()["claude"]),1)
        source=sd.discover(self.logs,self.workspace,"claude")[0]
        self.write("good.jsonl",self.root)
        with self.assertRaises(ValueError): sd.open_verified(source)
    def test_http_discovery(self):
        path=self.write("good.jsonl",self.workspace)
        with path.open("a") as f:
            f.write(json.dumps({"type":"assistant","message":{"id":"m","usage":{"input_tokens":42,"cache_read_input_tokens":3,"cache_creation_input_tokens":2,"output_tokens":5},"content":[{"type":"text","text":"PRIVATE_FIXTURE"}]}})+"\n")
        sources=sd.DiscoverySources({"claude":[],"codex":[],"hermes":[]},self.workspace,{"claude":self.logs})
        rates={"claude":{"input_uncached":1,"cache_read":1,"cache_write":1,"output":1}}
        server=ThreadingHTTPServer(("127.0.0.1",0),app.handler(self.root/"events.jsonl",sources,"fixture-token",rates))
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        url=f"http://127.0.0.1:{server.server_port}/api/state"
        with urlopen(Request(url,headers={"Authorization":"Bearer fixture-token"})) as r:
            raw=r.read().decode()
        self.assertNotIn("PRIVATE_FIXTURE",raw)
        self.assertNotIn(str(self.workspace),raw)
        data=json.loads(raw)
        self.assertEqual(data["telemetry"][0]["input"],42)
        self.assertEqual(data["usage"]["sessions"][0]["buckets"]["input_uncached"],42)
        self.assertAlmostEqual(data["usage"]["providers"][0]["estimate_usd"],0.000052)
        self.assertIn("claude",data["discovery"])

    def test_strict_cwd_rejects_noncanonical_metadata(self):
        self.write("noncanonical.jsonl", str(self.workspace)+"/link/..")
        self.assertEqual(sd.discover(self.logs,self.workspace,"claude"),[])
    def test_replacement_symlink_and_fifo(self):
        good=self.write("good.jsonl",self.workspace)
        source=sd.discover(self.logs,self.workspace,"claude")[0]
        good.unlink()
        os.mkfifo(good)
        with self.assertRaises((ValueError,OSError)): sd.open_verified(source)
        good.unlink()
        target=self.root/"external.jsonl"
        target.write_text(json.dumps({"cwd":str(self.workspace)}))
        good.symlink_to(target)
        with self.assertRaises((ValueError,OSError)): sd.open_verified(source)
    def test_candidate_budget_and_header_bound(self):
        for i in range(5): self.write(f"{i}.jsonl",self.workspace)
        status={}
        with patch.object(sd,"MAX_CANDIDATES",2):
            self.assertLessEqual(len(sd.discover(self.logs,self.workspace,"claude",status=status)),2)
        self.assertTrue(status["partial"])
        for p in self.logs.iterdir(): p.unlink()
        (self.logs/"late.jsonl").write_text(("{}"+chr(10))*sd.MAX_HEADER_LINES+json.dumps({"cwd":str(self.workspace)}))
        self.assertEqual(sd.discover(self.logs,self.workspace,"claude"),[])
    def test_snapshot_status_stays_with_its_source_selection(self):
        self.write("one.jsonl",self.workspace)
        self.write("two.jsonl",self.workspace)
        sources=sd.DiscoverySources({"claude":[]},self.workspace,{"claude":self.logs})
        with patch.object(sd,"MAX_CANDIDATES",1):
            selected, status=sources.snapshot()
        self.assertTrue(status["claude"]["partial"])
        sources._expires=0
        new_selected, new_status=sources.snapshot()
        self.assertEqual(len(selected["claude"]),1)
        self.assertEqual(len(new_selected["claude"]),2)
        self.assertTrue(status["claude"]["partial"])
        self.assertFalse(new_status["claude"]["partial"])

    def test_ttl_and_refresh(self):
        sources=sd.DiscoverySources({"claude":[]},self.workspace,{"claude":self.logs})
        self.assertEqual(sources()["claude"],[])
        self.write("new.jsonl",self.workspace)
        self.assertEqual(sources()["claude"],[])
        sources._expires=0
        self.assertEqual(len(sources()["claude"]),1)

    def test_parent_replacement_and_depth_limit(self):
        nested=self.logs/"nested"
        nested.mkdir()
        good=nested/"good.jsonl"
        good.write_text(json.dumps({"cwd":str(self.workspace)}))
        source=sd.discover(self.logs,self.workspace,"claude")[0]
        with patch.object(sd,"MAX_DEPTH",0):
            self.assertEqual(sd.discover(self.logs,self.workspace,"claude"),[])
        moved=self.root/"moved"
        nested.rename(moved)
        nested.symlink_to(moved,target_is_directory=True)
        with self.assertRaises((ValueError,OSError)): sd.open_verified(source)
    def test_unauthorized_requests_do_not_discover(self):
        sources=sd.DiscoverySources({"claude":[]},self.workspace,{"claude":self.logs})
        server=ThreadingHTTPServer(("127.0.0.1",0),app.handler(self.root/"events.jsonl",sources,"fixture-token"))
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        from urllib.error import HTTPError
        with patch.object(sd,"discover") as scan:
            with self.assertRaises(HTTPError) as error: urlopen(f"http://127.0.0.1:{server.server_port}/api/state")
            self.assertEqual(error.exception.code,401)
            scan.assert_not_called()

import json
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from telemetry import claude,codex,hermes,collect

class TelemetryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
    def write(self, name, rows):
        p=self.root/name
        p.write_text("\n".join(json.dumps(row) for row in rows)+"\n")
        return p
    def test_claude_message_dedup_and_no_args(self):
        message={"id":"m1","usage":{"input_tokens":10,"output_tokens":4,"cache_read_input_tokens":7},
                 "content":[{"type":"tool_use","id":"t1","name":"Read","input":{"file_path":"SECRET"}}]}
        path=self.write("claude.jsonl",[{"type":"assistant","message":message},
                                         {"type":"assistant","message":message}])
        r=claude(path,"Session 1")
        self.assertEqual((r["input"],r["output"],r["cache_read"]),(10,4,7))
        self.assertEqual(r["tools"],{"Read":1})
        self.assertIsNone(r["trace"][0]["target"])
        self.assertNotIn("SECRET",json.dumps(r))
    def test_claude_lower_duplicate_does_not_reduce_usage(self):
        first={"type":"assistant","message":{"id":"m1","usage":{"output_tokens":10},
               "content":[{"type":"tool_use","id":"t1","name":"Read","input":{"file_path":"/tmp/Patient-Mayer.md"}}]}}
        last={"type":"assistant","message":{"id":"m1","usage":{"output_tokens":2}}}
        r=claude(self.write("partial.jsonl",[first,last]),"Session")
        self.assertEqual(r["output"],10)
        self.assertEqual(r["trace"][0]["target"],".md file")
        self.assertNotIn("Patient-Mayer",json.dumps(r))
    def test_claude_missing_usage_message_is_incomplete_but_duplicate_is_deduped(self):
        values={"input_tokens":10,"output_tokens":4,"cache_read_input_tokens":7,"cache_creation_input_tokens":2}
        def row(id,u): return {"type":"assistant","message":{"id":id,"usage":u}}
        r=claude(self.write("test.jsonl",[row("a",values),row("a",{}),row("b",{})]),"Synthetic")
        self.assertEqual(r["input"],10)
        self.assertFalse(r["usage_complete"]["input"])
        r=claude(self.write("test.jsonl",[row("a",values),row("a",{})]),"Synthetic")
        self.assertTrue(r["usage_complete"]["input"])

    def test_codex_cumulative_not_added(self):
        def row(n): return {"type":"event_msg","payload":{"type":"token_count","info":{
             "total_token_usage":{"input_tokens":n,"output_tokens":5,"cached_input_tokens":3}}}}
        path=self.write("codex.jsonl",[row(10),row(20),row(20),
         {"type":"response_item","payload":{"type":"function_call","name":"exec_command","call_id":"c1","arguments":"SECRET"}}])
        r=codex(path,"Session 1")
        self.assertEqual((r["input"],r["output"],r["cache_read"]),(20,5,3))
        self.assertEqual(r["last_tool"],"exec_command")
        self.assertEqual(r["trace"][0]["state"],"called")
        self.assertNotIn("SECRET",json.dumps(r))
    def test_hermes_read_only_totals(self):
        db=self.root/"state.db"
        with sqlite3.connect(db) as c:
            c.execute("CREATE TABLE sessions (started_at REAL,input_tokens INTEGER,output_tokens INTEGER,cache_read_tokens INTEGER,cache_write_tokens INTEGER,tool_call_count INTEGER, title TEXT)")
            c.execute("INSERT INTO sessions VALUES (1,12,6,3,2,4,'PRIVATE TITLE')")
        before=db.read_bytes()
        r=hermes(db,"Session 1")[0]
        self.assertEqual((r["input"],r["output"],r["tools"]), (12,6,{"reported tool calls":4}))
        self.assertNotIn("PRIVATE TITLE",json.dumps(r))
        self.assertEqual(before,db.read_bytes())
    def test_invalid_home_does_not_break_other_source(self):
        p=self.write("good.jsonl",[{"type":"assistant","message":{"id":"m1","usage":{"input_tokens":11}}}])
        rows=collect({"claude":[Path("~invaliduserxyz/log"),p]})
        self.assertIn("error",rows[0])
        self.assertEqual(rows[1]["input"],11)
    def test_tail_exact_line_boundary_and_empty_partial(self):
        row=json.dumps({"type":"assistant","message":{"id":"m1","usage":{"input_tokens":11}}})+"\n"
        p=self.root/"tail.jsonl";p.write_text("garbage\n"+row)
        with patch("telemetry.MAX_BYTES",len(row)):
            got=claude(p,"Session")
            self.assertEqual(got["input"],11)
            self.assertTrue(got["partial"])
        p.write_text("x"*100)
        with patch("telemetry.MAX_BYTES",10):
            self.assertTrue(claude(p,"Session")["partial"])
    def test_unavailable_source_isolated(self):
        r=collect({"claude":[self.root/"missing"]})
        self.assertIn("error",r[0])
    def test_malformed_and_deep_json_ignored(self):
        p=self.write("bad.jsonl",[])
        p.write_text("invalid\n"+"["*1500+"]"*1500+"\n")
        self.assertIsNone(claude(p,"Session 1")["input"])
        self.assertTrue(claude(p,"Session 1")["partial"])
if __name__=="__main__": unittest.main()

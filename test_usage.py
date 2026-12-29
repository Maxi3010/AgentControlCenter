import json
import tempfile
import unittest
from pathlib import Path
from usage import load_rates, normalize, usage_view

RATES={"input_uncached":2,"cache_read":0.2,"cache_write":3,"output":10}
CODEX={k:v for k,v in RATES.items() if k!="cache_write"}

class UsageTests(unittest.TestCase):
    def row(self, provider="claude", **fields):
        return {"provider":provider,"session":"Synthetic","input":100,"output":20,
                "cache_read":30,"cache_write":10,**fields}

    def test_claude_separate_buckets(self):
        r=normalize(self.row(),RATES)
        self.assertEqual(r["buckets"],{"input_uncached":100,"cache_read":30,"cache_write":10,"output":20})
        self.assertAlmostEqual(r["estimate_usd"],0.000436)

    def test_codex_cache_included_and_no_write(self):
        r=normalize(self.row("codex",cache_write=None),CODEX)
        self.assertEqual(r["buckets"]["input_uncached"],70)
        self.assertIsNone(r["buckets"]["cache_write"])
        self.assertAlmostEqual(r["estimate_usd"],0.000346)
        self.assertIsNone(normalize(self.row("codex",cache_read=150,cache_write=None),CODEX)["estimate_usd"])
        self.assertIsNone(normalize(self.row("codex"),CODEX)["estimate_usd"])

    def test_hermes_unknown_overlap(self):
        r=normalize(self.row("hermes"),RATES)
        self.assertIsNone(r["buckets"]["input_uncached"])
        self.assertIsNone(r["estimate_usd"])

    def test_missing_partial_and_unconfigured_costs(self):
        for row in (self.row(cache_read=None),self.row(partial=True),
                    self.row(usage_complete={"input":False}),self.row(error="Unavailable")):
            self.assertIsNone(normalize(row,RATES)["estimate_usd"])
        self.assertIsNone(normalize(self.row())["estimate_usd"])
        self.assertIsNone(normalize(self.row(input=True),RATES)["estimate_usd"])

    def test_aggregation_requires_every_selected_row(self):
        result=usage_view([self.row(),self.row(cache_read=None),self.row("codex",cache_write=None)],{"claude":RATES,"codex":CODEX})
        claude,codex=result["providers"]
        self.assertEqual(claude["buckets"]["output"],40)
        self.assertIsNone(claude["buckets"]["cache_read"])
        self.assertEqual(claude["unknown_estimates"],1)
        self.assertIsNone(claude["estimate_usd"])
        self.assertAlmostEqual(codex["estimate_usd"],0.000346)

    def test_aggregate_tiny_costs_without_rounding_sessions(self):
        tiny={"input_uncached":0.004,"cache_read":0.004,"output":0.004}
        rows=[self.row("codex",input=1,cache_read=0,cache_write=None,output=0)]*10
        result=usage_view(rows,{"codex":tiny})
        self.assertAlmostEqual(result["providers"][0]["estimate_usd"],0.00000004)

    def test_rate_config_explicit_and_strict(self):
        self.assertEqual(load_rates(None),{})
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"rates.json"
            p.write_text(json.dumps({"claude":RATES}))
            self.assertEqual(load_rates(p),{"claude":RATES})
            for value in ({"hermes":RATES},{"claude":{"input_uncached":2}},
                          {"claude":dict(RATES,output=float("nan"))},{"claude":dict(RATES,output=-1)},
                          {"claude":dict(RATES,output=True)}):
                p.write_text(json.dumps(value))
                with self.assertRaises(ValueError): load_rates(p)

if __name__=="__main__": unittest.main()

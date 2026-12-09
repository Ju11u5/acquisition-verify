import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/"acquisition-verify/scripts"),str(ROOT/"examples")]
from acqverify.capture import metadata_for, read_capture, require_comparable
from acqverify.eda import read_enet, verify_nets
from acqverify.planner import plan
from acqverify.schema import InputError, conversion_to_mv, read_case, write_json
from generate import NET, acquisition_mv, build_sweep, fixture_values, make_case


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)

    def load(self, doc, name="case.json"):
        path=self.root/name
        write_json(path,doc)
        return read_case(path)

    def test_real_netlist_distinguishes_wrong_pin(self):
        doc=make_case("case","stm32f103")
        self.assertEqual(verify_nets(NET,self.load(doc))["status"],"pass")
        doc["channels"][0]["net"]="ADC_C"
        info=verify_nets(NET,self.load(doc))
        self.assertEqual(info["status"],"fail")
        self.assertEqual(info["checks"][0]["actual"],"ADC_A")

    def test_duplicate_eda_terminal_is_ambiguous(self):
        raw=json.loads(NET.read_text(encoding="utf-8-sig"))
        raw["components"]["duplicate"]=next(iter(raw["components"].values()))
        p=self.root/"dup.enet"
        write_json(p,raw)
        with self.assertRaisesRegex(InputError,"Ambiguous"):
            read_enet(p)

    def test_rp_can_rotate_but_cannot_reverse_round_robin(self):
        self.load(make_case("rotated","rp2040",order="BCA"))
        with self.assertRaisesRegex(InputError,"cyclic order"):
            self.load(make_case("illegal","rp2040",order="ACB"))

    def test_adapter_requires_adc_pin_pair(self):
        d=make_case("invalid","esp32s3")
        d["channels"][0]["pin"]="GPIO6"
        with self.assertRaisesRegex(InputError,"GPIO4"):
            self.load(d)

    def test_comparison_rejects_moving_reference_or_limits(self):
        a=self.load(make_case("a","stm32f103"))
        b=make_case("b","rp2040")
        b["channels"][2]["ref_mv"]+=1
        with self.assertRaisesRegex(InputError,"reference"):
            require_comparable(a,self.load(b))
        b=make_case("b","rp2040")
        b["limits"]["max_error_mv"]+=1
        with self.assertRaisesRegex(InputError,"max_error_mv"):
            require_comparable(a,self.load(b))

    def test_ads1115_negative_nonvolatile_code_is_signed(self):
        case=self.load(make_case("ads","ads1115"))
        self.assertAlmostEqual(conversion_to_mv(case,-16),-2.0)
        self.assertAlmostEqual(conversion_to_mv(case,16384),2048.0)

    def test_esp_calibration_required(self):
        p=self.root/"raw.csv"
        p.write_text("sample,frame,t_us,channel,code\n0,0,0,A,10\n1,0,1,B,20\n")
        with self.assertRaisesRegex(InputError,"calibrated_mv"):
            read_capture(p,self.load(make_case("esp","esp32s3")))

    def test_reordered_capture_cannot_claim_good_timing(self):
        p=self.root/"bad.csv"
        p.write_text("sample,frame,t_us,channel,code\n0,0,100,A,10\n1,0,50,B,20\n")
        with self.assertRaisesRegex(InputError,"timestamp"):
            read_capture(p,self.load(make_case("f103","stm32f103")))

    def test_bench_requires_metadata_and_matches_hash(self):
        d=make_case("bench","rp2040",origin="bench")
        case=self.load(d)
        p=self.root/"bench.csv"
        p.write_text("raw values")
        with self.assertRaisesRegex(InputError,"metadata"):
            metadata_for(None,p,case)
        m=self.root/"metadata.json"
        write_json(m,{"origin":"bench","capture_sha256":"a"*64,"stimulus":d["stimulus"],"capture_id":"attempt"})
        with self.assertRaisesRegex(InputError,"capture_sha256"):
            metadata_for(m,p,case)

    def test_optimizer_exposes_impossible_frame_time(self):
        a=make_case("budget","stm32f103")
        a["period_us"]=100
        path=self.root/"sweep.csv"
        build_sweep(path,fixture_values())
        result=plan(self.load(a),path,("range-a","range-b"),3,100)
        self.assertEqual(result["reason"],"NO_PLAN_MEETS_TIME_AND_ERROR")
        self.assertIsNone(result["plan"])

    def test_optimizer_cannot_assume_missing_condition(self):
        path=self.root/"sweep.csv"
        build_sweep(path,fixture_values())
        result=plan(self.load(make_case("sweep","stm32f103")),path,("range-a","range-z"),3,10)
        self.assertEqual(result["verdict"],"unknown")

    def test_rc_solution_continuity_and_asymptote(self):
        self.assertAlmostEqual(acquisition_mv(1000,240,39000,100e-12,0),1000)
        medium=acquisition_mv(1000,240,39000,100e-12,2)
        self.assertGreater(medium,240)
        self.assertLess(medium,1000)
        self.assertAlmostEqual(acquisition_mv(1000,240,39000,100e-12,1000),240)


if __name__=="__main__":
    unittest.main()

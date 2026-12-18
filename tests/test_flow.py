from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch
from django.test import SimpleTestCase
from backend.flow_compiler import SAMPLE, compile_flow, CompileError


class FlowTests(SimpleTestCase):
    def test_counter(self):
        rust = compile_flow(SAMPLE)
        self.assertIn("let mut v_counter: i32 = 0i32;", rust)
        self.assertIn("wrapping_add", rust)
        self.assertIn("state = 1;", rust)
        other = deepcopy(SAMPLE)
        other["nodes"][0]["position"] = {"x": 700, "y": 123}
        self.assertEqual(compile_flow(other), rust)

    def test_decision_and_stop(self):
        flow = deepcopy(SAMPLE)
        flow["nodes"] += [{"id":"condition","type":"decision","data":{"condition":"counter > 5"}},
                          {"id":"end","type":"stop","data":{}}]
        flow["edges"][-1]["to"] = "condition"
        flow["edges"] += [{"from":"condition","to":"end","port":"true"},
                          {"from":"condition","to":"loop","port":"false"}]
        rust = compile_flow(flow)
        self.assertIn("state = if", rust)
        self.assertIn("loop { delay.delay_millis(1000); }", rust)

    def test_reject_invalid_graph(self):
        for mutation in ("missing","duplicate","unreachable","bad_type","bad_expr","empty_action"):
            flow = deepcopy(SAMPLE)
            if mutation == "missing": flow["edges"].pop()
            if mutation == "duplicate": flow["edges"].append(flow["edges"][0])
            if mutation == "unreachable": flow["nodes"].append({"id":"orphan","type":"stop","data":{}})
            if mutation == "bad_type": flow["nodes"][1]["type"] = "draw_sprite"
            if mutation == "bad_expr": flow["nodes"][3]["data"]["value"] = "unknown + 1"
            if mutation == "empty_action": flow["nodes"][2].update(type="action",data={"description":"draw"})
            with self.subTest(mutation=mutation), self.assertRaises(CompileError):
                compile_flow(flow)

    def test_structured_expression(self):
        flow = deepcopy(SAMPLE)
        flow["nodes"][3]["data"]["value"] = {"kind":"binary_op","op":"add",
            "left":{"kind":"var","name":"counter"},"right":{"kind":"literal","value":1}}
        self.assertEqual(compile_flow(flow),compile_flow(SAMPLE))

    def test_routes(self):
        self.assertContains(self.client.get("/"), "Flow editor")
        self.assertContains(self.client.get("/micropython/"), "ESPeditor")
        r = self.client.post("/api/flow/operation/",{"action":"generate","flow":SAMPLE},content_type="application/json")
        self.assertEqual(r.status_code,200)
        self.assertIn("match state",r.json()["rust"])

    @patch("backend.native.build")
    @patch("espeditor.list_ports.comports",return_value=[SimpleNamespace(device="COM5")])
    def test_flash_confirmation(self,ports,build):
        r = self.client.post("/api/flow/operation/",{"action":"flash","port":"COM5","flow":SAMPLE},content_type="application/json")
        self.assertEqual(r.status_code,400)
        build.assert_not_called()

    @patch("backend.native.post_flash_serial")
    @patch("backend.native.command",return_value="flashed")
    @patch("backend.native.build",return_value=("backend.firmware.elf","built"))
    @patch("espeditor.list_ports.comports",return_value=[SimpleNamespace(device="COM5")])
    def test_flash(self,ports,build,command,serial):
        r = self.client.post("/api/flow/operation/",{"action":"flash","port":"COM5","flow":SAMPLE,"confirm":True},content_type="application/json")
        self.assertEqual(r.status_code,200)
        from backend.flow_metadata import embed
        build.assert_called_once_with(embed(compile_flow(SAMPLE), SAMPLE), diagnostics=False)
        serial.assert_not_called()
        self.assertIn("COM5",command.call_args.args[0])

    @patch("backend.native.post_flash_serial",return_value="runtime")
    @patch("backend.native.command",return_value="flashed")
    @patch("backend.native.build",return_value=("backend.firmware.elf","built"))
    @patch("espeditor.list_ports.comports",return_value=[SimpleNamespace(device="COM5")])
    def test_flash_diagnostics_enabled(self,ports,build,command,serial):
        from backend.pet_flow import SAMPLE as PET
        r=self.client.post("/api/flow/operation/",{"action":"flash","port":"COM5","flow":PET,
                           "confirm":True,"diagnostics":True},content_type="application/json")
        self.assertEqual(r.status_code,200)
        self.assertTrue(build.call_args.kwargs["diagnostics"])
        serial.assert_called_once_with("COM5")
        self.assertIn("runtime",r.json()["output"])
        self.assertContains(self.client.get("/"),'id="diagnostics"')
    
    def test_optional_main_helpers(self):
        rust=compile_flow(SAMPLE)
        self.assertIn("use esp_println::println;",rust)
        self.assertIn("let delay = Delay::new();",rust)
        minimal={"version":1,"program":{"target":"esp32s3"},"variables":[],
                 "nodes":[{"id":"start","type":"start"},{"id":"loop","type":"loop_forever"}],
                 "edges":[{"from":"start","to":"loop"},{"from":"loop","to":"loop"}]}
        rust=compile_flow(minimal)
        self.assertNotIn("use esp_println::println;",rust)
        self.assertNotIn("use esp_hal::delay::Delay;",rust)
        self.assertNotIn("let delay = Delay::new();",rust)
        minimal["nodes"][1].update(type="action",data={"code":'println!("ok"); delay.delay_millis(1);'})
        rust=compile_flow(minimal)
        self.assertIn("use esp_println::println;",rust)
        self.assertIn("let delay = Delay::new();",rust)

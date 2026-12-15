from copy import deepcopy
from django.test import SimpleTestCase
from flow_compiler import compile_flow, CompileError
from flow_metadata import embed, encode, recover
from pet_flow import SAMPLE

class PetTests(SimpleTestCase):
    def test_sample(self):
        rust = compile_flow(SAMPLE)
        for text in ("segments: 5", "segment_ms: 5000", "rim_px: 8", "pet.tick()", "pet.input()", "pet.render()", "GPIO0", "GPIO47", "half_duplex_write"):
            self.assertIn(text,rust)
        self.assertIn("ESPEDITOR_FLOW",embed(rust,SAMPLE))
        self.assertEqual(recover(encode(SAMPLE))[0]["flow"],SAMPLE)

    def test_dynamic(self):
        other=deepcopy(SAMPLE)
        other["program"]["pet"].update(segments=12,segment_ms=2000)
        rust=compile_flow(other)
        self.assertIn("segments: 12",rust)
        self.assertIn("segment_ms: 2000",rust)
        self.assertIn("rim_px: 8",rust)

    def test_bad_config(self):
        for key,value in (("segments",0),("rim_px",20),("segment_ms",0),("panel","unknown")):
            other=deepcopy(SAMPLE)
            other["program"]["pet"][key]=value
            with self.assertRaises(CompileError): compile_flow(other)

    def test_catalog(self):
        self.assertEqual(self.client.get("/api/flow/catalog/").json()["pet_sample"],SAMPLE)
        self.assertContains(self.client.get("/"),"Virtual pet example")

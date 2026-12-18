"""E6 watch firmware regression checks and hardware-profile safety."""
import json
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase
from backend import native

ROOT = Path(__file__).resolve().parent.parent


class E6WatchTests(SimpleTestCase):
    def test_original_scene_is_complete_and_has_only_six_ink_colors(self):
        path = ROOT / "native_project" / "assets" / "waveshare_e6_scene.bin"
        image = path.read_bytes()
        self.assertEqual(len(image), 400 * 400 // 2)
        colors = {nibble for byte in image for nibble in (byte >> 4, byte & 15)}
        self.assertEqual(colors, {0, 1, 2, 3, 5, 6})

    def test_native_editor_can_load_watch(self):
        response = self.client.get("/api/native/watch/")
        self.assertEqual(response.status_code, 200)
        sample = response.json()
        self.assertEqual(sample["board"], "waveshare-epaper-169-e6")
        self.assertIn("WAVESHARE_E6_WATCH_V1", sample["rust"])
        self.assertIn('include_bytes!("../assets/waveshare_e6_scene.bin")', sample["rust"])
        self.assertIn("PCF85063", sample["rust"])
        self.assertIn("EXPERIMENTAL_HOLD", sample["rust"])
        self.assertIn('id="e6-watch"', self.client.get("/native/").content.decode())

    @patch("backend.native.build")
    def test_watch_must_target_e6(self, build):
        response = self.client.post("/api/native/operation/", json.dumps({
            "action": "build", "mode": "rust",
            "board": "waveshare-amoled-143",
            "text": "/* WAVESHARE_E6_WATCH_V1 */ fn main() {}",
        }), content_type="application/json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("E6 profile", response.json()["error"])
        build.assert_not_called()

    @patch("backend.native.build")
    def test_experimental_hold_only_for_watch(self, build):
        response = self.client.post("/api/native/operation/", json.dumps({
            "action": "build", "mode": "rust",
            "board": "waveshare-epaper-169-e6", "experimental_hold": True,
            "text": 'fn main() {}',
        }), content_type="application/json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("only for the E6 watch", response.json()["error"])
        build.assert_not_called()

    @patch("backend.native.build", return_value=(Path("dummy.elf"), "compiled"))
    def test_watch_build_passes_optional_feature(self, build):
        response = self.client.post("/api/native/operation/", json.dumps({
            "action": "build", "mode": "rust",
            "board": "waveshare-epaper-169-e6", "experimental_hold": True,
            "text": '/* WAVESHARE_E6_WATCH_V1 */ fn main() {}',
        }), content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(build.call_args.kwargs["e6_hold"])

    def test_source_is_preserved_without_touchscreen_dependencies(self):
        source = (ROOT / "examples" / "e6_watch.rs").read_text()
        self.assertIn("GPIO1", source)
        self.assertIn("GPIO0", source)
        self.assertIn("wait_ready", source)
        self.assertIn("read_byte", source)
        self.assertNotIn("touchscreen", source.lower())

    def test_clock_centered_in_round_panel(self):
        source = (ROOT / "examples" / "e6_watch.rs").read_text()
        self.assertIn("CLOCK_X: usize = (W - CLOCK_W) / 2", source)
        self.assertIn("CLOCK_Y: usize = (H - CLOCK_H) / 2", source)
        self.assertIn("digit(frame, CLOCK_X+192, CLOCK_Y+12", source)

    @patch("backend.native.build", return_value=(Path("dummy.elf"), "compiled"))
    def test_dropdown_watch_disables_hold(self, build):
        response = self.client.post("/api/native/operation/", json.dumps({
            "action": "build", "example": "e6-watch",
            "board": "waveshare-epaper-169-e6",
        }), content_type="application/json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(build.call_args.kwargs.get("e6_hold", False))

    def test_vendor_startup_clear_and_spi_framing(self):
        source = (ROOT / "examples" / "e6_watch.rs").read_text()
        self.assertIn("epd.clear_white()", source)
        self.assertIn("self.write_byte(0x11)", source)
        self.assertIn("self.select(chip);\n                self.write_byte(value);\n                self.deselect();", source)
        self.assertIn("self.delay.delay_micros(1)", source)

    def test_flow_watch_explicitly_disables_hold_experiment(self):
        source = (ROOT / "templates" / "flow.html").read_text()
        self.assertIn("example:'e6-watch',experimental_hold:false", source)
        watch = (ROOT / "examples" / "e6_watch.rs").read_text()
        self.assertIn("const HOLD_NIBBLE: u8 = 7;", watch)

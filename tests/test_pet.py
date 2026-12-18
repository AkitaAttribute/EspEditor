from copy import deepcopy
from django.test import SimpleTestCase
from backend.flow_compiler import compile_flow, CompileError
from backend.flow_metadata import embed, encode, recover
from backend.pet_flow import SAMPLE, migrate_flow

class PetTests(SimpleTestCase):
    def test_sample(self):
        rust = compile_flow(SAMPLE)
        for text in ("segments: 5", "segment_ms: 5000", "rim_px: 8", "pet.tick()", "pet.input()", "pet.render()", "GPIO0", "GPIO47", "half_duplex_write"):
            self.assertIn(text,rust)
        self.assertIn("ESPEDITOR_FLOW",embed(rust,SAMPLE))
        self.assertEqual(recover(encode(SAMPLE))[0]["flow"],SAMPLE)

    def test_dynamic(self):
        other=deepcopy(SAMPLE)
        next(n for n in other["nodes"] if n["type"]=="pet_config")["data"].update(segments=12,segment_ms=2000)
        rust=compile_flow(other)
        self.assertIn("segments: 12",rust)
        self.assertIn("segment_ms: 2000",rust)
        self.assertIn("rim_px: 8",rust)

    def test_bad_config(self):
        for key,value in (("segments",0),("rim_px",20),("segment_ms",0),("panel","unknown"),("face_mode","invalid")):
            other=deepcopy(SAMPLE)
            next(n for n in other["nodes"] if n["type"]=="pet_config")["data"][key]=value
            with self.assertRaises(CompileError): compile_flow(other)

    def test_catalog(self):
        self.assertEqual(self.client.get("/api/flow/catalog/").json()["pet_sample"],SAMPLE)
        self.assertContains(self.client.get("/"),"Virtual pet example")


    def test_single_config_and_legacy_migration(self):
        legacy=deepcopy(SAMPLE)
        node=legacy["nodes"].pop()
        legacy["program"]["pet"]=node["data"]
        self.assertEqual(compile_flow(legacy),compile_flow(SAMPLE))
        self.assertEqual(migrate_flow(legacy),SAMPLE)
        duplicate=deepcopy(SAMPLE)
        duplicate["nodes"].append(dict(node,id="extra_config"))
        with self.assertRaises(CompileError): compile_flow(duplicate)
        invalid=deepcopy(SAMPLE)
        invalid["edges"].append({"from":"config","to":"time","port":"next"})
        with self.assertRaises(CompileError): compile_flow(invalid)
        self.assertContains(self.client.get("/"),"Apply configuration")

    def test_dma_alignment_api(self):
        rust = compile_flow(SAMPLE)
        for buffer in ("rd", "rx", "td", "tx"):
            self.assertIn("DmaAlignedMut::new(" + buffer + ").unwrap()", rust)
        self.assertIn(".with_buffers(rx_buf,tx_buf)", rust)


    def test_display_startup_diagnostics_and_commands(self):
        rust = compile_flow(SAMPLE)
        self.assertIn("spi.write(DataMode::Single,0x02,u32::from(cmd)<<8,data)", rust)
        self.assertIn("self.cs.set_low()", rust)
        self.assertIn("self.cs.set_high()", rust)
        self.assertLess(rust.index("command(&mut spi,0x51,&[0xff])"), rust.index("hw.render()"))
        self.assertIn("[pet] Initial frame transmitted", rust)
        self.assertIn("[pet] Alive:", rust)


    def test_controller_probe_and_manual_override(self):
        rust=compile_flow(SAMPLE)
        self.assertIn("read_register(spi,0xda)",rust)
        self.assertIn("Some(0x86)",rust)
        self.assertIn("Some(0xff)",rust)
        self.assertIn("following Waveshare default CO5300 path",rust)
        self.assertIn("Startup display test: red, green, blue, white, black",rust)
        self.assertIn("strip(&mut self.spi,y,rows,self.co5300,",rust)
        self.assertIn("co5300: true}, false);",rust)
        override=deepcopy(SAMPLE)
        next(n for n in override["nodes"] if n["type"]=="pet_config")["data"]["panel"]="force_sh8601"
        self.assertIn("co5300: false}, true);",compile_flow(override))


    def test_startup_rgb_cycle_before_game(self):
        rust=compile_flow(SAMPLE)
        for color in ('("RED",0xf800u16)', '("GREEN",0x07e0)', '("BLUE",0x001f)', '("WHITE",0xffff)', '("BLACK",0x0000)'):
            self.assertIn(color,rust)
        start=rust.index('for (index,(name,color)) in')
        end=rust.index('Startup color cycle completed',start)
        block=rust[start:end]
        self.assertIn('strip(&mut spi,y,rows',block)
        self.assertIn('cycle_start+200*(index as u64+1)',block)
        self.assertIn('delay.delay_millis(deadline.saturating_sub(now()) as u32);',block)
        self.assertNotIn('delay.delay_millis(1000);',block)
        self.assertLess(end,rust.index('let mut game=Game::new'))

    def test_reference_co5300_transport(self):
        rust=compile_flow(SAMPLE)
        self.assertIn("let cs=Output::new(p.GPIO9,Level::High",rust)
        self.assertNotIn(".with_cs(p.GPIO9)",rust)
        self.assertIn("command(spi,0x2c,&[]);",rust)
        self.assertIn("spi.write(DataMode::Quad,0x32,0x003c00,pixels)",rust)
        self.assertIn("command(&mut spi,0xfe,&[0x00]);",rust)
        self.assertIn("command(&mut spi,0x58,&[0x00]);",rust)

    def test_pet_status_indicators_and_calibrated_adc(self):
        rust=compile_flow(SAMPLE)
        for text in ("GPIO4","AdcCalCurve","Attenuation::_11dB",
                     "adc.read_oneshot(pin)", "total*3", "sample_battery(time)",
                     "button:self.button_drawn",
                     "self.touch_indicator.sample(self.touch_edge.held(),time)",
                     "overlay.dirty_strip", "battery_pixel", "PowerStatus::External"):
            self.assertIn(text,rust)

    def test_fast_input_during_delay_and_render(self):
        rust=compile_flow(SAMPLE)
        for text in ("pet.wait_ms", "time.saturating_sub(last)<5",
                     "self.button_edge.sample(down,time)", "self.touch_edge.sample(touched,time)",
                     "self.touch_edge.missing_report()", "remaining.min(5)",
                     "let frame=self.frame;", "self.last=Some(frame);",
                     "self.touch_indicator.take_pending()", "self.touch_indicator.presented(now())"):
            self.assertIn(text,rust)
        render=rust.split("pub fn render(&mut self) {",1)[1]
        self.assertIn("for y in (0..W).step_by(ROWS) {\n            self.input();",render)

    def test_pet_main_does_not_emit_unused_helpers(self):
        rust=compile_flow(SAMPLE)
        header=rust.split("mod pet_logic",1)[0]
        main=rust.split("#[esp_hal::main]",1)[1]
        self.assertNotIn("use esp_println::println;",header)
        self.assertNotIn("use esp_hal::delay::Delay;",header)
        self.assertNotIn("let delay = Delay::new();",main)
        self.assertIn("pet.wait_ms",main)
        # The hardware module still owns its own required imports.
        self.assertIn("use esp_println::println;",rust)

    def test_physical_indicator_tracks_raw_button_without_hold(self):
        rust=compile_flow(SAMPLE)
        self.assertIn("if down!=self.button_drawn {self.draw_button(down);}",rust)
        self.assertNotIn("button_indicator:",rust)
        self.assertNotIn("button_pending",rust)
        self.assertIn("self.button_edge.sample(down,time)",rust)
        self.assertIn("touch:self.touch_indicator.visible(time)",rust)
        self.assertIn("region(&mut self.spi,x0,y0,SIDE,SIDE,self.co5300,&pixels)",rust)
        self.assertIn("let live_overlay=Overlay{button:self.button_drawn,selection:self.selector_drawn,unlock:self.unlock_drawn,..overlay}",rust)
        input_body=rust.split("pub fn input(&mut self) {",1)[1].split("fn apply_comfort",1)[0]
        self.assertLess(input_body.index("if down!=self.button_drawn"),input_body.index("time.saturating_sub(last)<5)"))

    def test_clockwise_pulse_uses_direct_pixel_scale_sweep(self):
        rust=compile_flow(SAMPLE)
        self.assertIn("libm::atan2f(dx,-dy)",rust)
        self.assertIn("sweep_chunks(span,radius)",rust)
        self.assertIn("self.sweep_ring(old,frame,cfg)",rust)
        self.assertIn("region(&mut self.spi,x0,y0,width,rows,self.co5300,",rust)
        self.assertIn("pixel_slot==slot && (angle<=b || index==chunks)",rust)
        self.assertNotIn("PULSE_STEPS",rust)
        self.assertNotIn("pulse_step",rust)
        self.assertNotIn("pulse_rows",rust)
        sweep=rust.split("fn sweep_ring(",1)[1].split("pub fn render",1)[0]
        self.assertIn("self.input();",sweep)
        self.assertNotIn("delay_millis",sweep)

    def test_low_poly_face_mode_and_legacy_flows(self):
        rust=compile_flow(SAMPLE)
        self.assertIn("face_3d: true",rust)
        self.assertIn("self.head_mesh.rebuild(pose,mood,rotation,dog,stretch)",rust)
        self.assertIn("self.head_mesh.raster_strip",rust)
        self.assertIn("self.head_drag.sample(point)",rust)
        self.assertIn("let mut report=[0u8;5]",rust)
        self.assertIn("if cfg.face_3d && !full {continue;}",rust)
        other=deepcopy(SAMPLE)
        data=next(n for n in other["nodes"] if n["type"]=="pet_config")["data"]
        data["face_mode"]="classic"
        self.assertIn("face_3d: false",compile_flow(other))
        del data["face_mode"]
        self.assertIn("face_3d: true",compile_flow(other))

    def test_low_poly_dog_mode(self):
        other=deepcopy(SAMPLE)
        data=next(n for n in other["nodes"] if n["type"]=="pet_config")["data"]
        data["face_mode"]="low_poly_dog"
        rust=compile_flow(other)
        self.assertIn("face_3d: true, dog_face: true",rust)
        self.assertIn("if dog {m.dog(mood);return;}",rust)
        self.assertIn("fn dog(&mut self,mood:Mood)",rust)
        self.assertIn("self.head_drag.sample(point)",rust)
        self.assertIn("face_3d: true, dog_face: false",compile_flow(SAMPLE))
        data["face_mode"]="classic"
        self.assertIn("face_3d: false, dog_face: false",compile_flow(other))

    def test_stretch_face_mode(self):
        other=deepcopy(SAMPLE)
        data=next(n for n in other["nodes"] if n["type"]=="pet_config")["data"]
        data["face_mode"]="stretch_face"
        rust=compile_flow(other)
        self.assertIn("face_3d: true, dog_face: false, stretch_face: true",rust)
        self.assertIn("self.stretch.sample(point,time)",rust)
        self.assertIn("if stretchy {HeadPose::default()}",rust)
        self.assertIn("self.stretch.visual(now())",rust)
        self.assertIn("self.last_stretch!=stretch",rust)
        self.assertIn("self.rotate(self.deform(a))",rust)
        self.assertIn("HEAD_STRETCH_SIDE:usize=246",rust)
        self.assertIn("stretch_face: false",compile_flow(SAMPLE))

    def test_stretch_face_is_dinosaur_mesh(self):
        rust=compile_flow(SAMPLE)
        self.assertIn("if stretch.is_some() {m.dinosaur(mood);return;}",rust)
        self.assertIn("fn dinosaur(&mut self,mood:Mood)",rust)
        self.assertIn("const MAX_TRIANGLES:usize=384",rust)
        self.assertIn("struct Point {x:i16,y:i16,z:i16}",rust)
        self.assertNotIn("fn cartoon_details",rust)

    def test_physical_hold_face_selection(self):
        rust=compile_flow(SAMPLE)
        for text in ("SELECT_HIDDEN_MS:u64=1000","SELECT_DRAW_MS:u64=2000",
                     "self.selector.button(self.button_edge.held(),time)",
                     "self.selector.touch(point,touched)", "self.selector.progress(time)",
                     "self.game.config.set_face_mode(mode)", "if !inhibit && self.game.config.face_3d",
                     "selection_pixel(lx,ly,self.selector_drawn)", "self.draw_status_rect(212,372,42,42",
                     "if mode_dirty && !full {self.clear_face();}", "self.last_mode=Some(mode)"):
            self.assertIn(text,rust)

    def test_status_layout_and_classic_face_orientation(self):
        rust=compile_flow(SAMPLE)
        for text in ("BUTTON_RECT:(usize,usize,usize,usize)=(106,82,24,24)",
                     "TOUCH_RECT:(usize,usize,usize,usize)=(336,82,24,24)",
                     "BATTERY_RECT:(usize,usize,usize,usize)=(208,46,52,24)",
                     "hit(BUTTON_RECT)", "hit(TOUCH_RECT)", "hit(BATTERY_RECT)",
                     "physical_rect(x,y,w,h,cfg.rotation)",
                     "indicator_pixel(lx,ly,BUTTON_X,down,AMBER)",
                     "classic_glyph_cell(x,y)",
                     "let face_half=if cfg.rotation==90 || cfg.rotation==270 {42}else{66}"):
            self.assertIn(text,rust)

    def test_renderer_reuses_static_memory(self):
        rust=compile_flow(SAMPLE)
        for text in ("static RENDER_PIXELS:ConstStaticCell", "static HEAD_MESH:ConstStaticCell",
                     "static HEAD_PIXELS:ConstStaticCell", "static HEAD_DEPTH:ConstStaticCell",
                     "let solid=RENDER_PIXELS.take()", "head_mesh:HEAD_MESH.take()",
                     "self.head_mesh.rebuild(pose,mood,rotation,dog,stretch)",
                     "self.head_mesh.raster_strip(y,rows,self.head_pixels,self.head_depth)",
                     "[pet] Initial background transmitted", "[pet] Initial head mesh ready",
                     "[pet] Input polling enabled; runtime ready"):
            self.assertIn(text,rust)
        self.assertNotIn("let mut pixels=[0u8;BYTES]",rust)
        hardware=rust.split("mod pet_hardware {",1)[1]
        self.assertNotIn("let mesh=HeadMesh::new",hardware)

    def test_runtime_peripheral_deadlines_and_watchdog(self):
        rust=compile_flow(SAMPLE)
        for text in ("SoftwareTimeout::Transaction(Duration::from_millis(8))",
                     "BusTimeout::BusCycles(1024)", "let deadline=now().saturating_add(8)",
                     "Err(nb::Error::WouldBlock) if now()<deadline",
                     "TimerGroup::new(p.TIMG0).wdt", "MwdtStage::Stage0,Duration::from_millis(5000)",
                     "self.finish_render(render_start)", "self.watchdog.feed()",
                     "reset_reason(Cpu::ProCpu)", "i2c_errors={} adc_errors={}"):
            self.assertIn(text,rust)
        self.assertNotIn("adc.read_blocking(pin)",rust)
        body=rust.split("pub fn input(&mut self) {",1)[1].split("fn selection_action",1)[0]
        self.assertNotIn("watchdog.feed()",body)

    def test_pet_logging_is_compile_time_optional(self):
        rust=compile_flow(SAMPLE)
        self.assertIn('if cfg!(feature = "pet-diagnostics") { println!',rust)
        self.assertIn('pet_log!("[pet] Alive:',rust)
        self.assertIn('pet_log!("[pet] Supply',rust)
        self.assertNotIn('println!("[pet]',rust)
        self.assertIn("self.watchdog.feed()",rust)
        self.assertIn("SoftwareTimeout::Transaction",rust)

import sys
import threading
import time
import uuid
from unittest.mock import patch
from django.test import SimpleTestCase, RequestFactory
from django.http import JsonResponse
from backend import operation_progress as p
from backend.flow_compiler import SAMPLE


class ProgressTests(SimpleTestCase):
    def test_live_subprocess_output(self):
        ident=uuid.uuid4().hex
        seen=threading.Event()
        release=threading.Event()
        @p.track
        def view(request):
            p.report("preparing", "Compiling Rust")
            seen.set()
            release.wait(5)
            result=p.run_live([sys.executable, "-u", "-c",
                "import sys; print('Compiling example'); print('diagnostic', file=sys.stderr); print('Writing 50%',end='\\r',flush=True)"], timeout=15, kind="cargo")
            self.assertEqual(result.returncode,0)
            return JsonResponse({"ok":True})
        request=RequestFactory().post("/",HTTP_X_OPERATION_ID=ident)
        thread=threading.Thread(target=view,args=(request,))
        thread.start()
        try:
            self.assertTrue(seen.wait(5))
            status=self.client.get("/api/progress/"+ident+"/").json()
            self.assertEqual(status["state"],"running")
            self.assertIn("preparing",status["output"])
        finally:
            release.set()
            thread.join(20)
        self.assertFalse(thread.is_alive())
        status=self.client.get("/api/progress/"+ident+"/").json()
        self.assertEqual(status["state"],"success")
        self.assertIn("Compiling example",status["output"])
        self.assertIn("diagnostic",status["output"])
        self.assertIn("Writing 50%",status["output"])

    def test_validation_failure_visible(self):
        ident=uuid.uuid4().hex
        r=self.client.post("/api/flow/operation/",{"action":"build","flow":{}},
            content_type="application/json",HTTP_X_OPERATION_ID=ident)
        self.assertEqual(r.status_code,400)
        status=self.client.get("/api/progress/"+ident+"/").json()
        self.assertEqual(status["state"],"failed")
        self.assertIn("ERROR",status["output"])

    def test_flash_stage_classification(self):
        self.assertEqual(p.classify("Writing at 0x10000... (32 %)","flash"),"Writing firmware")
        self.assertEqual(p.classify("Hash of data verified.","flash"),"Verifying flash")
        self.assertEqual(p.classify(" Downloaded foo v1","cargo"),"Downloading / resolving dependencies")

    def test_page_controls(self):
        self.assertContains(self.client.get("/"),"operation-detail")
        self.assertContains(self.client.get("/"),"Copy log")

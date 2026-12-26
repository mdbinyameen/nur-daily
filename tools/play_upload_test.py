import contextlib
import io
import tempfile
import unittest
from pathlib import Path

import play_upload


class PlayUploadTest(unittest.TestCase):
    def test_dry_run_validates_track_and_bundle_without_network(self):
        with tempfile.TemporaryDirectory() as directory:
            bundle = Path(directory) / "app.aab"
            bundle.write_bytes(b"test")
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                play_upload.upload("app.nur.daily", bundle, 48, "beta", Path(directory) / "missing.json", True)
            self.assertIn("versionCode 48 track beta", output.getvalue())

    def test_rejects_unknown_track(self):
        with self.assertRaisesRegex(RuntimeError, "Unsupported Play track"):
            play_upload.upload("app.nur.daily", Path("missing.aab"), 48, "canary", Path("missing.json"), True)

    def test_watch_has_its_own_track_and_a_second_run_is_harmless(self):
        tracks = {"tracks": [{"track": "qa", "releases": [{"versionCodes": ["61"]}]}, {"track": "wear:qa"}]}
        sent = []

        def fake(url, token, method="GET", body=None, content_type=None):
            sent.append((method, url))
            if url.endswith("/tracks"):
                return tracks
            return {"id": "1", "versionCode": 62}

        originals = play_upload.request, play_upload.access_token
        play_upload.request, play_upload.access_token = fake, lambda path: "t"
        try:
            with tempfile.NamedTemporaryFile() as bundle, contextlib.redirect_stdout(io.StringIO()) as output:
                play_upload.upload("app.nur.daily", bundle.name, 61, "internal", "none")
                self.assertIn("already on qa", output.getvalue())
                self.assertFalse(any(method == "PUT" for method, _ in sent))
                play_upload.upload("app.nur.daily", bundle.name, 62, "internal", "none", watch=True)
                tracks["tracks"][1]["track"] = "wear:internal"
                play_upload.upload("app.nur.daily", bundle.name, 62, "internal", "none", watch=True)
                self.assertTrue(any(method == "PUT" and url.endswith("/tracks/wear%3Ainternal") for method, url in sent))
                tracks["tracks"].pop()
                with self.assertRaisesRegex(RuntimeError, "It lists: qa"):
                    play_upload.upload("app.nur.daily", bundle.name, 62, "internal", "none", watch=True)
            self.assertIn(("PUT", play_upload.API_ROOT + "/applications/app.nur.daily/edits/1/tracks/wear%3Aqa"), sent)
        finally:
            play_upload.request, play_upload.access_token = originals
        with self.assertRaisesRegex(RuntimeError, "Unsupported"):
            play_upload.upload("app.nur.daily", "x", 62, "alpha", "none", watch=True)

    def test_unreviewed_app_falls_back_to_a_draft_release(self):
        sent = []

        def fake(url, token, method="GET", body=None, content_type=None):
            sent.append((url, body))
            if url.endswith(":commit") and b"completed" in sent[-2][1]:
                raise RuntimeError("Google Play API 400: Only releases with status draft may be created on draft app.")
            return {}

        original, play_upload.request = play_upload.request, fake
        try:
            self.assertEqual(play_upload.publish("root", "1", "track", "t", "internal", "55"), "draft")
        finally:
            play_upload.request = original


if __name__ == "__main__":
    unittest.main()

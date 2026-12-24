import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("VIZIO_HOST", "192.0.2.10")
os.environ.setdefault("VIZIO_TOKEN", "test")
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

import slideshow
import home_redirect


class SlideshowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.drives = root / "drives"
        self.drives.mkdir()
        self.photos = self.drives / "TV photos"
        self.photos.mkdir()
        Image.new("RGB", (80, 50), "red").save(self.photos / "photo.png")
        (self.photos / "fake.jpg").write_text("<html>not an image</html>")
        (self.drives / "elsewhere").mkdir()
        Image.new("RGB", (10, 10)).save(self.drives / "elsewhere" / "private.png")
        (self.photos / "link.jpg").symlink_to(self.drives / "elsewhere" / "private.png")
        self.config = root / "state" / "settings.json"
        self.patch = patch.multiple(slideshow, ROOT=self.drives, STATE=self.config,
                                    TOKEN="test-token", ALLOWED_SMB={"192.0.2.55"})
        self.patch.start()
        slideshow.cache.update(config=None, photos={}, expires=0)
        app = FastAPI()
        app.include_router(slideshow.router)
        self.client = TestClient(app)
        self.auth = {"Authorization": "Bearer test-token"}

    def tearDown(self):
        self.client.close()
        self.patch.stop()
        self.tmp.cleanup()

    def save(self, **kwargs):
        payload = dict(kind="mounted", folder="TV photos", enabled=True)
        payload.update(kwargs)
        return self.client.post("/api/settings/slideshow", json=payload, headers=self.auth)

    def test_disabled_by_default(self):
        self.assertEqual(self.client.get("/api/slideshow").json()["enabled"], False)

    def test_settings_auth(self):
        self.assertEqual(self.client.get("/api/settings/slideshow").status_code, 401)
        self.assertEqual(self.client.get("/api/settings/folders").status_code, 401)
        self.assertEqual(self.client.post("/api/settings/slideshow", json={}).status_code, 401)

    def test_connect_selected_folder_and_photo(self):
        r = self.save()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["photo_count"], 2) # malformed input skipped during rendering
        manifest = self.client.get("/api/slideshow").json()
        self.assertEqual(len(manifest["photos"]), 2)
        photos = [self.client.get(p) for p in manifest["photos"]]
        self.assertEqual(sorted(p.status_code for p in photos), [200, 404])
        valid = next(p for p in photos if p.status_code == 200)
        self.assertEqual(valid.headers["content-type"], "image/jpeg")
        self.assertEqual(Image.open(io.BytesIO(valid.content)).size, (80, 50))
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("TV photos", str(manifest))
        self.assertNotIn("private.png", str(manifest))

    def test_path_traversal_and_symlink(self):
        for folder in ["../", "/etc", "TV photos/../elsewhere", "a\\b"]:
            self.assertEqual(self.save(folder=folder).status_code, 400)
        self.assertEqual(self.client.get("/api/settings/folders",params={"folder":".."},headers=self.auth).status_code,400)
        self.assertEqual(self.client.get("/api/slideshow/photo/"+"a"*64).status_code,404)

    def test_folder_list_and_source_replacement(self):
        self.assertEqual(self.client.get("/api/settings/folders",headers=self.auth).json()["folders"],
                         ["TV photos", "elsewhere"])
        self.assertEqual(self.save().status_code,200)
        old = set(self.client.get("/api/slideshow").json()["photos"])
        self.assertEqual(self.save(folder="elsewhere").status_code,200)
        self.assertEqual(len(self.client.get("/api/slideshow").json()["photos"]),1)
        for p in old:
            self.assertEqual(self.client.get(p).status_code,404)

    def test_bad_smb_host(self):
        self.assertEqual(self.save(kind="smb",host="127.0.0.1",share="photos").status_code,400)

    def test_smb_connection_mock_and_password_not_returned(self):
        with patch.object(slideshow,"scan",return_value=["one.jpg"]):
            self.assertEqual(self.save(kind="smb", host="192.0.2.55", share="Photos", username="viewer",
                                       password="not-public").status_code,200)
            source = self.client.get("/api/settings/slideshow",headers=self.auth).json()["source"]
            self.assertTrue(source["password_saved"])
            self.assertNotIn("password",source)
            self.assertNotIn("not-public",str(source))
            self.assertEqual(slideshow.smb_path(slideshow.read_settings(),"one.jpg"),
                             r"\\192.0.2.55\Photos\TV photos\one.jpg")
            self.assertEqual(self.save(kind="smb",host="192.0.2.55",share="Photos",username="viewer").status_code,200)
            self.assertEqual(slideshow.read_settings().password,"not-public")

    def test_disabling_and_disconnected_drive(self):
        self.assertEqual(self.save().status_code,200)
        with patch.object(slideshow,"scan",side_effect=OSError):
            self.assertEqual(self.client.get("/api/slideshow").json()["photos"],[])
        self.assertEqual(self.save(enabled=False).status_code,200)
        self.assertFalse(self.client.get("/api/slideshow").json()["enabled"])

    def test_casting_does_not_redirect(self):
        self.assertEqual(home_redirect.identify_application({"APP_ID":"1","NAME_SPACE":5}),"other")
        self.assertEqual(home_redirect.identify_application({"APP_ID":"1","NAME_SPACE":4,"MESSAGE":"bundles/home"}),"vizio_home")


if __name__ == "__main__":
    unittest.main()

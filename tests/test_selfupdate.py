# -*- coding: utf-8 -*-
from __future__ import print_function
import hashlib, io, json, os, shutil, subprocess, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from src import selfupdate as s
from src.sources import SourceError
import test_engine


class SelfUpdate(unittest.TestCase):
	def setUp(self):
		self.d = tempfile.mkdtemp()
		self.plugin = os.path.join(self.d, "installed"); os.mkdir(self.plugin)
		self.write("installed/plugin.py", 'VERSION = "1.3.0"\n')
		self.old = os.environ["PATH"], s.DOWNLOAD_DIR
		os.mkdir(self.d + "/bin"); os.environ["PATH"] = self.d + "/bin:" + self.old[0]
		s.DOWNLOAD_DIR = self.d
		# instead of opkg: takes the version from the "package"
		self.write("bin/opkg", '#!/bin/sh\n[ "$1" = install ] || exit 1\ngrep -q broken "$2" && { echo "cannot install"; exit 0; }\ncp "$2" %s/plugin.py\n' % self.plugin)
		os.chmod(self.d + "/bin/opkg", 0o755)
		self.web = test_engine.Case("test_folder"); self.web.d = self.d
		self.url = self.web.serve() + "version.json"
	def tearDown(self):
		self.web.server.shutdown(); self.web.server.server_close()
		os.environ["PATH"], s.DOWNLOAD_DIR = self.old
		shutil.rmtree(self.d)
	def write(self, name, body):
		with io.open(os.path.join(self.d, name), "wb") as f: f.write(body.encode("utf-8"))
	def publish(self, body, **change):
		self.write("p_1.3.1.ipk", body)
		package = {"file": "p_1.3.1.ipk", "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest()}
		package.update(change)
		self.write("version.json", json.dumps({"version": "1.3.1", "changes": "- x", "packages": {"ipk": package}}))
	def test_versions(self):
		self.assertTrue(s.is_newer("1.10.0", "1.9.9")); self.assertTrue(s.is_newer("1.3.1", "1.3.0"))
		self.assertFalse(s.is_newer("1.3.0", "1.3.0")); self.assertFalse(s.is_newer("1.2.9", "1.3.0"))
	def test_update(self):
		self.publish('VERSION = "1.3.1"\n')
		info = s.check(self.url)
		self.assertEqual((info["version"], info["changes"]), ("1.3.1", "- x"))
		self.assertEqual(s.install(info, self.plugin), "1.3.1")
		self.assertEqual(s.installed_version(self.plugin), "1.3.1")
		self.assertFalse(os.path.exists(self.d + "/piconupdater_new.ipk"))
	def test_damaged_package_is_not_installed(self):
		self.publish('VERSION = "1.3.1"\n', sha256="0" * 64)
		self.assertRaises(SourceError, s.install, s.check(self.url), self.plugin)
		self.assertEqual(s.installed_version(self.plugin), "1.3.0")
	def test_failed_installation(self):
		self.publish('VERSION = "1.3.1" # broken\n')
		self.assertRaises(SourceError, s.install, s.check(self.url), self.plugin)
	def test_bad_information(self):
		self.publish("x", file="../../etc/x.ipk"); self.assertRaises(SourceError, s.check, self.url)
		self.write("version.json", "<html>"); self.assertRaises(SourceError, s.check, self.url)
		self.assertRaises(SourceError, s.check, self.url + "x")

if __name__ == "__main__":
	unittest.main()

# -*- coding: utf-8 -*-
# Update of the plugin itself from its GitHub repository. No Enigma2 imports here.
from __future__ import absolute_import, division, print_function

import hashlib
import json
import os
import re
import subprocess

from .i18n import _
from .sources import Http, SourceError, text, urljoin

VERSION_URL = "https://raw.githubusercontent.com/bzyk83/Bzyk83-Picon-Updater/main/paczki/version.json"
MAX_PACKAGE = 5 * 1024 * 1024
DOWNLOAD_DIR = "/tmp"


def number(version):
	return tuple(int(x) for x in re.findall(r"\d+", version)[:4])


def is_newer(version, installed):
	return number(version) > number(installed)


def http():
	# the package is installed with root rights, so its server is always verified,
	# whatever the settings for picons say
	return Http(True, strict=True)


def check(url=VERSION_URL):
	"""{"version", "changes", "url", "sha256"} of the newest package for this system."""
	kind = "ipk" if uses_opkg() else "deb"
	try:
		data = json.loads(text(http().read(url, 65536)))
		package = data["packages"][kind]
		version, name, digest = data["version"], package["file"], package["sha256"]
		if not re.match(r"^\d+(\.\d+){1,3}$", version) or not re.match(r"^[A-Za-z0-9._-]+\.%s$" % kind, name) or not re.match(r"^[0-9a-f]{64}$", digest):
			raise ValueError("wrong data")
	except (ValueError, KeyError, TypeError):
		raise SourceError(_("The information about the newest version is damaged."))
	return {"version": version, "changes": data.get("changes") or u"", "url": urljoin(url, name), "sha256": digest}


def uses_opkg():
	return any(os.path.exists(os.path.join(folder, "opkg")) for folder in os.environ.get("PATH", "/usr/bin:/bin").split(":") + ["/usr/bin"])


def installed_version(folder=None):
	"""Version in the files on the disk; after an update it differs from the running one."""
	try:
		with open(os.path.join(folder or os.path.dirname(os.path.abspath(__file__)), "plugin.py"), "rb") as f:
			match = re.search(r'^VERSION = "([^"]+)"', text(f.read()), re.M)
		return match.group(1) if match else ""
	except (IOError, OSError):
		return ""


def install(info, folder=None):
	data = http().read(info["url"], MAX_PACKAGE)
	if hashlib.sha256(data).hexdigest() != info["sha256"]:
		raise SourceError(_("The downloaded package is damaged. Try again in a few minutes."))
	opkg = uses_opkg()
	path = os.path.join(DOWNLOAD_DIR, "piconupdater_new." + ("ipk" if opkg else "deb"))
	try:
		with open(path, "wb") as f:
			f.write(data)
		process = subprocess.Popen(["opkg", "install", path] if opkg else ["dpkg", "-i", path],
			stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
		output = text(process.communicate()[0]).strip()
	except (IOError, OSError) as err:
		raise SourceError(_("The installation failed: %s") % err)
	finally:
		if os.path.exists(path):
			os.remove(path)
	# opkg may end with 0 without having installed anything, so look at the files
	if installed_version(folder) != info["version"]:
		raise SourceError(_("The installation failed: %s") % (output[-400:] or process.returncode))
	return info["version"]

# -*- coding: utf-8 -*-
# Picon sources: online repository (index.json), a ZIP (URL or local) or a folder.
# No Enigma2 imports here, so the module can be tested on a PC. Python 2.7 and 3.
from __future__ import absolute_import, division, print_function

import io
import json
import os
import re
import ssl
import struct
import sys
import tempfile
import time
import zlib

try:
	import zipfile
except ImportError:  # some slim images ship Python without this module
	zipfile = None

try:
	from urllib.request import Request, urlopen
	from urllib.parse import urljoin, urlsplit, quote
	from urllib.error import HTTPError, URLError
except ImportError:
	from urllib2 import Request, urlopen, HTTPError, URLError
	from urlparse import urljoin, urlsplit
	from urllib import quote

from .i18n import _

PY2 = sys.version_info[0] == 2
USER_AGENT = "Mozilla/5.0 (Enigma2) PiconUpdater"
TIMEOUT = 30
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
MAX_PICON = 4 * 1024 * 1024
MAX_INDEX = 8 * 1024 * 1024
TAIL = 256 * 1024
MERGE_GAP = 128 * 1024  # fewer, larger requests: public servers limit their number
MAX_CHUNK = 1024 * 1024

SIZE_RE = re.compile(r"(?<!\d)(\d{2,4})\s?[xX]\s?(\d{2,4})(?!\d)")
SAT_RE = re.compile(r"^\d{1,3}([.,_]\d)?\s?[EWew]$|^(dvb-?[tc]2?|iptv|sat|satellite|picons?|pikony|streams?)$", re.I)
PROVIDER_RE = re.compile(r"^\s*(nadawcy|nadawca|providers?|piconprov)(?![a-z0-9])[\s\-_]*", re.I)


class SourceError(Exception):
	pass


class Cancelled(Exception):
	pass


def text(value):
	if isinstance(value, bytes):
		try:
			return value.decode("utf-8")
		except UnicodeDecodeError:
			return value.decode("cp1250", "replace")
	return value


def fs(path):
	"""Path as UTF-8 bytes: Enigma2 often runs without a locale, where names like 'Kanał' fail."""
	if isinstance(path, bytes):
		return path
	return path.encode("utf-8") if PY2 else path.encode("utf-8", "surrogateescape")


def is_url(address):
	return address.lower().startswith(("http://", "https://"))


def png_size(head):
	if len(head) >= 24 and head[:8] == PNG_MAGIC and head[12:16] == b"IHDR":
		return struct.unpack(">II", head[16:24])
	return None


# ------------------------------------------------------------------ HTTP

class Http(object):
	def __init__(self, verify=True, strict=False):
		self.verify = verify
		self.strict = strict  # the setting for picons doesn't apply

	def open(self, url, headers=None):
		parts = urlsplit(url)
		url = parts._replace(path=quote(fs(parts.path), safe="/%:@+,;=~!$&'()*"), fragment="").geturl()
		request = Request(str(url), headers=dict(headers or {}, **{"User-Agent": USER_AGENT}))
		kwargs = {"timeout": TIMEOUT}
		if url.lower().startswith("https") and not self.verify and hasattr(ssl, "_create_unverified_context"):
			kwargs["context"] = ssl._create_unverified_context()
		try:
			return urlopen(request, **kwargs)
		except HTTPError as err:
			raise SourceError(_("Server answered with error %s: %s") % (err.code, url))
		except (URLError, ssl.SSLError, EnvironmentError) as err:
			reason = str(getattr(err, "reason", err))
			if "CERTIFICATE" in reason.upper():
				if self.strict:
					raise SourceError(_("The HTTPS certificate cannot be verified. Check the clock of the receiver or install the new version by hand."))
				raise SourceError(_("The HTTPS certificate cannot be verified. Check the clock of the receiver or turn off certificate checking in the settings."))
			raise SourceError(_("No connection with the server: %s") % reason)

	def read(self, url, limit):
		response = self.open(url)
		try:
			data = response.read(limit + 1)
		except Exception as err:
			raise SourceError(_("No connection with the server: %s") % err)
		finally:
			response.close()
		if len(data) > limit:
			raise SourceError(_("The file is too big: %s") % url)
		return data


class RangeFile(io.RawIOBase):
	"""Remote file read in pieces, so that a big archive needn't be downloaded."""

	def __init__(self, http, url):
		io.RawIOBase.__init__(self)
		self.http = http
		self.url = url
		self.pos = 0
		self.chunks = []  # [(start, bytes)]
		self.downloaded = 0
		response = http.open(url, {"Range": "bytes=0-0"})
		try:
			match = re.match(r"bytes 0-0/(\d+)$", response.info().get("Content-Range") or "")
			self.ranges = response.getcode() == 206 and match is not None
			self.size = int(match.group(1)) if self.ranges else 0
		finally:
			response.close()
		if self.ranges and self.size:
			start = max(0, self.size - TAIL)
			self.tail = (start, self._get(start, self.size))

	def _get(self, start, end):
		error = None
		for attempt in range(4):
			if attempt:
				time.sleep(2 * attempt)
			try:
				response = self.http.open(self.url, {"Range": "bytes=%d-%d" % (start, end - 1)})
				try:
					total = (response.info().get("Content-Range") or "").rpartition("/")[2]
					if response.getcode() != 206 or total != str(self.size):
						raise SourceError(_("The archive on the server has just changed. Try again."))
					data = response.read(end - start + 1)
				finally:
					response.close()
				if len(data) == end - start:
					self.downloaded += len(data)
					return data
				error = SourceError(_("Incomplete download."))
			except SourceError as err:
				error = err
			except Exception as err:
				error = SourceError(_("No connection with the server: %s") % err)
		raise error

	def prefetch(self, start, end):
		self.chunks = [(start, self._get(start, min(end, self.size)))]

	def readable(self):
		return True

	def seekable(self):
		return True

	def tell(self):
		return self.pos

	def seek(self, offset, whence=0):
		self.pos = max(0, offset + (0, self.pos, self.size)[whence])
		return self.pos

	def read(self, count=-1):
		end = self.size if count is None or count < 0 else min(self.size, self.pos + count)
		start = self.pos
		if end <= start:
			return b""
		self.pos = end
		for base, data in self.chunks + [self.tail]:
			if base <= start and end <= base + len(data):
				return data[start - base:end - base]
		return self._get(start, end)

	def readinto(self, buf):
		data = self.read(len(buf))
		buf[:len(data)] = data
		return len(data)


# ------------------------------------------------------------------ files in a set

class Entry(object):
	__slots__ = ("stem", "size", "_crc", "ref", "reader")

	def __init__(self, stem, size, crc, ref, reader):
		self.stem = stem[:-4] if stem.lower().endswith(".png") else stem  # "name.png.png" happens
		self.size = size
		self._crc = crc
		self.ref = ref
		self.reader = reader

	@property
	def crc(self):
		if self._crc is None:
			self._crc = file_crc(self.ref)
		return self._crc


def file_crc(path):
	value = 0
	with open(fs(path), "rb") as f:
		while True:
			block = f.read(65536)
			if not block:
				return value & 0xffffffff
			value = zlib.crc32(block, value)


class FolderReader(object):
	downloaded = 0

	def read_many(self, entries, cancelled=lambda: False):
		for entry in entries:
			if cancelled():
				raise Cancelled()
			with open(fs(entry.ref), "rb") as f:
				yield entry, f.read(MAX_PICON)

	def head(self, entry):
		with open(fs(entry.ref), "rb") as f:
			return f.read(24)

	def close(self):
		pass


class ZipReader(object):
	def __init__(self, http, address, temp_dir=None, progress=None):
		if zipfile is None:
			raise SourceError(_("Python has no zipfile module. Install the package python3-compression (or python-zlib and python-compression)."))
		self.temp = None
		self.remote = None
		if is_url(address):
			remote = RangeFile(http, address)
			if remote.ranges:
				self.remote = handle = remote
			else:
				self.temp = handle = download_temp(http, address, temp_dir, progress)
		else:
			try:
				self.temp = handle = open(fs(address), "rb")
			except EnvironmentError as err:
				raise SourceError(_("Cannot open the file: %s") % err)
		try:
			self.zip = zipfile.ZipFile(handle, "r")
		except zipfile.BadZipfile:
			self.close()
			raise SourceError(_("This is not a valid ZIP file: %s") % address)
		except EnvironmentError as err:
			self.close()
			raise SourceError(_("Cannot open the file: %s") % err)
		self.infos = self.zip.infolist()
		offsets = sorted(set(i.header_offset for i in self.infos))
		self.ends = dict(zip(offsets, offsets[1:] + [getattr(self.zip, "start_dir", offsets[-1] if offsets else 0)]))

	@property
	def downloaded(self):
		return self.remote.downloaded if self.remote else 0

	def files(self):
		"""[(path, info)] of picons; symbolic links lead to their target."""
		result, links, by_path = [], [], {}
		for info in self.infos:
			name = info.filename
			if PY2 and isinstance(name, bytes):
				name = text(name)
			by_path[name] = info
			if not name.lower().endswith(".png"):
				continue
			if (info.external_attr >> 28) == 0xA:
				links.append((name, info))
			else:
				result.append((name, info))
		if links:
			targets = {}
			for name, info in links:
				targets[id(info)] = name
			for info, data in self._read([i for _n, i in links], lambda: False):
				name = targets[id(info)]
				target = os.path.normpath(os.path.join(os.path.dirname(name), text(data)))
				if target in by_path and (by_path[target].external_attr >> 28) != 0xA:
					result.append((name, by_path[target]))
		return result

	def _read(self, infos, cancelled):
		infos = sorted(infos, key=lambda i: i.header_offset)
		index = 0
		while index < len(infos):
			stop = index + 1
			if self.remote:
				start = infos[index].header_offset
				end = self.ends[start]
				while stop < len(infos):
					offset = infos[stop].header_offset
					if offset - end > MERGE_GAP or self.ends[offset] - start > MAX_CHUNK:
						break
					end = max(end, self.ends[offset])
					stop += 1
				if cancelled():
					raise Cancelled()
				self.remote.prefetch(start, end)
			for info in infos[index:stop]:
				if cancelled():
					raise Cancelled()
				if info.file_size > MAX_PICON:
					continue
				try:
					yield info, self.zip.read(info)
				except (zipfile.BadZipfile, zlib.error, RuntimeError, NotImplementedError) as err:
					raise SourceError(_("Damaged file in the archive: %s") % err)
			index = stop

	def read_many(self, entries, cancelled=lambda: False):
		wanted = {}
		for entry in entries:
			wanted.setdefault(id(entry.ref), []).append(entry)
		infos = [group[0].ref for group in wanted.values()]
		for info, data in self._read(infos, cancelled):
			for entry in wanted[id(info)]:
				yield entry, data

	def head(self, entry):
		for _entry, data in self.read_many([entry]):
			return data[:24]
		return b""

	def close(self):
		if getattr(self, "zip", None):
			self.zip.close()
		if self.temp:
			self.temp.close()
			self.temp = None


def download_temp(http, url, temp_dir, progress):
	"""For servers which cannot send a part of a file."""
	response = http.open(url)
	try:
		size = int(response.info().get("Content-Length") or 0)
		folder = None
		for candidate in ("/tmp", temp_dir):
			if candidate and os.path.isdir(fs(candidate)):
				stat = os.statvfs(fs(candidate))
				if stat.f_bavail * stat.f_frsize > (size or 50 * 1024 * 1024) + 20 * 1024 * 1024:
					folder = candidate
					break
		if folder is None:
			raise SourceError(_("Not enough free space to download the archive (%d MB).") % (size // 1048576))
		target = tempfile.TemporaryFile(dir=fs(folder))
		done = 0
		try:
			while True:
				block = response.read(65536)
				if not block:
					break
				target.write(block)
				done += len(block)
				if progress:
					progress(done, size)
			if size and done != size:
				raise SourceError(_("Incomplete download."))
		except SourceError:
			target.close()
			raise
		except Cancelled:
			target.close()
			raise
		except Exception as err:
			target.close()
			raise SourceError(_("Download failed: %s") % err)
		target.seek(0)
		return target
	finally:
		response.close()


# ------------------------------------------------------------------ library = all sets of a source

class PiconSet(object):
	def __init__(self, author, size, style, entries=None, url=None, updated="", provider=False):
		self.author = author
		self.size = size
		self.style = style
		self.entries = entries
		self.url = url
		self.updated = updated
		self.provider = provider  # logos of providers, not of channels

	@property
	def key(self):
		return (self.author, self.size, self.style)

	def label(self):
		return " / ".join(x for x in self.key if x) or _("whole collection")


def split_path(folder):
	"""'Collection/Author/220x132/black/13.0E' -> names up to the size, names after it, size.
	Folders of satellites are left out."""
	size = ""
	before, after = [], []
	for part in [p.strip() for p in folder.replace("\\", "/").split("/") if p.strip() not in ("", ".")]:
		match = SIZE_RE.search(part)
		if match:
			size = "%dx%d" % (int(match.group(1)), int(match.group(2)))
			part = (part[:match.start()] + part[match.end():]).strip(" -_.()[]")
		if part and not SAT_RE.match(part):
			(after if size else before).append(part)
	return before, after, size


def without_provider(folder):
	"""Path without the folder which marks logos of providers, and whether there was one."""
	parts = folder.replace("\\", "/").split("/")
	rest = [PROVIDER_RE.sub("", part) for part in parts]
	return "/".join(rest), rest != parts


def group_sets(files, make_entry):
	"""Finds authors, sizes and styles in the folder names of a collection."""
	folders = {}
	for path, ref in files:
		folder, _sep, name = path.replace("\\", "/").rpartition("/")
		if name.startswith(".") or "__MACOSX" in folder:
			continue
		folders.setdefault(folder, []).append((name, ref))
	providers = dict((folder, without_provider(folder)) for folder in folders)
	parsed = dict((folder, split_path(providers[folder][0])) for folder in folders)
	# drop leading folders which all sets share (the name of the archive), but not the author
	starts = [before for before, _after, _size in parsed.values()]
	common = 0
	while starts and min(len(p) for p in starts) > common + 1 and len(set(p[common] for p in starts)) == 1:
		common += 1
	sets = {}
	for folder in sorted(folders):
		before, after, size = parsed[folder]
		parts = before[common:] + after
		entries = [make_entry(name[:-4], ref) for name, ref in sorted(folders[folder], key=lambda x: x[0])]
		if not size:
			dimensions = png_size(entries[0].reader.head(entries[0]))
			size = "%dx%d" % dimensions if dimensions else ""
		key = (parts[0] if parts else "", size, " ".join(parts[1:]), providers[folder][1])
		if key not in sets:
			sets[key] = PiconSet(key[0], key[1], key[2], [], provider=key[3])
		sets[key].entries.extend(entries)
	return [sets[key] for key in sorted(sets)]


class Library(object):
	def __init__(self, address, verify=True, temp_dir=None, progress=None):
		self.address = text(address).strip()
		self.http = Http(verify)
		self.temp_dir = temp_dir
		self.progress = progress
		self.readers = {}
		self.name = ""
		self.sets = []
		self.providers = []  # sets with logos of providers
		if not self.address:
			raise SourceError(_("Choose the picon source first."))
		try:
			self._load()
		except Exception:
			self.close()
			raise

	def _load(self):
		if os.path.isdir(fs(self.address)) and not is_url(self.address):
			self._load_folder()
		elif self.address.lower().split("?")[0].endswith(".zip"):
			if not is_url(self.address) and not os.path.isfile(fs(self.address)):
				raise SourceError(_("There is no such file: %s") % self.address)
			self.sets = self._zip_sets(self.address)
		elif is_url(self.address):
			self._load_index()
		else:
			raise SourceError(_("There is no such file or folder: %s") % self.address)
		self.providers += [s for s in self.sets if s.provider]
		self.sets = [s for s in self.sets if not s.provider]
		if not self.sets and not self.providers:
			raise SourceError(_("No picons were found in the source."))

	def _zip_sets(self, address):
		reader = self._reader(address)
		return group_sets(reader.files(), lambda stem, info: Entry(stem, info.file_size, info.CRC & 0xffffffff, info, reader))

	def _reader(self, address):
		if address not in self.readers:
			self.readers[address] = ZipReader(self.http, address, self.temp_dir, self.progress)
		return self.readers[address]

	def _load_folder(self):
		reader = FolderReader()
		files = []
		for folder, _dirs, names in os.walk(fs(self.address)):
			for name in names:
				path = text(os.path.join(folder, name))
				if path.lower().endswith(".png") and os.path.isfile(fs(path)):
					files.append((os.path.relpath(path, self.address), path))
		self.sets = group_sets(files, lambda stem, path: Entry(stem, os.path.getsize(fs(path)), None, path, reader))

	def _load_index(self):
		url = self.address
		if not url.lower().split("?")[0].endswith(".json"):
			url = url.rstrip("/") + "/index.json"
		try:
			index = json.loads(text(self.http.read(url, MAX_INDEX)))
			if index.get("format") != 1:
				raise SourceError(_("This repository needs a newer version of the plugin."))
			self.name = index.get("name") or ""
			# "providers" is a list of its own, because versions up to 1.3 would give these logos to channels
			for key in ("sets", "providers"):
				for item in index[key] if key == "sets" else index.get(key) or []:
					link = urljoin(url, item["url"])
					if not is_url(link):
						continue
					self.sets.append(PiconSet(item.get("author") or "", item.get("size") or "", item.get("style") or "", None, link,
						item.get("updated") or "", key == "providers"))
		except (ValueError, KeyError, TypeError, AttributeError):
			raise SourceError(_("The address does not lead to a picon repository: %s") % url)

	def load_set(self, picon_set):
		"""Contents of a set, read only when it is needed."""
		if picon_set.entries is None:
			reader = self._reader(picon_set.url)
			entries = []
			for path, info in reader.files():
				stem = path.replace("\\", "/").rpartition("/")[2][:-4]
				if stem and not stem.startswith("."):
					entries.append(Entry(stem, info.file_size, info.CRC & 0xffffffff, info, reader))
			picon_set.entries = entries
		return picon_set.entries

	def find(self, author, size, style, provider=False):
		for picon_set in self.providers if provider else self.sets:
			if picon_set.key == (text(author), text(size), text(style)):
				return picon_set
		return None

	def others(self, chosen):
		"""Sets of the same size, the same style first: they fill the gaps."""
		result = [s for s in self.sets if s.size == chosen.size and s is not chosen]
		return sorted(result, key=lambda s: (s.style != chosen.style, s.author != chosen.author))

	@property
	def downloaded(self):
		return sum(r.downloaded for r in self.readers.values())

	def close(self):
		for reader in self.readers.values():
			try:
				reader.close()
			except Exception:
				pass
		self.readers = {}

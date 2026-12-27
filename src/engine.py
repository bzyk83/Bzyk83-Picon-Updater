# -*- coding: utf-8 -*-
# Matching of channels with picons and the update itself. No Enigma2 imports here.
from __future__ import absolute_import, division, print_function

import glob
import io
import json
import os
import re
import time
import unicodedata

from .i18n import _
from .sources import Cancelled, Library, SourceError, PNG_MAGIC, file_crc, fs, text

E2_DIR = "/etc/enigma2"
STATE_FILE = "/etc/enigma2/piconupdater.json"
LOG_FILE = "/tmp/piconupdater.log"
MISSING_FILE = "/tmp/piconupdater_missing.txt"
RESERVE = 3 * 1024 * 1024

REF_RE = re.compile(r"^[0-9A-Fa-f]+(_[0-9A-Fa-f]+){9}$")
QUALITY_RE = re.compile(r"(fhd|uhd|hd|sd|4k|hevc|h265|raw)+$")
# other names of the same channel, without the quality at the end
ALIASES = {
	"natgeowild": "nationalgeographicwild",
	"natgeo": "nationalgeographic",
	"natgeopeople": "nationalgeographicpeople",
	"canalplus": "canalpluspremium",
	"crimeinvestigation": "polsatcrimeandinvestigation",
	"crimeplusinvestigation": "polsatcrimeandinvestigation",
	"crimeandinvestigation": "polsatcrimeandinvestigation",
	"cipolsat": "polsatcrimeandinvestigation",
	"tvn24biznesiswiat": "tvn24bis",
	"tvtrwam": "trwam",
	"mango24": "mango",
	"polsatviasathistory": "viasathistory",
	"polsatviasatexplore": "viasatexplore",
	"polsatviasatnature": "viasatnature",
	"polsatjimjam": "jimjam",
	"kanalzero": "kanalzerotv",
}
ALIASES.update([(value, key) for key, value in list(ALIASES.items()) if value not in ALIASES])
# names of providers in the lists of channels -> the logo
PROVIDER_ALIASES = {
	"canalplus": ("cyfraplus", "ncplus", "n", "nplatforma", "platforman", "itineovision", "platformacanalplus", "canalpluspolska", "canalpluspoland"),
	"polsatbox": ("cyfrowypolsat", "polsatcyfrowy", "cyfrowypolsatsa", "polsat"),
	"magentatv": ("magentatvpoland", "magentatvpolska", "tmobile", "tmobilepolska"),
	"pilotwp": ("wppilot", "pilot", "wp"),
	"tvpvod": ("vodtvp",),
	"rakutentv": ("rakuten",),
	"sweettv": ("sweet",),
	"vantagetelevision": ("vantage", "vantagetv"),
}
PROVIDER_ALIASES = dict((alias, logo) for logo, aliases in PROVIDER_ALIASES.items() for alias in aliases)
# lists of the skin HD Glass17: "part of the address,name"
IPTV_PROVIDERS = ("my_iptvprov.list", "enigma2/my_iptvprov.list", "iptvprov.list", "enigma2/iptvprov.list")
SUFFIXES = ("tv", "polska", "poland", "international")
PREFIX_RE = re.compile(r"^\s*[\[(|]?\s*[A-Z]{2,3}\s*[\])|:]+\s*|^\s*[A-Z]{2}\s+-\s+")


# ------------------------------------------------------------------ names

def enigma_name(name):
	"""Name of a picon file in the way the Picon renderer of Enigma2 builds it."""
	name = unicodedata.normalize("NFKD", text(name)).encode("ascii", "ignore").decode("ascii").lower()
	return re.sub("[^a-z0-9]", "", name.replace("&", "and").replace("+", "plus").replace("*", "star"))


def full_name(name):
	return enigma_name(text(name).replace(u"\u0142", "l").replace(u"\u0141", "L"))


def name_keys(name):
	"""Candidates from the most exact one: 'PL: TVP 1 FHD' -> pltvp1fhd, tvp1fhd, tvp1hd, tvp1."""
	keys = []
	name = text(name)
	short = PREFIX_RE.sub("", name)
	for variant in (name, short):
		for key in (full_name(variant), enigma_name(variant)):
			base = QUALITY_RE.sub("", key)
			for candidate in (key, base + "hd" if base else "", base):
				if candidate and candidate not in keys:
					keys.append(candidate)
	# last of all other spellings: Trwam = TV Trwam, Biznes24 = Biznes24 TV
	base = QUALITY_RE.sub("", full_name(short))
	others = [ALIASES[base]] if base in ALIASES else []
	if len(base) > 3:
		others += [base + suffix for suffix in SUFFIXES] + ["tv" + base]
		others += [base[:-len(suffix)] for suffix in SUFFIXES if base.endswith(suffix) and len(base) - len(suffix) > 3]
		if base.startswith("tv") and len(base) > 5 and not base.startswith(("tvn", "tvp")):
			others.append(base[2:])
	for other in others:
		for candidate in (other + "hd", other, other + "4k"):
			if candidate not in keys:
				keys.append(candidate)
	if len(base) > 3 and base + "4k" not in keys:
		keys.append(base + "4k")
	return keys


# ------------------------------------------------------------------ channels

class Channel(object):
	def __init__(self, ref, name=""):
		fields = (ref.split(":") + ["0"] * 10)[:10]
		self.fields = [f.upper() or "0" for f in fields]
		self.name = name

	@property
	def file(self):
		return "_".join(self.fields)

	@property
	def has_ids(self):
		return any(f.strip("0") for f in self.fields[3:7])

	@property
	def core(self):
		return core_key(self.fields)

	def target(self):
		if self.has_ids:
			return self.file
		return enigma_name(self.name)  # all such streams share one reference, only the name differs


def core_key(fields):
	"""SID, TSID, ONID and namespace, without the service type and the sub-network."""
	try:
		sid, tsid, onid, namespace = [int(f, 16) for f in fields[3:7]]
	except ValueError:
		return None
	if not sid or not namespace:
		return None
	return (sid, tsid, onid, namespace >> 16)


def read_lines(path):
	try:
		with io.open(fs(path), "rb") as f:
			return text(f.read()).splitlines()
	except (IOError, OSError):
		return []


def read_lamedb(folder=E2_DIR, provider=False):
	"""{core key: name of the channel or of its provider} from lamedb (version 4) or lamedb5."""
	names = {}
	lines = read_lines(os.path.join(folder, "lamedb"))
	if lines and "/5/" not in lines[0]:
		try:
			start = lines.index("services") + 1
		except ValueError:
			start = len(lines)
		for i in range(start, len(lines) - 1, 3):
			if lines[i] == "end":
				break
			parts = lines[i].split(":")
			if len(parts) >= 5:
				key = core_key(["1", "0", "1", parts[0], parts[2], parts[3], parts[1]])
				if key:
					names[key] = provider_name(lines[i + 2]) if provider and i + 2 < len(lines) else lines[i + 1]
		return names
	for line in lines or read_lines(os.path.join(folder, "lamedb5")):
		if line.startswith("s:"):
			head, _sep, rest = line[2:].partition(',"')
			parts = head.split(":")
			if len(parts) >= 5:
				key = core_key(["1", "0", "1", parts[0], parts[2], parts[3], parts[1]])
				if key:
					names[key] = provider_name(rest.rpartition('"')[2]) if provider else rest.partition('"')[0]
	return names


def provider_name(line):
	"""'p:Canal+,c:0000b1' -> 'Canal+'"""
	return line.partition("p:")[2].split(",")[0].strip()


def read_providers(folder=E2_DIR, etc="/etc"):
	"""Names of providers from lamedb and from the list which the skin HD Glass17 has for streams."""
	names = set(read_lamedb(folder, True).values())
	for path in IPTV_PROVIDERS:
		for line in read_lines(os.path.join(etc, path)):
			if line.count(",") == 1:
				names.add(line.split(",")[1].strip())
	names.discard("")
	return sorted(names)


def provider_file(name):
	"""Name of the file in the way skins with piconProv build it: 'Canal+' -> 'CANAL+'."""
	name = "".join(c for c in text(name) if 31 < ord(c) < 128 and c not in ",()").strip().upper()
	return "" if "/" in name or name.startswith(".") else name


def read_channels(radio=False, folder=E2_DIR, names=None):
	"""Channels of the bouquets which are really in use (nested ones too)."""
	names = names or {}
	channels, seen_files, seen = [], set(), set()

	def walk(path):
		if path in seen_files:
			return
		seen_files.add(path)
		current = None
		for line in read_lines(path):
			line = line.strip()
			if line.startswith("#SERVICE"):
				current = None
				ref = line[8:].lstrip(": ").strip()
				bouquet = re.search(r'FROM BOUQUET "([^"]+)"', ref)
				if bouquet:
					walk(os.path.join(folder, os.path.basename(bouquet.group(1))))
					continue
				parts = ref.split(":", 11)
				if len(parts) < 10:
					continue
				try:
					flags = int(parts[1])
				except ValueError:
					continue
				if flags & 64 or flags & 7 == 7:  # marker or folder
					continue
				# some streams have the name right after the address: "...:0:http%3a//x:Name"
				name = parts[11] if len(parts) > 11 else ""
				current = Channel(":".join(parts[:10]), name.strip())
				if not current.name:
					current.name = names.get(current.core, "")
				channels.append(current)
			elif line.startswith("#DESCRIPTION") and current is not None:
				current.name = line[12:].lstrip(": ").strip() or current.name

	for kind in ["tv"] + (["radio"] if radio else []):
		main = os.path.join(folder, "bouquets." + kind)
		if os.path.isfile(main):
			walk(main)
		else:
			for path in sorted(glob.glob(os.path.join(folder, "userbouquet.*." + kind))):
				walk(path)
	result = []
	for channel in channels:
		target = channel.target()
		if target and target not in seen:
			seen.add(target)
			result.append(channel)
	return result


# ------------------------------------------------------------------ matching

class Matcher(object):
	"""Finds a picon for a channel in one set.
	match: "ref_name", "name_ref" (the order of searching), "ref" or "name" (only this one)"""

	def __init__(self, entries, lamedb_names=None, match="ref_name"):
		self.exact, self.core, self.names, self.sat_names = {}, {}, {}, {}
		for entry in entries:
			stem = entry.stem.strip()
			if REF_RE.match(stem):
				fields = stem.upper().split("_")
				self.exact.setdefault("_".join(fields), entry)
				key = core_key(fields)
				if key:
					# the type 1 is what other tools use as the default one
					if key not in self.core or fields[2] == "1":
						self.core[key] = entry
			else:
				for key in (full_name(stem), enigma_name(stem)):
					if key:
						self.names.setdefault(key, entry)
		if match in ("ref_name", "name_ref") and lamedb_names:
			for key, name in lamedb_names.items():
				if key in self.core:
					for alias in (full_name(name), enigma_name(name)):
						if alias:
							self.sat_names.setdefault(alias, self.core[key])
		self.steps = [{"ref": self.find_reference, "name": self.find_name}[step] for step in match.split("_")]

	def find(self, channel):
		for step in self.steps:
			entry = step(channel)
			if entry is not None:
				return entry
		return None

	def find_reference(self, channel):
		if not channel.has_ids:
			return None
		return self.exact.get(channel.file) or (self.core.get(channel.core) if channel.core else None)

	def find_name(self, channel):
		if not channel.name:
			return None
		for key in name_keys(channel.name):
			entry = self.names.get(key) or self.sat_names.get(key)
			if entry is not None:
				return entry
		return None


# ------------------------------------------------------------------ update

class Profile(object):
	def __init__(self, folder, author="", size="", style="", fill=True):
		self.folder = os.path.normpath(text(folder))
		self.author, self.size, self.style = text(author), text(size), text(style)
		self.fill = fill


class Result(object):
	def __init__(self):
		self.added = self.changed = self.removed = self.same = self.filled = 0
		self.channels = 0
		self.missing = []  # [(name, reference)]
		self.errors = []
		self.downloaded = 0

	def summary(self):
		line = _("added: %d, changed: %d, removed: %d, up to date: %d") % (self.added, self.changed, self.removed, self.same)
		if self.filled:
			line += ", " + _("from other authors: %d") % self.filled
		if self.missing:
			line += ", " + _("channels without a picon: %d") % len(self.missing)
		return line


def load_state(path=STATE_FILE):
	try:
		with io.open(path, "rb") as f:
			state = json.loads(text(f.read()))
		return state if isinstance(state, dict) else {}
	except (IOError, OSError, ValueError):
		return {}


def write_atomic(path, data):
	temp = path + ".tmp"
	try:
		with open(fs(temp), "wb") as f:
			f.write(data)
		os.rename(fs(temp), fs(path))
	except (IOError, OSError):
		try:
			os.remove(fs(temp))
		except OSError:
			pass
		raise


def save_state(state, path=STATE_FILE):
	write_atomic(path, json.dumps(state, sort_keys=True).encode("utf-8"))


def is_mounted(path):
	"""False for a folder below /media whose disk is not connected."""
	path = os.path.realpath(fs(path))
	if not path.startswith(b"/media/"):
		return True
	while not os.path.exists(path):
		path = os.path.dirname(path)
	return os.stat(path).st_dev != os.stat("/").st_dev


class Updater(object):
	def __init__(self, address, profiles, scope="tv", match="ref_name", remove=True, verify=True,
			log=None, progress=None, providers=None, e2_dir=E2_DIR, state_file=STATE_FILE, missing_file=MISSING_FILE):
		self.address, self.profiles, self.scope = address, profiles, scope
		self.providers = providers  # a profile for logos of providers
		self.match, self.remove, self.verify = match, remove, verify
		self.log = log or (lambda line: None)
		self.progress = progress or (lambda done, total: None)
		self.e2_dir, self.state_file, self.missing_file = e2_dir, state_file, missing_file
		self.cancel = False
		self.library = None

	def cancelled(self):
		return self.cancel

	def download_progress(self, done, total):
		if self.cancel:
			raise Cancelled()
		self.progress(done, total)

	def run(self):
		result = Result()
		state = load_state(self.state_file)
		names = read_lamedb(self.e2_dir)
		channels = []
		if self.scope != "all":
			channels = read_channels(self.scope == "tv_radio", self.e2_dir, names)
			if not channels:
				raise SourceError(_("No channels were found in the bouquets."))
			self.log(_("Channels in the bouquets: %d") % len(channels))
		result.channels = len(channels)
		self.log(_("Source: %s") % self.address)
		self.library = Library(self.address, self.verify, self.profiles[0].folder if self.profiles else None, self.download_progress)
		try:
			missing = {}
			for number, profile in enumerate(self.profiles, 1):
				self.log("--- " + _("Profile %d: %s") % (number, profile.folder))
				try:
					for channel in self._profile(profile, channels, names, state, result):
						missing[channel.target()] = channel
				except (SourceError, IOError, OSError) as err:
					self._failed(profile, err, result)
			if self.providers:
				self.log("--- " + _("Provider logos: %s") % self.providers.folder)
				try:
					self._provider_logos(self.providers, state, result)
				except (SourceError, IOError, OSError) as err:
					self._failed(self.providers, err, result)
			result.missing = sorted([(c.name, ":".join(c.fields)) for c in missing.values()], key=lambda x: (x[0].lower(), x[1]))
			result.downloaded = self.library.downloaded
		finally:
			self.library.close()
			save_state(state, self.state_file)
		try:
			write_atomic(self.missing_file, u"".join(u"%s\t%s\n" % row for row in result.missing).encode("utf-8"))
		except (IOError, OSError):
			pass
		self.log(_("Done: %s") % result.summary())
		return result

	def _failed(self, profile, err, result):
		result.errors.append(u"%s: %s" % (profile.folder, text(err.args[0]) if isinstance(err, SourceError) else text(str(err))))
		self.log(_("Error: %s") % result.errors[-1])

	def _provider_logos(self, profile, state, result):
		chosen = self.library.find(profile.author, profile.size, profile.style, True)
		if chosen is None:
			raise SourceError(_("The chosen set is not in the source. Choose the author and the size again."))
		self.log(_("Set: %s") % chosen.label())
		plan, logos, found, unknown = {}, {}, [], []
		for entry in self.library.load_set(chosen):
			stem = entry.stem.strip()
			logos.setdefault(full_name(stem), entry)
			plan[stem.lower() if stem.lower() == "picon_default" else stem.upper()] = (entry, False)
		for name in read_providers(self.e2_dir):
			key = full_name(name)
			entry = logos.get(key) or logos.get(PROVIDER_ALIASES.get(key))
			stem = provider_file(name)
			if entry is not None and stem:
				plan[stem] = (entry, False)
				found.append(name)
			else:
				unknown.append(name)
		self.log(_("Providers with a logo: %s") % (u", ".join(found) or "-"))
		# lamedb has hundreds of them, only those from the bouquets matter
		by_channel = read_lamedb(self.e2_dir, True)
		used = set(by_channel.get(channel.core) for channel in read_channels(False, self.e2_dir))
		self.log(_("Providers without a logo: %s") % (u", ".join(n for n in unknown if n in used) or "-"))
		self._store(profile.folder, plan, set(), state, result)
		second = profile.folder + "_220x132"  # some screens of HD Glass17 read only this one
		if os.path.isdir(fs(second)):
			self._store(second, plan, set(), state, result)

	def _plan(self, profile, channels, names):
		"""{file stem: (entry, comes from another author)}, channels without a picon"""
		chosen = self.library.find(profile.author, profile.size, profile.style)
		if chosen is None:
			raise SourceError(_("The chosen set is not in the source. Choose the author and the size again."))
		self.log(_("Set: %s") % chosen.label())
		if self.scope == "all":
			plan = {}
			for entry in self.library.load_set(chosen):
				stem = entry.stem.strip()
				is_reference = REF_RE.match(stem) is not None
				if self.match == ("name" if is_reference else "ref") and stem.lower() != "picon_default":
					continue
				plan.setdefault(stem.upper() if is_reference else stem, (entry, False))
			return plan, []
		plan, left = {}, channels
		candidates = [chosen] + (self.library.others(chosen) if profile.fill else [])
		for picon_set in candidates:
			if not left:
				break
			if self.cancel:
				raise Cancelled()
			try:
				entries = self.library.load_set(picon_set)
			except SourceError as err:
				if picon_set is chosen:
					raise
				self.log(_("Skipped: %s (%s)") % (picon_set.label(), text(err.args[0])))
				continue
			matcher = Matcher(entries, names, self.match)
			rest, found = [], 0
			for channel in left:
				entry = matcher.find(channel)
				if entry is None:
					rest.append(channel)
				else:
					plan[channel.target()] = (entry, picon_set is not chosen)
					found += 1
			if found:
				self.log(_("%s: picons for %d channels") % (picon_set.label(), found))
			left = rest
		return plan, left

	def _profile(self, profile, channels, names, state, result):
		if not is_mounted(profile.folder):
			raise SourceError(_("The disk with this folder is not connected."))
		plan, missing = self._plan(profile, channels, names)
		self._store(profile.folder, plan, set(c.target() for c in missing), state, result)
		return missing

	def _store(self, folder, plan, spare, state, result):
		"""Writes the files of the plan; our files which are neither in it nor in spare are removed."""
		if not is_mounted(folder):
			raise SourceError(_("The disk with this folder is not connected."))
		if not os.path.isdir(fs(folder)):
			os.makedirs(fs(folder))
		ours = state.setdefault(folder, {})

		todo, needed = [], 0
		for stem, (entry, other) in plan.items():
			path = os.path.join(folder, stem + ".png")
			if other:
				result.filled += 1
			if os.path.isfile(fs(path)):
				old_size = os.path.getsize(fs(path))
				if old_size == entry.size and file_crc(path) == entry.crc:
					ours[stem] = entry.crc
					result.same += 1
					continue
				todo.append((stem, entry, True))
				needed += max(0, entry.size - old_size)
			else:
				todo.append((stem, entry, False))
				needed += (entry.size + 4095) // 4096 * 4096

		if self.remove:
			keep = set(plan) | spare
			for stem in [s for s in ours if s not in keep]:
				path = os.path.join(folder, stem + ".png")
				# a file which somebody has replaced in the meantime is not ours any more
				if os.path.isfile(fs(path)) and file_crc(path) == ours[stem]:
					os.remove(fs(path))
					result.removed += 1
				del ours[stem]

		stat = os.statvfs(fs(folder))
		if needed + RESERVE > stat.f_bavail * stat.f_frsize:
			raise SourceError(_("Not enough free space: %d MB needed.") % ((needed + RESERVE) // 1048576 + 1))

		groups = {}
		for item in todo:
			groups.setdefault(id(item[1].reader), []).append(item)
		done, bad = 0, 0
		for items in groups.values():
			by_entry = {}
			for stem, entry, exists in items:
				by_entry.setdefault(id(entry), []).append((stem, entry, exists))
			unique = [group[0][1] for group in by_entry.values()]
			for entry, data in unique[0].reader.read_many(unique, self.cancelled):
				for stem, _entry, exists in by_entry[id(entry)]:
					done += 1
					if not data.startswith(PNG_MAGIC):
						bad += 1
						continue
					write_atomic(os.path.join(folder, stem + ".png"), data)
					ours[stem] = entry.crc
					if exists:
						result.changed += 1
					else:
						result.added += 1
				self.progress(done, len(todo))
		if bad:
			self.log(_("Files which are not PNG pictures, skipped: %d") % bad)


def timestamp():
	return time.strftime("%H:%M:%S")

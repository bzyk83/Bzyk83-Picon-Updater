# -*- coding: utf-8 -*-
# Bzyk83 Picon Updater for Enigma2: screens, settings and the automatic update.
from __future__ import absolute_import, division, print_function

import glob
import os
import sys
import threading
import time
import traceback

from enigma import eTimer, getDesktop
from Components.ActionMap import ActionMap
from Components.ConfigList import ConfigListScreen
from Components.config import config, configfile, getConfigListEntry, ConfigSelection, ConfigSubList, ConfigSubsection, ConfigText, ConfigYesNo, NoSave
from Components.Label import Label
from Components.Pixmap import Pixmap
from Components.ScrollLabel import ScrollLabel
from Components.Sources.StaticText import StaticText
from Plugins.Plugin import PluginDescriptor
from Screens.ChoiceBox import ChoiceBox
from Screens.MessageBox import MessageBox
from Screens.Screen import Screen
from Screens.Standby import TryQuitMainloop
from Screens.VirtualKeyBoard import VirtualKeyBoard

from . import engine, selfupdate
from .i18n import _ as tr
from .sources import Cancelled, Library, SourceError, fs, text

NAME = "Bzyk83 Picon Updater"
VERSION = "1.4.0"
DEFAULT_SOURCE = "https://raw.githubusercontent.com/bzyk83/Bzyk83-Picon-Updater/main/picony/index.json"
PROFILES = 3
PREVIEW_DIR = "/tmp/piconupdater_preview"
FHD = getDesktop(0).size().width() >= 1900
DREAMOS = not hasattr(eTimer(), "callback")


def native(value):
	"""str of the running Python: UTF-8 bytes on Python 2, unicode on Python 3."""
	value = text(value)
	return value.encode("utf-8") if sys.version_info[0] == 2 else value


def debug(message):
	try:
		print("[PiconUpdater] " + native(message))
	except (UnicodeError, IOError):  # no locale or no console
		pass


def _(message):
	return native(tr(message))


def px(value):
	return value * 3 // 2 if FHD else value


# ------------------------------------------------------------------ settings

def default_folder():
	for folder in ["/usr/share/enigma2/picon", "/picon"] + sorted(glob.glob("/media/*/picon")):
		if glob.glob(folder + "/*.png"):
			return folder
	return "/usr/share/enigma2/picon"


def default_provider_folder():
	"""The folder which the skin reads, as far as it can be found."""
	try:
		base = config.plugins.setupGlass17.par39.value  # HD Glass17
		if base:
			return os.path.join(base, "piconProv")
	except (AttributeError, KeyError):
		pass
	found = [f for f in ["/usr/share/enigma2/piconProv", "/piconProv"] + sorted(glob.glob("/media/*/piconProv")) if os.path.isdir(f)]
	return found[0] if found else "/usr/share/enigma2/piconProv"


cfg = config.plugins.piconupdater = ConfigSubsection()
cfg.source = ConfigText(default=DEFAULT_SOURCE, fixed_size=False)
cfg.scope = ConfigSelection(default="tv", choices=[
	("tv", _("channels from TV bouquets")),
	("tv_radio", _("channels from TV and radio bouquets")),
	("all", _("all picons of the set"))])
cfg.match = ConfigSelection(default="ref_name", choices=[
	("ref_name", _("by reference, then by name")),
	("name_ref", _("by name, then by reference")),
	("ref", _("only by reference")),
	("name", _("only by name"))])
cfg.by_name = ConfigYesNo(default=True)  # setting of the versions up to 1.1
if not cfg.by_name.value:
	cfg.match.value = "ref"
	cfg.by_name.value = True
cfg.providers = ConfigYesNo(default=False)
cfg.provider_set = ConfigText(default="", fixed_size=False)  # author|size|style
cfg.provider_folder = ConfigText(default="", fixed_size=False)  # empty: default_provider_folder()
cfg.remove = ConfigYesNo(default=True)
cfg.verify = ConfigYesNo(default=True)
cfg.auto = ConfigSelection(default="off", choices=[("off", _("off")), ("day", _("every day")), ("week", _("every week"))])
cfg.hour = ConfigSelection(default="4", choices=[(str(h), "%02d:00" % h) for h in range(24)])
cfg.check_version = ConfigYesNo(default=True)
cfg.last_run = ConfigText(default="0", fixed_size=False)
cfg.last_result = ConfigText(default="", fixed_size=False)
cfg.profiles = ConfigSubList()
for number in range(PROFILES):
	profile = ConfigSubsection()
	profile.enabled = ConfigYesNo(default=number == 0)
	profile.author = ConfigText(default="", fixed_size=False)
	profile.size = ConfigText(default="", fixed_size=False)
	profile.style = ConfigText(default="", fixed_size=False)
	profile.folder = ConfigText(default=default_folder() if number == 0 else "/usr/share/enigma2/picon_%d" % (number + 1), fixed_size=False)
	profile.fill = ConfigYesNo(default=True)
	cfg.profiles.append(profile)


def provider_key():
	return tuple((text(cfg.provider_set.value).split(u"|") + [u"", u"", u""])[:3])


def provider_folder():
	return cfg.provider_folder.value or default_provider_folder()


def save_settings():
	for element in (cfg.source, cfg.scope, cfg.match, cfg.by_name, cfg.providers, cfg.provider_set, cfg.provider_folder, cfg.remove, cfg.verify, cfg.check_version, cfg.auto, cfg.hour, cfg.last_run, cfg.last_result):
		element.save()
	for item in cfg.profiles:
		for element in (item.enabled, item.author, item.size, item.style, item.folder, item.fill):
			element.save()
	configfile.save()


# ------------------------------------------------------------------ work in the background

class Timer(object):
	"""eTimer with one interface for DreamOS and for the other images."""

	def __init__(self, function):
		self.timer = eTimer()
		if DREAMOS:
			self.connection = self.timer.timeout.connect(function)
		else:
			self.timer.callback.append(function)

	def start(self, milliseconds, once=False):
		self.timer.start(milliseconds, once)

	def stop(self):
		self.timer.stop()


def describe(err):
	if isinstance(err, SourceError):
		return text(err.args[0])
	return tr("Unexpected error: %s") % text("%s: %s" % (type(err).__name__, err))


class Background(object):
	"""Runs work() in a thread, then done(result, error) in the main thread."""

	def __init__(self, work, done):
		self.work, self.done = work, done
		self.result = self.error = None
		self.thread = threading.Thread(target=self._run)
		self.thread.daemon = True
		self.timer = Timer(self._poll)
		self.thread.start()
		self.timer.start(200)

	def _run(self):
		try:
			self.result = self.work()
		except Exception as err:
			traceback.print_exc()
			self.error = describe(err)

	def _poll(self):
		if not self.thread.is_alive():
			self.timer.stop()
			if self.done:
				self.done(self.result, self.error)

	def abandon(self):
		self.done = None
		self.timer.stop()


class Job(object):
	"""The update. It lives on when its window is closed."""
	current = None

	def __init__(self):
		self.lines = []
		self.position = (0, 0)
		self.error = self.result = None
		self.stopped = self.recorded = False
		profiles = [engine.Profile(p.folder.value, p.author.value, p.size.value, p.style.value, p.fill.value)
			for p in cfg.profiles if p.enabled.value]
		folders = [p.folder for p in profiles]
		providers = engine.Profile(provider_folder(), *provider_key()) if cfg.providers.value else None
		if providers:
			folders.append(providers.folder)
		if not folders:
			raise SourceError(tr("No profile is active. Turn on at least one profile."))
		for folder in folders:
			if folders.count(folder) > 1:
				raise SourceError(tr("The same folder is set twice: %s") % text(folder))
		self.updater = engine.Updater(cfg.source.value, profiles, cfg.scope.value, cfg.match.value, cfg.remove.value,
			cfg.verify.value, self.log, self.progress, providers)
		try:
			os.remove(engine.LOG_FILE)
		except OSError:
			pass
		self.thread = threading.Thread(target=self._run)
		self.thread.daemon = True
		self.thread.start()

	@classmethod
	def start(cls):
		if cls.current and cls.current.running():
			raise SourceError(tr("An update is already running."))
		cls.current = cls()
		return cls.current

	def running(self):
		return self.thread.is_alive()

	def log(self, line):
		line = u"%s  %s" % (engine.timestamp(), text(line))
		self.lines.append(line)
		debug(line)
		try:
			with open(engine.LOG_FILE, "ab") as f:
				f.write(line.encode("utf-8") + b"\n")
		except (IOError, OSError):
			pass

	def progress(self, done, total):
		self.position = (done, total)

	def _run(self):
		try:
			self.result = self.updater.run()
		except Cancelled:
			self.stopped = True
			self.log(tr("The update was stopped."))
		except Exception as err:
			traceback.print_exc()
			self.error = describe(err)
			self.log(tr("Error: %s") % self.error)

	def message(self):
		if self.stopped:
			return tr("The update was stopped.")
		if self.error:
			return tr("Error: %s") % self.error
		if self.result.errors:
			return u"%s %s (%s)" % (tr("Finished with errors:"), u"; ".join(self.result.errors), self.result.summary())
		return self.result.summary()

	def record(self):
		"""Called in the main thread after the end of the work."""
		if self.recorded:
			return
		self.recorded = True
		cfg.last_result.value = native(self.message().replace(u"\n", u" ")[:300])
		if not self.stopped and not self.error and not self.result.errors:
			cfg.last_run.value = str(int(time.time()))
		cfg.last_run.save()
		cfg.last_result.save()
		configfile.save()
		try:  # a new picon folder has to be found by the skin
			from Components.Renderer import Picon
			Picon.initPiconPaths()
		except Exception:
			pass


class AutoUpdate(object):
	"""Every few minutes checks whether it's time to update."""
	RETRY = 3600

	def __init__(self):
		self.timer = Timer(self.tick)
		self.timer.start(5 * 60 * 1000)
		self.next_try = 0
		self.job = None

	def tick(self):
		if self.job:
			if self.job.running():
				return
			self.job.record()
			self.job = None
		now = time.time()
		if self.is_due(now) and now >= self.next_try:
			self.next_try = now + self.RETRY
			try:
				self.job = Job.start()
			except SourceError as err:
				debug(err.args[0])

	@staticmethod
	def is_due(now):
		if cfg.auto.value == "off" or not cfg.source.value or now < 1700000000:  # the clock isn't set yet
			return False
		today = time.localtime(now)
		planned = time.mktime((today.tm_year, today.tm_mon, today.tm_mday, int(cfg.hour.value), 0, 0, 0, 0, -1))
		if planned > now:
			planned -= 86400
		try:
			last = int(cfg.last_run.value)
		except ValueError:
			last = 0
		if last > now:
			last = 0
		if cfg.auto.value == "week":
			planned -= 6 * 86400
		return last < planned


# ------------------------------------------------------------------ screens

COLORS = (("red", "#00c03030"), ("green", "#00309030"), ("yellow", "#00b09020"), ("blue", "#003060c0"))


def make_skin(name, body, width=900, height=600):
	buttons = ""
	for index, (key, color) in enumerate(COLORS):
		x = 20 + index * 218
		buttons += '<eLabel position="%d,%d" size="%d,%d" backgroundColor="%s" zPosition="1" />' % (px(x), px(height - 14), px(206), px(5), color)
		buttons += '<widget source="key_%s" render="Label" position="%d,%d" size="%d,%d" font="Regular;%d" halign="center" valign="center" transparent="1" zPosition="2" />' % (
			key, px(x), px(height - 46), px(206), px(30), px(20))
	return '<screen name="%s" position="center,center" size="%d,%d" title="%s">%s%s</screen>' % (name, px(width), px(height), NAME, body, buttons)


class Base(Screen):
	"""onLayoutFinish and similar lists take only bound methods: OpenATV gives anything else to exec()."""

	def __init__(self, session, buttons):
		Screen.__init__(self, session)
		# names of our own, so that a screen of the user's skin isn't taken by accident
		self.skinName = "PiconUpdater" + self.__class__.__name__
		for (key, _color), label in zip(COLORS, buttons):
			self["key_" + key] = StaticText(label)

	def info(self, message, kind=MessageBox.TYPE_INFO):
		self.session.open(MessageBox, native(message), kind)


class MainScreen(Base, ConfigListScreen):
	def __init__(self, session):
		# the list on DreamOS doesn't know the attribute "font"
		font = "" if DREAMOS else 'font="Regular;%d" itemHeight="%d"' % (px(20), px(28))
		self.skin = make_skin("PiconUpdaterMain", '''
			<widget name="config" position="%d,%d" size="%d,%d" %s scrollbarMode="showOnDemand" />
			<widget name="status" position="%d,%d" size="%d,%d" font="Regular;%d" valign="center" />''' % (
			px(20), px(8), px(860), px(450), font, px(20), px(464), px(860), px(86), px(18)))
		Base.__init__(self, session, (_("Close"), _("Update"), _("Preview"), _("Missing picons")))
		ConfigListScreen.__init__(self, [], session=session, on_change=self.changed)
		self["status"] = Label("")
		self["actions"] = ActionMap(["OkCancelActions", "ColorActions"], {
			"ok": self.key_ok,
			"cancel": self.leave,
			"red": self.leave,
			"green": self.update,
			"yellow": self.preview,
			"blue": self.missing,
		}, -2)
		self.library = None
		self.worker = None
		self.checker = None  # work on the update of the plugin
		self.new_version = None
		self.version_state = ""
		self.rows = []
		self.number = NoSave(ConfigSelection(default="0", choices=[(str(i), str(i + 1)) for i in range(PROFILES)]))
		self.build()
		self.onLayoutFinish.append(self.start)
		self.onClose.append(self.cleanup)

	def start(self):
		self.setTitle("%s %s" % (NAME, VERSION))
		if cfg.source.value:
			self.load()
		else:
			self.show_status()
		if cfg.check_version.value:
			self.check_version()

	def cleanup(self):
		if self.checker:
			self.checker.abandon()
		if self.worker:
			self.worker.abandon()
		if self.library:
			self.library.close()

	def show_status(self, message=None):
		if message is None:
			lines = []
			if self.library:
				lines.append(tr("Sets in the source: %d") % len(self.library.sets) + (u" (%s)" % self.library.name if self.library.name else u""))
			if cfg.last_result.value:
				when = time.strftime("%d.%m.%Y %H:%M", time.localtime(int(cfg.last_run.value or 0))) if cfg.last_run.value != "0" else "-"
				lines.append(tr("Last update %s: %s") % (when, text(cfg.last_result.value)))
			message = u"\n".join(lines) or tr("Choose the picon source first.")
		self["status"].setText(native(message))

	# ---- reading of the source

	def load(self):
		if self.worker:
			self.worker.abandon()
		if self.library:
			self.library.close()
			self.library = None
		self.show_status(tr("Reading the source..."))
		address, verify, folder = cfg.source.value, cfg.verify.value, cfg.profiles[0].folder.value
		self.worker = Background(lambda: Library(address, verify, folder), self.loaded)

	def loaded(self, library, error):
		self.worker = None
		if error:
			self.show_status(tr("Error: %s") % error)
		else:
			self.library = library
			for item in cfg.profiles:
				self.fix_choice(item)
			providers = library.providers
			if providers and not library.find(*(provider_key() + (True,))):
				wanted = [text(x) for x in (cfg.profiles[0].author.value, cfg.profiles[0].size.value, cfg.profiles[0].style.value)]
				best = max(providers, key=lambda s: [a == b for a, b in zip(s.key, wanted)])
				cfg.provider_set.value = native(u"|".join(best.key))
			self.show_status()
		self.build()

	def fix_choice(self, item):
		"""Points the profile at a set which exists."""
		sets = self.library.sets
		key = (text(item.author.value), text(item.size.value), text(item.style.value))
		if not sets or self.library.find(*key):
			return
		best = max(sets, key=lambda s: (s.author == key[0], s.size == (key[1] or u"220x132"), s.style == key[2], s.size == u"220x132"))
		item.author.value, item.size.value, item.style.value = [native(x) for x in best.key]

	# ---- the list of settings

	def profile(self):
		return cfg.profiles[int(self.number.value)]

	def build(self):
		item = self.profile()
		rows = []

		def add(label, element, action=None):
			rows.append((getConfigListEntry(label, element), action))

		def shown(value):
			return NoSave(ConfigSelection(choices=[(value, value)]))

		add(_("Picon source"), shown(cfg.source.value or _("not set, press OK")), self.choose_source)
		add(_("Profile"), self.number)
		add("  " + _("Profile active"), item.enabled)
		if item.enabled.value:
			if self.library:
				self.add_set_rows(add, item)
			else:
				label = " / ".join(x for x in (item.author.value, item.size.value, item.style.value) if x)
				if label:
					add("  " + _("Author"), shown(label))
			add("  " + _("Picon folder"), shown(item.folder.value), self.choose_folder)
			add("  " + _("Fill gaps from other authors"), item.fill)
		add(_("Which picons"), cfg.scope)
		add(_("Matching of picons"), cfg.match)
		add(_("Provider logos"), cfg.providers)
		if cfg.providers.value:
			self.add_provider_rows(add, shown)
		add(_("Remove picons of deleted channels"), cfg.remove)
		add(_("Automatic update"), cfg.auto)
		if cfg.auto.value != "off":
			add(_("Time of the update"), cfg.hour)
		add(_("Check HTTPS certificates"), cfg.verify)
		add(_("Look for a new version when the plugin opens"), cfg.check_version)
		add(_("Plugin version"), shown(self.version_text()), self.version_pressed)
		self.rows = rows
		self["config"].list = [row for row, _action in rows]
		self["config"].l.setList(self["config"].list)

	def add_provider_rows(self, add, shown):
		sets = self.library.providers if self.library else []
		if sets:
			choices = [(native(u"|".join(s.key)), native(s.label())) for s in sets]
			current = cfg.provider_set.value
			element = NoSave(ConfigSelection(choices=choices, default=current if current in dict(choices) else choices[0][0]))
			element.piconupdater_field = "provider_set"
			add("  " + _("Set of logos"), element, lambda: self.choose(_("Set of logos"), choices, "provider_set"))
		elif self.library:
			add("  " + _("Set of logos"), shown(_("none in this source")))
		add("  " + _("Folder of logos"), shown(provider_folder()), self.choose_provider_folder)

	def add_set_rows(self, add, item):
		sets = self.library.sets
		author, size, style = text(item.author.value), text(item.size.value), text(item.style.value)
		levels = (
			(_("Author"), "author", [s.author for s in sets], author, _("(none)")),
			(_("Size"), "size", [s.size for s in sets if s.author == author], size, _("(none)")),
			(_("Style"), "style", [s.style for s in sets if (s.author, s.size) == (author, size)], style, _("(default)")))
		for label, field, values, current, empty in levels:
			values = sorted(set(values), key=lambda v: [int(x) if x.isdigit() else 0 for x in v.split("x")] if field == "size" else v.lower())
			if field != "size" and values == [u""]:
				continue
			choices = [(native(v), native(v) or empty) for v in values]
			element = NoSave(ConfigSelection(choices=choices, default=native(current) if current in values else choices[0][0]))
			element.piconupdater_field = field
			add("  " + label, element, lambda c=choices, f=field, l=label: self.choose(l, c, f))

	def changed(self):
		entry = self["config"].getCurrent()
		field = getattr(entry[1], "piconupdater_field", None) if entry else None
		if field:
			self.set_field(field, entry[1].value)
		else:
			self.build()

	def set_field(self, field, value):
		if field == "provider_set":
			cfg.provider_set.value = value
			self.build()
			return
		item = self.profile()
		getattr(item, field).value = value
		if self.library:
			self.fix_choice(item)
		self.build()

	def choose(self, label, choices, field):
		self.session.openWithCallback(lambda answer: answer and self.set_field(field, answer[1]), ChoiceBox,
			title=label, list=[(name, value) for value, name in choices])

	def key_ok(self):
		index = self["config"].getCurrentIndex()
		if 0 <= index < len(self.rows):
			action = self.rows[index][1]
			if action:
				action()
			else:
				self.keyRight()

	# ---- source and folder

	def choose_source(self):
		choices = [(_("Enter an address or a path"), None)]
		if DEFAULT_SOURCE:
			choices.append((_("default repository"), DEFAULT_SOURCE))
		found = []
		for folder in ["/tmp", "/home/root"] + sorted(glob.glob("/media/*")):
			for name in ("*[Pp]icon*", "*[Pp]ikon*", "*PICON*", "*PIKON*"):
				for path in glob.glob(os.path.join(folder, name)):
					if "piconupdater" in path.lower():  # files of this plugin
						continue
					if path.lower().endswith(".zip") or (os.path.isdir(path) and glob.glob(path + "/*/")):
						if path not in found:
							found.append(path)
		choices += [(path, path) for path in found]
		self.session.openWithCallback(self.source_chosen, ChoiceBox, title=_("Choose the picon source"), list=choices)

	def source_chosen(self, answer):
		if not answer:
			return
		if answer[1] is None:
			self.session.openWithCallback(self.set_source, VirtualKeyBoard,
				title=_("Address of the repository or the ZIP file, or a path"), text=cfg.source.value or "https://")
		else:
			self.set_source(answer[1])

	def set_source(self, address):
		if address and address.strip() and address.strip() != "https://":
			cfg.source.value = address.strip()
			self.build()
			self.load()

	def choose_folder(self):
		folders = ["/usr/share/enigma2/picon", "/picon", "/media/hdd/picon", "/media/usb/picon"]
		folders += sorted(glob.glob("/media/*/picon*")) + sorted(glob.glob("/usr/share/enigma2/picon*")) + [self.profile().folder.value]
		folders = [f for i, f in enumerate(folders) if f not in folders[:i] and not os.path.isfile(f)]
		choices = [(_("other folder..."), None)] + [(f, f) for f in folders]
		self.session.openWithCallback(self.folder_chosen, ChoiceBox, title=_("Folder for picons"), list=choices)

	def folder_chosen(self, answer):
		if not answer:
			return
		if answer[1] is None:
			self.session.openWithCallback(self.set_folder, VirtualKeyBoard, title=_("Folder for picons"), text=self.profile().folder.value)
		else:
			self.set_folder(answer[1])

	def set_folder(self, folder):
		folder = os.path.normpath((folder or "").strip() or "/")
		if folder.startswith("/") and folder.strip("/"):
			self.profile().folder.value = folder
			self.build()

	def choose_provider_folder(self):
		folders = [default_provider_folder(), "/usr/share/enigma2/piconProv", "/media/hdd/piconProv", "/media/usb/piconProv"]
		folders += sorted(glob.glob("/media/*/piconProv*")) + [provider_folder()]
		folders = [f for i, f in enumerate(folders) if f not in folders[:i]]
		choices = [(_("other folder..."), None)] + [(f, f) for f in folders]
		self.session.openWithCallback(self.provider_folder_chosen, ChoiceBox, title=_("Folder of logos"), list=choices)

	def provider_folder_chosen(self, answer):
		if not answer:
			return
		if answer[1] is None:
			self.session.openWithCallback(self.set_provider_folder, VirtualKeyBoard, title=_("Folder of logos"), text=provider_folder())
		else:
			self.set_provider_folder(answer[1])

	def set_provider_folder(self, folder):
		folder = os.path.normpath((folder or "").strip() or "/")
		if folder.startswith("/") and folder.strip("/"):
			cfg.provider_folder.value = "" if folder == default_provider_folder() else folder
			self.build()

	# ---- update of the plugin

	def version_text(self):
		installed = selfupdate.installed_version()
		if installed and installed != VERSION:
			return native(tr("%s installed, restart the GUI") % installed)
		if self.new_version:
			return native(tr("%s, new: %s, press OK") % (VERSION, self.new_version["version"]))
		return native(tr(self.version_state or "%s, press OK to check for a newer one") % VERSION)

	def check_version(self, asked=False):
		if self.checker:
			return
		self.version_state = "%s, checking..."
		self.build()
		self.checker = Background(selfupdate.check, lambda info, error: self.version_checked(info, error, asked))

	def version_checked(self, info, error, asked):
		self.checker = None
		self.version_state = "" if error else "%s, the newest one"
		self.new_version = info if info and selfupdate.is_newer(info["version"], VERSION) else None
		self.build()
		if not self.execing:  # another window is open, the list shows the new version anyway
			return
		if error and asked:
			self.info(tr("Error: %s") % error, MessageBox.TYPE_ERROR)
		elif self.new_version and selfupdate.installed_version() == VERSION:
			self.ask_install()

	def version_pressed(self):
		installed = selfupdate.installed_version()
		if installed and installed != VERSION:
			self.ask_restart(installed)
		elif self.new_version:
			self.ask_install()
		else:
			self.check_version(True)

	def ask_install(self):
		message = tr("Version %s of the plugin is available. Install it now?") % self.new_version["version"]
		if self.new_version["changes"]:
			message += u"\n\n" + text(self.new_version["changes"])
		self.session.openWithCallback(self.install_answer, MessageBox, native(message), MessageBox.TYPE_YESNO)

	def install_answer(self, answer):
		if not answer or self.checker:
			return
		if Job.current and Job.current.running():
			self.info(tr("Wait until the update of picons ends."))
			return
		info = self.new_version
		self.show_status(tr("Installing version %s...") % info["version"])
		self.checker = Background(lambda: selfupdate.install(info), self.installed)

	def installed(self, version, error):
		self.checker = None
		self.show_status(tr("Error: %s") % error if error else None)
		self.build()
		if self.execing and version:
			self.ask_restart(version)

	def ask_restart(self, version):
		save_settings()
		self.session.openWithCallback(self.restart_answer, MessageBox,
			native(tr("Version %s is installed. It starts working after the GUI restart. Restart now?") % version), MessageBox.TYPE_YESNO)

	def restart_answer(self, answer):
		if answer:
			self.session.open(TryQuitMainloop, 3)

	# ---- buttons

	def update(self):
		if self.worker:  # the source is still being read
			return
		save_settings()
		try:
			if not (Job.current and Job.current.running()):
				Job.start()
		except SourceError as err:
			self.info(err.args[0], MessageBox.TYPE_ERROR)
			return
		self.session.openWithCallback(lambda *args: self.show_status(), ProgressScreen)

	def preview(self):
		item = self.profile()
		picon_set = self.library and self.library.find(item.author.value, item.size.value, item.style.value)
		if picon_set:
			self.session.open(PreviewScreen, self.library, picon_set)

	def missing(self):
		self.session.open(MissingScreen)

	def leave(self):
		save_settings()
		self.close()


class ProgressScreen(Base):
	def __init__(self, session):
		self.skin = make_skin("PiconUpdaterProgress", '''
			<widget name="log" position="%d,%d" size="%d,%d" font="Regular;%d" />
			<widget name="progress" position="%d,%d" size="%d,%d" font="Regular;%d" halign="center" valign="center" />''' % (
			px(20), px(10), px(860), px(480), px(18), px(20), px(500), px(860), px(40), px(22)))
		Base.__init__(self, session, (_("Stop"), _("Close"), "", ""))
		self["log"] = ScrollLabel("")
		self["progress"] = Label("")
		self["actions"] = ActionMap(["OkCancelActions", "ColorActions", "DirectionActions"], {
			"ok": self.close, "cancel": self.close, "green": self.close, "red": self.stop,
			"up": self["log"].pageUp, "left": self["log"].pageUp,
			"down": self["log"].pageDown, "right": self["log"].pageDown,
		}, -2)
		self.job = Job.current
		self.lines = 0
		self.timer = Timer(self.refresh)
		self.onLayoutFinish.append(self.start)
		self.onClose.append(self.timer.stop)

	def start(self):
		self.setTitle(_("Updating picons"))
		self.timer.start(500)

	def refresh(self):
		if not self.execing:  # another window is above this one, a question can't be opened now
			return
		running = self.job.running()
		lines = list(self.job.lines)
		if len(lines) != self.lines:
			self.lines = len(lines)
			self["log"].setText(native(u"\n".join(lines)))
			try:
				self["log"].lastPage()
			except Exception:
				pass
		done, total = self.job.position
		if self.job.updater.cancel and running:
			self["progress"].setText(_("stopping..."))
		elif total:
			self["progress"].setText("%d%%  (%d / %d)" % (done * 100 // total, done, total))
		if not running:
			self.timer.stop()
			self.job.record()
			self["progress"].setText("")
			self["key_red"].setText("")
			result = self.job.result
			if result and (result.added or result.changed):
				self.session.openWithCallback(self.restart, MessageBox, native(self.job.message() + u"\n\n" + tr("The new picons will show after the GUI restart. Restart now?")),
					MessageBox.TYPE_YESNO, default=False)

	def restart(self, answer):
		if answer:
			self.session.open(TryQuitMainloop, 3)

	def stop(self):
		self.job.updater.cancel = True


class PreviewScreen(Base):
	COUNT = 12

	def __init__(self, session, library, picon_set):
		body = '<widget name="info" position="%d,%d" size="%d,%d" font="Regular;%d" halign="center" valign="center" />' % (px(20), px(5), px(860), px(40), px(20))
		for i in range(self.COUNT):
			x, y = 20 + i % 4 * 218, 55 + i // 4 * 165
			body += '<widget name="picon%d" position="%d,%d" size="%d,%d" alphatest="blend" scale="1" />' % (i, px(x + 3), px(y), px(200), px(120))
			body += '<widget name="name%d" position="%d,%d" size="%d,%d" font="Regular;%d" halign="center" noWrap="1" />' % (i, px(x), px(y + 125), px(206), px(26), px(17))
		self.skin = make_skin("PiconUpdaterPreview", body)
		Base.__init__(self, session, (_("Close"), "", "", ""))
		self["info"] = Label(_("Reading the source..."))
		for i in range(self.COUNT):
			self["picon%d" % i] = Pixmap()
			self["name%d" % i] = Label("")
		self["actions"] = ActionMap(["OkCancelActions", "ColorActions"], {"ok": self.close, "cancel": self.close, "red": self.close}, -2)
		self.library, self.picon_set = library, picon_set
		self.worker = None
		self.onLayoutFinish.append(self.start)
		self.onClose.append(self.cleanup)

	def start(self):
		self.setTitle(_("Preview"))
		scope, match = cfg.scope.value, cfg.match.value
		self.worker = Background(lambda: self.read(scope, match), self.ready)

	def cleanup(self):
		if self.worker:
			self.worker.abandon()
		for path in glob.glob(PREVIEW_DIR + "/*.png"):
			try:
				os.remove(path)
			except OSError:
				pass

	def read(self, scope, match):
		entries = self.library.load_set(self.picon_set)
		names = engine.read_lamedb()
		chosen, used = [], set()
		if scope != "all":
			matcher = engine.Matcher(entries, names, match)
			for channel in engine.read_channels(scope == "tv_radio", names=names):
				entry = matcher.find(channel)
				if entry is not None and id(entry) not in used:
					used.add(id(entry))
					chosen.append((entry, channel.name))
					if len(chosen) == self.COUNT:
						break
		if not chosen:
			step = max(1, len(entries) // self.COUNT)
			chosen = [(e, names.get(engine.core_key(e.stem.split("_")) if engine.REF_RE.match(e.stem) else None, e.stem)) for e in entries[::step][:self.COUNT]]
		labels = dict((id(entry), label) for entry, label in chosen)
		if not os.path.isdir(PREVIEW_DIR):
			os.makedirs(PREVIEW_DIR)
		result = []
		if chosen:
			for index, (entry, data) in enumerate(chosen[0][0].reader.read_many([e for e, _label in chosen])):
				path = "%s/%d.png" % (PREVIEW_DIR, index)
				with open(path, "wb") as f:
					f.write(data)
				result.append((path, labels[id(entry)]))
		return result, len(entries)

	def ready(self, answer, error):
		self.worker = None
		if error:
			self["info"].setText(native(tr("Error: %s") % error))
			return
		pictures, count = answer
		if not pictures:
			self["info"].setText(_("This set has no picons."))
			return
		self["info"].setText(native(u"%s  (%d)" % (self.picon_set.label(), count)))
		for index, (path, label) in enumerate(pictures):
			self["name%d" % index].setText(native(label))
			try:
				instance = self["picon%d" % index].instance
				if hasattr(instance, "setScale"):
					instance.setScale(1)
				instance.setPixmapFromFile(path)
			except Exception as err:
				debug("preview: %s" % err)


class MissingScreen(Base):
	def __init__(self, session):
		self.skin = make_skin("PiconUpdaterMissing", '<widget name="list" position="%d,%d" size="%d,%d" font="Regular;%d" />' % (
			px(20), px(10), px(860), px(530), px(18)))
		Base.__init__(self, session, (_("Close"), "", "", ""))
		rows = [line.replace("\t", "   ") for line in engine.read_lines(engine.MISSING_FILE)]
		if rows:
			body = u"%s\n\n%s" % (tr("The list is also in the file %s") % engine.MISSING_FILE, u"\n".join(rows))
		else:
			body = tr("Every channel has a picon, or no update has been made since the start of the receiver.")
		self["list"] = ScrollLabel(native(body))
		self["actions"] = ActionMap(["OkCancelActions", "ColorActions", "DirectionActions"], {
			"ok": self.close, "cancel": self.close, "red": self.close,
			"up": self["list"].pageUp, "left": self["list"].pageUp,
			"down": self["list"].pageDown, "right": self["list"].pageDown,
		}, -2)
		self.count = len(rows)
		self.onLayoutFinish.append(self.start)

	def start(self):
		self.setTitle("%s: %d" % (_("Channels without a picon"), self.count))


# ------------------------------------------------------------------ plugin

auto_update = None


def session_start(reason, **kwargs):
	global auto_update
	if reason == 0 and auto_update is None:
		auto_update = AutoUpdate()


def main(session, **kwargs):
	session.open(MainScreen)


def Plugins(**kwargs):
	description = _("Downloads and updates picons for your channels")
	return [
		PluginDescriptor(name=NAME, description=description, where=PluginDescriptor.WHERE_PLUGINMENU, icon="plugin.png", fnc=main),
		PluginDescriptor(name=NAME, description=description, where=PluginDescriptor.WHERE_SESSIONSTART, needsRestart=False, fnc=session_start),
	]

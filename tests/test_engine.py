# -*- coding: utf-8 -*-
from __future__ import print_function
import io, json, os, shutil, struct, subprocess, sys, tempfile, threading, unittest, zipfile, zlib
try:
	from http.server import BaseHTTPRequestHandler, HTTPServer
except ImportError:
	from BaseHTTPServer import BaseHTTPRequestHandler, HTTPServer
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from src import engine, sources
from src.engine import Channel, Matcher, Profile, Updater, name_keys
from src.sources import Library, SourceError, group_sets, split_path


def png(w, h, tag):
	def chunk(k, d):
		return struct.pack(">I", len(d)) + k + d + struct.pack(">I", zlib.crc32(k + d) & 0xffffffff)
	return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)) + chunk(b"tEXt", tag.encode() * 300) + chunk(b"IEND", b"")

TVP1 = "1_0_1_3ABD_514_13E_820000_0_0_0"
TVN = "1_0_1_3DD0_640_13E_820000_0_0_0"
POLSAT = "1_0_1_3341_3A34_13E_820000_0_0_0"
OLD = "1_0_1_1_2_3_820000_0_0_0"


class Handler(BaseHTTPRequestHandler):
	root, ranges, hits = None, True, []
	def log_message(self, *a): pass
	def do_GET(self):
		path = os.path.join(self.root, sources.text(self.path).lstrip("/").replace("%20", " "))
		if not os.path.isfile(path):
			self.send_error(404); return
		data = open(path, "rb").read()
		rng = self.headers.get("Range")
		Handler.hits.append((self.path, rng))
		if rng and self.ranges:
			a, b = rng.split("=")[1].split("-")
			a, b = int(a), min(int(b), len(data) - 1)
			self.send_response(206)
			self.send_header("Content-Range", "bytes %d-%d/%d" % (a, b, len(data)))
			data = data[a:b + 1]
		else:
			self.send_response(200)
		self.send_header("Content-Length", str(len(data)))
		self.end_headers()
		self.wfile.write(data)


class Case(unittest.TestCase):
	def setUp(self):
		self.d = tempfile.mkdtemp()
		self.e2 = os.path.join(self.d, "e2"); os.mkdir(self.e2)
		self.col = os.path.join(self.d, "Zbior"); self.out = os.path.join(self.d, "picon")
		self.put("Autor A/220x132/13.0E/" + TVP1, png(220, 132, "A1"))
		self.put("Autor A/220x132/IPTV/kanalzero", png(220, 132, "A0"))
		self.put("Autor A/100x60/" + TVP1, png(100, 60, "a1"))
		self.put("Autor B/220x132/czarne/" + TVN, png(220, 132, "B2"))
		self.put("Autor B/220x132/czarne/" + TVP1, png(220, 132, "B1"))
		self.write("lamedb", "eDVB services /4/\ntransponders\nend\nservices\n3abd:00820000:0514:013e:25:0:0\nTVP 1 HD\np:X\n3dd0:00820000:0640:013e:25:0:0\nTVN HD\np:X\nend\n")
		self.write("bouquets.tv", '#NAME x\n#SERVICE 1:7:1:0:0:0:0:0:0:0:FROM BOUQUET "userbouquet.a.tv" ORDER BY bouquet\n')
		self.write("userbouquet.a.tv", "#NAME a\n#SERVICE 1:64:1:0:0:0:0:0:0:0::Marker\n#DESCRIPTION Marker\n"
			"#SERVICE 1:0:19:3ABD:514:13E:820000:0:0:0:\n#SERVICE 1:0:1:3DD0:640:13E:820000:0:0:0:\n#SERVICE 1:0:1:3341:3A34:13E:820000:0:0:0:\n"
			"#SERVICE 4097:0:1:0:0:0:0:0:0:0:http%3a//x/1.ts:PL| TVN FHD\n#DESCRIPTION PL: TVN FHD\n"
			u"#SERVICE 4097:0:1:0:0:0:0:0:0:0:http%3a//x/2.ts:Kana\u0142 Zero HD\n".encode("utf-8").decode("utf-8"))
		self.write("userbouquet.unused.tv", "#SERVICE 1:0:1:9:9:9:820000:0:0:0:\n")
		self.server = None
	def tearDown(self):
		if self.server:
			self.server.shutdown(); self.server.server_close()
		shutil.rmtree(self.d)
	def write(self, name, body):
		with io.open(os.path.join(self.e2, name), "wb") as f:
			f.write(body if isinstance(body, bytes) else body.encode("utf-8"))
	def put(self, name, data):
		p = os.path.join(self.col, name + ".png")
		if not os.path.isdir(os.path.dirname(p)): os.makedirs(os.path.dirname(p))
		with open(p, "wb") as f: f.write(data)
	def serve(self, ranges=True):
		Handler.root, Handler.ranges, Handler.hits = self.d, ranges, []
		self.server = HTTPServer(("127.0.0.1", 0), Handler)
		t = threading.Thread(target=self.server.serve_forever); t.daemon = True; t.start()
		return "http://127.0.0.1:%d/" % self.server.server_address[1]
	def zip(self, stored=True):
		p = os.path.join(self.d, "Zbior pikon.zip")
		with zipfile.ZipFile(p, "w", zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED) as z:
			for f, _d, ns in os.walk(self.col):
				for n in ns:
					z.write(os.path.join(f, n), os.path.relpath(os.path.join(f, n), self.d))
		return p
	def update(self, source, profiles=None, **kw):
		kw.setdefault("log", lambda l: None)
		return Updater(source, profiles or [Profile(self.out, "Autor A", "220x132", "")], e2_dir=self.e2,
			state_file=os.path.join(self.d, "state.json"), missing_file=os.path.join(self.d, "missing.txt"), **kw).run()
	def files(self, d=None):
		return sorted(x[:-4] for x in os.listdir(d or self.out))
	def check_full(self, source):
		r = self.update(source)
		self.assertEqual(self.files(), sorted([TVP1.replace("1_0_1_", "1_0_19_"), TVN, "pltvnfhd", "kanazerohd"]))
		self.assertEqual((r.added, r.changed, r.removed, r.same, r.filled), (4, 0, 0, 0, 2))
		self.assertEqual([m[1] for m in r.missing], ["1:0:1:3341:3A34:13E:820000:0:0:0"])
		r = self.update(source)
		self.assertEqual((r.added, r.changed, r.removed, r.same), (0, 0, 0, 4))

	def test_folder(self):
		self.check_full(self.col)
	def test_local_zip(self):
		self.check_full(self.zip(False))
	def test_remote_zip(self):
		self.zip(); self.check_full(self.serve() + "Zbior%20pikon.zip")
		self.assertTrue(all(h[1] for h in Handler.hits))
	def test_remote_without_ranges(self):
		self.zip(); self.check_full(self.serve(False) + "Zbior%20pikon.zip")
	def test_repo(self):
		tool = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools", "make_repo.py")
		out = os.path.join(self.d, "repo")
		self.assertEqual(subprocess.call(["/usr/bin/env", "python3", tool, self.col, out], stdout=open(os.devnull, "w")), 0)
		index = json.load(io.open(out + "/index.json", encoding="utf-8"))
		self.assertEqual([(s["author"], s["size"], s["style"], s["count"]) for s in index["sets"]],
			[("Autor A", "100x60", "", 1), ("Autor A", "220x132", "", 2), ("Autor B", "220x132", "czarne", 2)])
		self.check_full(self.serve() + "repo/")
	def test_no_fill_and_profiles(self):
		small = os.path.join(self.d, "small")
		r = self.update(self.col, [Profile(self.out, "Autor A", "220x132", "", False), Profile(small, "Autor A", "100x60", "")])
		self.assertNotIn(TVN, self.files())
		self.assertIn(TVP1.replace("1_0_1_", "1_0_19_"), self.files(small))
		self.assertEqual(r.filled, 0)
	def test_change_and_removal(self):
		os.mkdir(self.out)
		with open(os.path.join(self.out, OLD + ".png"), "wb") as f: f.write(b"mine")
		self.update(self.col)
		self.put("Autor A/220x132/13.0E/" + TVP1, png(220, 132, "A9"))  # same length, other content
		with open(os.path.join(self.out, "kanazerohd.png"), "wb") as f: f.write(b"user's own")
		self.write("userbouquet.a.tv", "#SERVICE 1:0:19:3ABD:514:13E:820000:0:0:0:\n")
		r = self.update(self.col)
		self.assertEqual((r.changed, r.removed, r.added), (1, 2, 0))
		self.assertEqual(self.files(), sorted([OLD, TVP1.replace("1_0_1_", "1_0_19_"), "kanazerohd"]))
	def test_all(self):
		self.update(self.col, scope="all")
		self.assertEqual(self.files(), sorted([TVP1, "kanalzero"]))
	def test_empty_bouquets_delete_nothing(self):
		self.update(self.col); before = self.files()
		self.write("bouquets.tv", "")
		self.assertRaises(SourceError, self.update, self.col)
		self.assertEqual(self.files(), before)
	def test_errors(self):
		url = self.serve()
		for bad in ("", "/nie/ma", "/nie/ma.zip", url + "x.zip", url + "x", "http://127.0.0.1:1/"):
			self.assertRaises(SourceError, Library, bad)
		p = os.path.join(self.d, "zly.zip"); open(p, "wb").write(b"abc" * 100)
		self.assertRaises(SourceError, Library, p)
		r = self.update(self.col, [Profile("/media/brakdysku/picon", "Autor A", "220x132", "")])
		self.assertEqual(len(r.errors), 1)
		self.assertFalse(os.path.exists("/media/brakdysku"))
	def test_cancel(self):
		u = Updater(self.col, [Profile(self.out, "Autor A", "220x132", "")], e2_dir=self.e2, state_file=os.path.join(self.d, "s"), missing_file=os.path.join(self.d, "m"))
		u.cancel = True
		self.assertRaises(sources.Cancelled, u.run)
	def test_symlinks(self):
		p = os.path.join(self.d, "l.zip")
		with zipfile.ZipFile(p, "w") as z:
			z.writestr("p/tvp1.png", png(220, 132, "x"))
			i = zipfile.ZipInfo("p/" + TVP1 + ".png"); i.create_system = 3; i.external_attr = 0o120777 << 16
			z.writestr(i, "tvp1.png")
			i = zipfile.ZipInfo("p/zly.png"); i.create_system = 3; i.external_attr = 0o120777 << 16
			z.writestr(i, "../../etc/passwd")
		lib = Library(p)
		self.assertEqual([(s.key, len(s.entries)) for s in lib.sets], [(("p", "220x132", ""), 2)])
		lib.close()
	def test_names(self):
		self.assertEqual(split_path("Autor X/picon 220x132 czarne/13.0E"), (["Autor X"], ["picon  czarne"], "220x132"))
		self.assertIn("tvp1hd", name_keys("PL: TVP 1 FHD"))
		self.assertIn("canalplus", name_keys("CANAL+ HD"))
		self.assertEqual(name_keys("TVN 24")[0], "tvn24")
	def test_layouts(self):
		def keys(*folders):
			return [s.key for s in group_sets([(f + "/a.png", None) for f in folders], lambda stem, ref: sources.Entry(stem, 1, 1, ref, None))]
		self.assertEqual(keys("X/100x60/8bit", "X/100x60/32bit"), [("X", "100x60", "32bit"), ("X", "100x60", "8bit")])
		self.assertEqual(keys("Zbior/X/100x60/8bit", "Zbior/Y/100x60"), [("X", "100x60", "8bit"), ("Y", "100x60", "")])
		self.assertEqual(keys("Nazwy - 8bit - X/100x60", "Nazwy - 8bit - X/50x30"), [("Nazwy - 8bit - X", "100x60", ""), ("Nazwy - 8bit - X", "50x30", "")])
	def test_match_modes(self):
		self.put("Autor A/220x132/13.0E/tvp1hd", png(220, 132, "N1"))
		self.put("Autor A/220x132/13.0E/" + TVN, png(220, 132, "R2"))
		ref, name = Channel("1:0:19:3ABD:514:13E:820000:0:0:0", "TVP 1 HD"), Channel("1:0:1:3DD0:640:13E:820000:0:0:0", "TVN HD")
		stream = Channel("4097:0:1:0:0:0:0:0:0:0", "TVN HD")
		lib = Library(self.col)
		entries, names = lib.load_set(lib.find("Autor A", "220x132", "")), engine.read_lamedb(self.e2)
		found = lambda match: [getattr(Matcher(entries, names, match).find(c), "stem", None) for c in (ref, name, stream)]
		self.assertEqual(found("ref_name"), [TVP1, TVN, TVN])
		self.assertEqual(found("name_ref"), ["tvp1hd", TVN, TVN])
		self.assertEqual(found("ref"), [TVP1, TVN, None])
		self.assertEqual(found("name"), ["tvp1hd", None, None])
		self.update(self.col, scope="all", match="name")
		self.assertEqual(self.files(), ["kanalzero", "tvp1hd"])
		self.update(self.col, scope="all", match="ref")
		self.assertEqual(self.files(), sorted([TVP1, TVN]))
	def test_other_spellings(self):
		stems = "tvtrwam nationalgeographicwildhd biznes24tvhd tvn tvnhd tvp1 tv4 axnhd.png tvpolonia mango inultra4k".split()
		m = Matcher([sources.Entry(s, 1, 1, None, None) for s in stems])
		find = lambda n: getattr(m.find(Channel("1:0:1:1:2:3:820000:0:0:0", n)), "stem", None)
		self.assertEqual([find(n) for n in ("Trwam HD", "Nat Geo Wild HD", "Biznes24", "TVN HD", "AXN HD", "InUltra", "TVN 7", "TVP 2", "4", "TV 1")],
			["tvtrwam", "nationalgeographicwildhd", "biznes24tvhd", "tvnhd", "axnhd", "inultra4k", None, None, None, None])
	def test_providers(self):
		self.put("Autor A/Nadawcy/220x132/canalplus", png(220, 132, "P1"))
		self.put("Autor A/Nadawcy/220x132/polsatbox", png(220, 132, "P2"))
		self.write("lamedb", u"eDVB services /4/\nservices\n3abd:00820000:0514:013e:25:0:0\nTVP 1 HD\np:Canal+,c:001\n"
			u"1:00820000:2:013e:1:0:0\nX\np:CYFROWY POLSAT\n2:00820000:2:013e:1:0:0\nY\np:Inny\n3:00820000:2:013e:1:0:0\nZ\np:a/b\n3abe:00820000:0514:013e:1:0:0\nQ\np:Nowy\nend\n")
		self.write("userbouquet.a.tv", "#SERVICE 1:0:1:3ABE:514:13E:820000:0:0:0::Canal+\n#DESCRIPTION Canal+\n#SERVICE 1:0:19:3ABD:514:13E:820000:0:0:0:\n")
		tool = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools", "make_repo.py")
		self.assertEqual(subprocess.call(["/usr/bin/env", "python3", tool, self.col, self.d + "/repo"], stdout=open(os.devnull, "w")), 0)
		index = json.load(io.open(self.d + "/repo/index.json", encoding="utf-8"))
		self.assertEqual([s["url"] for s in index["providers"]], ["sets/autor-a-nadawcy-220x132.zip"])
		self.assertEqual(len(index["sets"]), 3)
		logos = os.path.join(self.d, "piconProv")
		for source in (self.col, self.zip(), self.serve() + "repo/"):
			log = []
			r = self.update(source, providers=Profile(logos, "Autor A", "220x132", ""), log=log.append)
			self.assertEqual([l for l in log if "without a logo" in l], ["Providers without a logo: Nowy"])
			self.assertEqual((r.errors, len(r.missing)), ([], 1))  # the channel Canal+ gets no logo of the provider
			self.assertEqual(self.files(logos), ["CANAL+", "CANALPLUS", "CYFROWY POLSAT", "POLSATBOX"])
			self.assertEqual(self.files(), [TVP1.replace("1_0_1_", "1_0_19_")])
		os.mkdir(logos + "_220x132")
		self.update(self.col, providers=Profile(logos, "Autor A", "220x132", ""))
		self.assertEqual(self.files(logos + "_220x132"), self.files(logos))
		self.write("lamedb", "eDVB services /5/\ns:1:00820000:2:013e:1:0:0,\"A, B\",p:nc+,c:001\n")
		self.update(self.col, providers=Profile(logos, "Autor A", "220x132", ""))
		self.assertEqual(self.files(logos), ["CANALPLUS", "NC+", "POLSATBOX"])
		r = self.update(self.col, providers=Profile(logos, "Autor B", "220x132", ""))
		self.assertEqual(len(r.errors), 1)
		self.assertEqual(engine.provider_file(u"T\u00d3P (PL), x"), "TP PL X")
		os.mkdir(self.e2 + "/enigma2")
		self.write("my_iptvprov.list", ".pilot.wp.pl,Pilot WP\n"); self.write("enigma2/iptvprov.list", "x,y,z\nudp,Sweet.TV\n")
		self.assertEqual(engine.read_providers(self.e2, self.e2), ["Pilot WP", "Sweet.TV", "nc+"])

	def test_nested_and_lamedb5(self):
		os.remove(os.path.join(self.e2, "lamedb"))
		self.write("lamedb5", 'eDVB services /5/\ns:3abd:00820000:0514:013e:25:0:0,"TVP 1 HD",p:X\n')
		names = engine.read_lamedb(self.e2)
		self.assertEqual(list(names.values()), ["TVP 1 HD"])
		self.write("userbouquet.a.tv", '#SERVICE 1:134:1:0:0:0:0:0:0:0:FROM BOUQUET "alternatives.x.tv" ORDER BY bouquet\n')
		self.write("alternatives.x.tv", "#SERVICE 1:0:19:3ABD:514:13E:820000:0:0:0:\n")
		self.assertEqual([c.name for c in engine.read_channels(folder=self.e2, names=names)], ["TVP 1 HD"])

if __name__ == "__main__":
	unittest.main()
